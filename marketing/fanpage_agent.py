"""
AGENT VIẾT BÀI + ĐĂNG FANPAGE FITMAN
====================================
Quy trình 1 bài:
  1. Chọn mẫu áo (theo mã anh gõ, hoặc tự chọn mẫu lâu chưa đăng nhất)
  2. AI viết caption tiếng Việt + mô tả bối cảnh ảnh (OpenAI hoặc Gemini)
  3. Gọi ComfyUI trên máy (Qwen Image) cho người mẫu mặc đúng mẫu áo đó
  4. Gửi bản nháp lên Telegram -> anh bấm "Đăng" thì mới lên fanpage
     (hoặc chế độ "dang": hẹn giờ tự đăng luôn, không cần duyệt)

Lệnh Telegram:
  /baiviet                -> tự chọn mẫu, viết bài, tạo ảnh
  /baiviet B1             -> bài cho mẫu B1
  /baiviet B1 sale cuối tuần -> thêm ý tưởng cho AI
  /tudong 9:00 20:00      -> mỗi ngày 9h và 20h gửi bài nháp để duyệt
  /tudong dang 9:00       -> mỗi ngày 9h TỰ ĐĂNG luôn (không duyệt)
  /tudong tat             -> tắt hẹn giờ
  /tudong                 -> xem đang hẹn giờ thế nào
  /lichsu                 -> 5 bài đăng gần nhất

Chạy riêng:  python fanpage_agent.py
Hoặc đã gắn sẵn vào bot_automation.py (chạy chung 1 bot Telegram).
"""
import sys
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

import io
import os
import re
import json
import uuid
import random
import asyncio
import logging
import threading
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(ROOT_DIR / ".env")  # dùng chung FB_PAGE_ACCESS_TOKEN / OPENAI_API_KEY với chatbot nếu có

logger = logging.getLogger("fanpage_agent")

# ------------------------------------------------------------------
# CẤU HÌNH (đặt trong marketing/.env hoặc .env ở thư mục gốc)
# ------------------------------------------------------------------
FB_PAGE_ID = os.getenv("FB_PAGE_ID", "")
FB_PAGE_ACCESS_TOKEN = os.getenv("FB_PAGE_ACCESS_TOKEN", "")
FB_GRAPH_VERSION = os.getenv("FB_GRAPH_VERSION", "v26.0")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("FANPAGE_OPENAI_MODEL", os.getenv("OPENAI_MODEL", "gpt-4o-mini"))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

FANPAGE_ADMIN_CHAT_ID = os.getenv("FANPAGE_ADMIN_CHAT_ID", "").strip()
FANPAGE_PRICE_TEXT = os.getenv(
    "FANPAGE_PRICE_TEXT",
    "1 áo 150k + 30k ship | 2 áo 300k | 3 áo 400k freeship | từ áo thứ 4 chỉ thêm 130k/áo",
)
FANPAGE_USE_COMFYUI = os.getenv("FANPAGE_USE_COMFYUI", "true").lower() in ("1", "true", "yes")

CATALOG_PATH = ROOT_DIR / "backend" / "app" / "data" / "catalog_individual.json"
STATIC_DIR = ROOT_DIR / "static"
STATE_PATH = Path(os.getenv("FANPAGE_STATE_PATH", str(BASE_DIR / "fanpage_state.json")))

# Chỉ chạy 1 lần render Qwen một lúc (bảo vệ VRAM)
_render_lock = threading.Lock()
_state_lock = threading.Lock()


# ------------------------------------------------------------------
# TRẠNG THÁI (lịch sử bài đăng, hẹn giờ, chủ bot)
# ------------------------------------------------------------------
def load_state() -> dict:
    with _state_lock:
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.setdefault("history", [])
    data.setdefault("auto", {"times": [], "mode": "duyet", "chat_id": None, "done": {}})
    data["auto"].setdefault("done", {})
    data.setdefault("owner_chat_id", None)
    return data


def save_state(data: dict) -> None:
    with _state_lock:
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_PATH)


# ------------------------------------------------------------------
# 1. CHỌN MẪU
# ------------------------------------------------------------------
def load_catalog() -> list[dict]:
    items = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    out = []
    for p in items:
        img = p.get("image", "")
        rel = img[len("/static/"):] if img.startswith("/static/") else img.lstrip("/")
        path = STATIC_DIR / rel
        if path.exists():
            out.append({**p, "image_path": str(path)})
    return out


def find_product(code: str, catalog: list[dict]) -> dict | None:
    c = code.strip().upper().replace("-", "_")
    for p in catalog:
        pid = p["id"].upper()
        if pid == c or pid.endswith("_" + c) or pid.replace("_", "") == c.replace("_", ""):
            return p
    # "CBUM 3" / "Q4" / "W1"
    m = re.fullmatch(r"([A-Z]+)_?0*(\d+)", c)
    if m:
        prefix, num = m.group(1), int(m.group(2))
        alias = {"W": "WOLVES", "Q": "SHORT_Q", "C": "CBUM", "CB": "CBUM", "R": "R", "YL": "YL", "B": "B"}
        pre = alias.get(prefix, prefix)
        for p in catalog:
            pm = re.fullmatch(r"([A-Z_]+?)_?0*(\d+)", p["id"].upper())
            if pm and pm.group(1).rstrip("_") == pre.rstrip("_") and int(pm.group(2)) == num:
                return p
    return None


def pick_product(catalog: list[dict], history: list[dict], code: str | None = None) -> dict:
    if code:
        p = find_product(code, catalog)
        if not p:
            raise ValueError(f"Không tìm thấy mẫu {code}. Ví dụ mã đúng: B1, R3, CBUM_12, WOLVES_02.")
        return p
    last_posted = {}
    for i, h in enumerate(history):
        last_posted[h.get("product_id")] = i
    # Ưu tiên mẫu chưa từng đăng, rồi tới mẫu đăng lâu nhất
    never = [p for p in catalog if p["id"] not in last_posted]
    if never:
        return random.choice(never)
    return min(catalog, key=lambda p: last_posted.get(p["id"], -1))


# ------------------------------------------------------------------
# 2. VIẾT BÀI
# ------------------------------------------------------------------
SYSTEM_PROMPT = """Bạn viết bài đăng fanpage cho FITMAN, shop áo gym oversize phong cách CBUM, khách là nam 20-40 tuổi tập gym.
Viết tiếng Việt tự nhiên như chủ shop, KHÔNG sến, KHÔNG dài dòng.
Luật:
- 4 đến 7 dòng ngắn. Dòng 1 là câu mở gây chú ý (không bắt đầu bằng "Bạn có biết").
- Chỉ nói đặc điểm có trong thông tin sản phẩm được cho. KHÔNG bịa chất liệu, khuyến mãi, quà tặng, số lượng còn lại.
- Có 1 dòng giá đúng nguyên văn bảng giá được cho.
- Kết bằng lời mời inbox để được tư vấn size (VD: "Inbox shop chiều cao cân nặng để chọn size chuẩn").
- Cuối bài 3-5 hashtag, luôn có #FITMAN.
- Emoji vừa phải (tối đa 4).
- Không lặp lại câu mở của các bài gần đây.
Đồng thời viết "scene": 1-2 câu TIẾNG ANH mô tả tư thế + bối cảnh chụp ảnh người mẫu nam mặc chiếc áo này (ví dụ outdoor street basketball court at golden hour, confident pose). Không mô tả lại chiếc áo, không nhắc chữ in trên áo.
Trả về JSON: {"caption": "...", "scene": "..."}"""


def _product_brief(p: dict) -> str:
    return (
        f"Mã: {p['id']}\nTên: {p.get('name','')}\nMàu: {p.get('color','')}\n"
        f"Dòng: {p.get('category_name','')} {('- ' + p['badge']) if p.get('badge') else ''}\n"
        f"Chất liệu: {p.get('fabric','')}\nMô tả: {p.get('desc','')}"
    )


def llm_complete(system: str, user: str) -> str:
    """Gọi OpenAI (ưu tiên, chatbot đang dùng) rồi Gemini. Trả về text JSON."""
    errors = []
    if OPENAI_API_KEY:
        try:
            r = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {OPENAI_API_KEY}"},
                json={
                    "model": OPENAI_MODEL,
                    "temperature": 0.9,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                },
                timeout=60,
            )
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]
        except Exception as e:
            errors.append(f"OpenAI: {e}")
    if GEMINI_API_KEY:
        try:
            r = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent",
                params={"key": GEMINI_API_KEY},
                json={
                    "systemInstruction": {"parts": [{"text": system}]},
                    "contents": [{"parts": [{"text": user}]}],
                    "generationConfig": {"temperature": 0.9, "responseMimeType": "application/json"},
                },
                timeout=60,
            )
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e:
            errors.append(f"Gemini: {e}")
    raise RuntimeError("Chưa gọi được AI viết bài. " + ("; ".join(errors) or "Thiếu OPENAI_API_KEY hoặc GEMINI_API_KEY trong .env"))


def _parse_json(text: str) -> dict:
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def fallback_caption(p: dict) -> str:
    return (
        f"🔥 {p.get('name','Mẫu mới FITMAN')}\n"
        f"{p.get('desc','')}\n"
        f"Chất liệu: {p.get('fabric','Cotton')} | Form oversize chuẩn gym\n"
        f"💰 {FANPAGE_PRICE_TEXT}\n"
        f"👉 Inbox shop chiều cao cân nặng để chọn size chuẩn nhé!\n"
        f"#FITMAN #aogym #oversize"
    )


def write_post(p: dict, idea: str = "", recent_captions: list[str] | None = None) -> dict:
    recent = "\n---\n".join((recent_captions or [])[-3:]) or "(chưa có)"
    user = (
        f"THÔNG TIN SẢN PHẨM:\n{_product_brief(p)}\n\n"
        f"BẢNG GIÁ (ghi đúng nguyên văn): {FANPAGE_PRICE_TEXT}\n\n"
        f"Ý TƯỞNG CỦA CHỦ SHOP: {idea or '(không có, tự chọn góc hay)'}\n\n"
        f"CÁC BÀI GẦN ĐÂY (đừng lặp lại câu mở):\n{recent}"
    )
    try:
        data = _parse_json(llm_complete(SYSTEM_PROMPT, user))
        caption = str(data.get("caption", "")).strip()
        scene = str(data.get("scene", "")).strip()
        if not caption:
            raise ValueError("AI trả caption rỗng")
    except Exception as e:
        logger.warning(f"Viết bài bằng AI lỗi, dùng mẫu có sẵn: {e}")
        caption, scene = fallback_caption(p), ""
        data = {"error": str(e)}
    if "#FITMAN" not in caption.upper():
        caption += "\n#FITMAN"
    if not scene:
        scene = random.choice([
            "Confident pose in a modern outdoor street gym at golden hour, urban background",
            "Standing on an outdoor basketball court at sunset, relaxed confident stance",
            "Walking on a clean city street at dusk with soft neon lights, streetwear vibe",
        ])
    return {"caption": caption, "scene": scene, "ai_error": data.get("error")}


# ------------------------------------------------------------------
# 3. TẠO ẢNH QWEN QUA COMFYUI
# ------------------------------------------------------------------
def render_image(p: dict, scene: str, seed: int | None = None) -> tuple[bytes, str]:
    """Trả về (ảnh JPEG, ghi chú). Nếu ComfyUI lỗi/tắt thì dùng ảnh sản phẩm gốc."""
    original = Path(p["image_path"]).read_bytes()
    if not FANPAGE_USE_COMFYUI:
        return to_jpeg(original), "ảnh sản phẩm gốc (đang tắt ComfyUI)"
    try:
        from config import WORKFLOW_TEMPLATE_PATH
        import workflow_api

        with _render_lock:
            raw_ui = json.loads(Path(WORKFLOW_TEMPLATE_PATH).read_text(encoding="utf-8"))
            name = workflow_api.upload_image(original, f"fanpage_{p['id']}.png")
            img, _ = workflow_api.execute_phase1_qwen(
                raw_ui, name, scene, client_id=str(uuid.uuid4()), seed=seed
            )
        return to_jpeg(img), "ảnh Qwen tạo mới"
    except Exception as e:
        logger.warning(f"ComfyUI lỗi, dùng ảnh gốc: {e}")
        return to_jpeg(original), f"ảnh sản phẩm gốc (ComfyUI lỗi: {str(e)[:150]})"


def to_jpeg(img_bytes: bytes) -> bytes:
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=92)
        return buf.getvalue()
    except Exception:
        return img_bytes


# ------------------------------------------------------------------
# 4. ĐĂNG FANPAGE
# ------------------------------------------------------------------
class FacebookPostError(RuntimeError):
    pass


def post_to_page(image_bytes: bytes, caption: str) -> str:
    if not FB_PAGE_ID or not FB_PAGE_ACCESS_TOKEN:
        raise FacebookPostError("Thiếu FB_PAGE_ID hoặc FB_PAGE_ACCESS_TOKEN trong .env")
    url = f"https://graph.facebook.com/{FB_GRAPH_VERSION}/{FB_PAGE_ID}/photos"
    r = requests.post(
        url,
        data={"message": caption, "published": "true", "access_token": FB_PAGE_ACCESS_TOKEN},
        files={"source": ("fitman.jpg", image_bytes, "image/jpeg")},
        timeout=120,
    )
    try:
        data = r.json()
    except Exception:
        data = {}
    if r.status_code != 200 or "error" in data:
        err = data.get("error", {}) if isinstance(data, dict) else {}
        msg = err.get("message") or r.text[:300]
        hint = ""
        if err.get("code") in (10, 200, 190) or "permission" in msg.lower():
            hint = (" | Token page cần quyền pages_manage_posts + pages_read_engagement"
                    " và phải là Page Access Token (không phải token cá nhân).")
        raise FacebookPostError(f"Facebook từ chối: {msg}{hint}")
    return data.get("post_id") or data.get("id", "")


def post_link(post_id: str) -> str:
    return f"https://www.facebook.com/{post_id}" if post_id else ""


def record_post(product: dict, caption: str, post_id: str) -> None:
    st = load_state()
    st["history"].append({
        "time": datetime.now().isoformat(timespec="minutes"),
        "product_id": product["id"],
        "post_id": post_id,
        "caption": caption,
    })
    st["history"] = st["history"][-200:]
    save_state(st)


# ------------------------------------------------------------------
# BẢN NHÁP (giữ trong RAM cho tới khi anh bấm nút)
# ------------------------------------------------------------------
drafts: dict[str, dict] = {}


def create_draft(code: str | None = None, idea: str = "") -> dict:
    st = load_state()
    catalog = load_catalog()
    product = pick_product(catalog, st["history"], code)
    recent = [h.get("caption", "") for h in st["history"][-3:]]
    post = write_post(product, idea, recent)
    image, note = render_image(product, post["scene"])
    draft_id = uuid.uuid4().hex[:8]
    draft = {"id": draft_id, "product": product, "idea": idea, "image": image, "image_note": note, **post}
    drafts[draft_id] = draft
    while len(drafts) > 30:
        drafts.pop(next(iter(drafts)))
    return draft


def publish_draft(draft: dict) -> str:
    post_id = post_to_page(draft["image"], draft["caption"])
    record_post(draft["product"], draft["caption"], post_id)
    drafts.pop(draft["id"], None)
    return post_id


# ------------------------------------------------------------------
# HẸN GIỜ
# ------------------------------------------------------------------
def parse_times(args: list[str]) -> list[str]:
    out = []
    for a in args:
        m = re.fullmatch(r"(\d{1,2})(?:[:hH](\d{2})?)?", a.strip())
        if not m:
            raise ValueError(f"Giờ không hợp lệ: {a} (ví dụ 9:00 hoặc 20h)")
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if h > 23 or mi > 59:
            raise ValueError(f"Giờ không hợp lệ: {a}")
        out.append(f"{h:02d}:{mi:02d}")
    return sorted(set(out))


def due_slots(auto: dict, now: datetime) -> list[str]:
    """Các mốc giờ đã tới trong hôm nay mà chưa chạy (trễ tối đa 30 phút vẫn chạy)."""
    today = now.strftime("%Y-%m-%d")
    done = auto.get("done", {})
    due = []
    for t in auto.get("times", []):
        h, m = map(int, t.split(":"))
        slot = now.replace(hour=h, minute=m, second=0, microsecond=0)
        mins_late = (now - slot).total_seconds() / 60
        if 0 <= mins_late <= 30 and done.get(t) != today:
            due.append(t)
    return due


# ------------------------------------------------------------------
# TELEGRAM
# ------------------------------------------------------------------
def _keyboard(draft_id: str):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Đăng lên fanpage", callback_data=f"fp_post:{draft_id}")],
        [InlineKeyboardButton("🖼 Ảnh khác", callback_data=f"fp_img:{draft_id}"),
         InlineKeyboardButton("✍️ Viết lại", callback_data=f"fp_text:{draft_id}")],
        [InlineKeyboardButton("❌ Bỏ", callback_data=f"fp_cancel:{draft_id}")],
    ])


def _draft_text(d: dict) -> str:
    p = d["product"]
    warn = f"\n⚠️ AI viết bài lỗi, đang dùng mẫu có sẵn: {d['ai_error'][:150]}" if d.get("ai_error") else ""
    return (f"📝 BÀI NHÁP – {p['id']} ({p.get('name','')})\n🖼 {d['image_note']}{warn}\n"
            f"━━━━━━━━━━━━\n{d['caption']}")


def _allowed(chat_id: int) -> bool:
    if FANPAGE_ADMIN_CHAT_ID:
        return str(chat_id) == FANPAGE_ADMIN_CHAT_ID
    st = load_state()
    if st.get("owner_chat_id") is None:
        st["owner_chat_id"] = chat_id  # người đầu tiên dùng lệnh = chủ shop
        save_state(st)
        return True
    return st["owner_chat_id"] == chat_id


async def _tg(func, *args, **kwargs):
    """Gọi API Telegram, mạng chập chờn thì thử lại tối đa 4 lần (2s, 4s, 8s)."""
    from telegram.error import NetworkError, TimedOut, BadRequest
    delay = 2
    for attempt in range(4):
        try:
            return await func(*args, **kwargs)
        except BadRequest:
            raise
        except (NetworkError, TimedOut) as e:
            if attempt == 3:
                raise
            logger.warning(f"Telegram lỗi mạng ({e}), thử lại sau {delay}s...")
            await asyncio.sleep(delay)
            delay *= 2


def _photo(img: bytes):
    b = io.BytesIO(img)
    b.name = "fitman.jpg"
    return b


async def _send_draft(bot, chat_id: int, d: dict):
    await _tg(bot.send_photo, chat_id=chat_id, photo=_photo(d["image"]))
    await _tg(bot.send_message, chat_id=chat_id, text=_draft_text(d)[:4000], reply_markup=_keyboard(d["id"]))


async def cmd_baiviet(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        await _tg(update.message.reply_text, "⛔ Bạn không có quyền đăng bài fanpage.")
        return
    args = context.args or []
    code, idea = None, ""
    if args:
        catalog = load_catalog()
        if find_product(args[0], catalog):
            code, idea = args[0], " ".join(args[1:])
        else:
            idea = " ".join(args)
    try:
        await _tg(update.message.reply_text, "🧠 Đang chọn mẫu, viết bài và tạo ảnh Qwen (khoảng 1-3 phút)...")
    except Exception as e:
        logger.warning(f"Không gửi được tin chờ, vẫn làm tiếp: {e}")
    try:
        d = await asyncio.to_thread(create_draft, code, idea)
        await _send_draft(context.bot, chat_id, d)
    except Exception as e:
        logger.error("baiviet lỗi", exc_info=True)
        try:
            await _tg(context.bot.send_message, chat_id=chat_id, text=f"❌ {e}")
        except Exception:
            pass


async def cmd_tudong(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        await _tg(update.message.reply_text, "⛔ Bạn không có quyền.")
        return
    args = [a.lower() for a in (context.args or [])]
    st = load_state()
    auto = st["auto"]
    try:
        if not args:
            pass
        elif args[0] in ("tat", "tắt", "off"):
            auto["times"] = []
        else:
            mode = "duyet"
            if args[0] in ("dang", "đăng", "auto"):
                mode, args = "dang", args[1:]
            elif args[0] in ("duyet", "duyệt"):
                args = args[1:]
            if not args:
                raise ValueError("Thiếu giờ. Ví dụ: /tudong 9:00 20:00")
            auto["times"], auto["mode"], auto["chat_id"] = parse_times(args), mode, chat_id
            auto["done"] = {}
    except ValueError as e:
        await _tg(update.message.reply_text, f"❌ {e}")
        return
    save_state(st)
    if not auto["times"]:
        text = ("⏸ Đang TẮT hẹn giờ.\nBật: /tudong 9:00 20:00 (gửi nháp để duyệt)\n"
                "hoặc /tudong dang 9:00 (tự đăng luôn không cần duyệt)")
    else:
        how = "TỰ ĐĂNG luôn" if auto["mode"] == "dang" else "gửi bài nháp để anh duyệt"
        text = f"⏰ Mỗi ngày lúc {', '.join(auto['times'])}: {how}.\nTắt: /tudong tat"
    await _tg(update.message.reply_text, text)


async def cmd_lichsu(update, context):
    if not _allowed(update.effective_chat.id):
        return
    hist = load_state()["history"][-5:]
    if not hist:
        await _tg(update.message.reply_text, "Chưa đăng bài nào qua agent.")
        return
    lines = [f"• {h['time']} – {h['product_id']} – {post_link(h.get('post_id',''))}" for h in reversed(hist)]
    await _tg(update.message.reply_text, "🗂 5 bài gần nhất:\n" + "\n".join(lines), disable_web_page_preview=True)


async def on_button(update, context):
    from telegram.ext import ApplicationHandlerStop
    q = update.callback_query
    try:
        await _tg(q.answer)
    except Exception:
        pass
    try:
        action, draft_id = q.data.split(":", 1)
        d = drafts.get(draft_id)
        if not _allowed(update.effective_chat.id):
            pass
        elif not d:
            await _tg(q.edit_message_text, "⚠️ Bản nháp này đã hết hạn (bot vừa khởi động lại). Gõ /baiviet để tạo bài mới.")
        elif action == "fp_cancel":
            drafts.pop(draft_id, None)
            await _tg(q.edit_message_text, "❌ Đã bỏ bài nháp.")
        elif action == "fp_post":
            await _tg(q.edit_message_text, _draft_text(d)[:3900] + "\n\n⏳ Đang đăng...")
            try:
                post_id = await asyncio.to_thread(publish_draft, d)
                await _tg(q.edit_message_text, _draft_text(d)[:3700] + f"\n\n✅ ĐÃ ĐĂNG: {post_link(post_id)}")
            except Exception as e:
                await _tg(q.edit_message_text, _draft_text(d)[:3700] + f"\n\n❌ {e}", reply_markup=_keyboard(draft_id))
        elif action == "fp_img":
            await _tg(q.edit_message_text, "🖼 Đang tạo ảnh khác...")
            img, note = await asyncio.to_thread(render_image, d["product"], d["scene"], random.randint(1, 10**14))
            d["image"], d["image_note"] = img, note
            await _send_draft(context.bot, update.effective_chat.id, d)
        elif action == "fp_text":
            await _tg(q.edit_message_text, "✍️ Đang viết lại bài...")
            recent = [h.get("caption", "") for h in load_state()["history"][-3:]] + [d["caption"]]
            post = await asyncio.to_thread(write_post, d["product"], d["idea"], recent)
            d.update(caption=post["caption"], ai_error=post["ai_error"])
            await _send_draft(context.bot, update.effective_chat.id, d)
    except Exception as e:
        logger.error("Nút fanpage lỗi", exc_info=True)
        try:
            await context.bot.send_message(chat_id=update.effective_chat.id, text=f"❌ {e}")
        except Exception:
            pass
    raise ApplicationHandlerStop  # không cho bot video xử lý tiếp nút này


async def run_scheduled_slot(bot, auto: dict, slot: str):
    chat_id = auto.get("chat_id")
    try:
        d = await asyncio.to_thread(create_draft)
        if auto.get("mode") == "dang":
            post_id = await asyncio.to_thread(publish_draft, d)
            if chat_id:
                await _tg(bot.send_photo, chat_id=chat_id, photo=_photo(d["image"]),
                                     caption=f"✅ Tự đăng lúc {slot}: {post_link(post_id)}"[:1000])
        elif chat_id:
            await _tg(bot.send_message, chat_id=chat_id, text=f"⏰ Bài hẹn giờ {slot}, anh duyệt nhé:")
            await _send_draft(bot, chat_id, d)
    except Exception as e:
        logger.error("Hẹn giờ lỗi", exc_info=True)
        if chat_id:
            await _tg(bot.send_message, chat_id=chat_id, text=f"❌ Bài hẹn giờ {slot} lỗi: {e}")


async def scheduler_loop(bot):
    while True:
        try:
            st = load_state()
            auto = st["auto"]
            now = datetime.now()
            for slot in due_slots(auto, now):
                auto["done"][slot] = now.strftime("%Y-%m-%d")
                save_state(st)
                await run_scheduled_slot(bot, auto, slot)
        except Exception:
            logger.error("scheduler_loop lỗi", exc_info=True)
        await asyncio.sleep(30)


def register(app) -> None:
    """Gắn lệnh fanpage vào 1 Application Telegram có sẵn (bot video)."""
    from telegram.ext import CommandHandler, CallbackQueryHandler
    app.add_handler(CommandHandler("baiviet", cmd_baiviet), group=-1)
    app.add_handler(CommandHandler("tudong", cmd_tudong), group=-1)
    app.add_handler(CommandHandler("lichsu", cmd_lichsu), group=-1)
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^fp_"), group=-1)

    previous = app.post_init

    async def _post_init(application):
        if previous:
            await previous(application)
        application.create_task(scheduler_loop(application.bot))

    app.post_init = _post_init


def main():
    logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
    from telegram.ext import ApplicationBuilder
    token = os.getenv("FANPAGE_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token or token == "YOUR_TELEGRAM_BOT_TOKEN":
        print("❌ Thiếu FANPAGE_BOT_TOKEN hoặc TELEGRAM_BOT_TOKEN trong marketing/.env")
        return
    app = ApplicationBuilder().token(token).build()
    register(app)
    print("🚀 Agent fanpage FITMAN đang chạy. Gõ /baiviet trên Telegram.")
    app.run_polling()


if __name__ == "__main__":
    main()
