"""
AGENT VIẾT BÀI BLOG SEO CHO WEB FITMAN (chạy trong bot marketing trên máy kyle)
==============================================================================
Quy trình 1 bài:
  1. Chọn chủ đề kế tiếp trong seo_auto/blog_topics.json (hoặc chủ đề anh gõ)
  2. AI (OpenAI) viết bài theo dàn ý kiểu claude-seo + bảng sự thật của shop, tự kiểm
     giá/size/link/không nhắc sàn (dùng chung seo_auto/write_post.py)
  3. ComfyUI (Qwen Image) vẽ 2 ảnh người mẫu mặc đúng mẫu áo của bài
  4. Gửi bản nháp lên Telegram: ảnh + toàn bài + nút Đăng / Ảnh khác / Viết lại / Bỏ
  5. Bấm "Đăng lên web": bài + ảnh vào nhánh blog-cho-dang trên GitHub,
     2h sáng GitHub tự đưa lên web (Render chạy lại lúc vắng khách)

Lệnh Telegram:
  /blog                       -> chủ đề kế tiếp trong danh sách
  /blog cách phối đồ gym      -> viết theo chủ đề anh gõ
  /blog B1 áo bóng rổ đi tập  -> chủ đề anh gõ, ảnh mặc mẫu B1
  /blogtudong                 -> xem lịch (mặc định thứ 2 và thứ 5, 9h sáng gửi nháp)
  /blogtudong tat | bat       -> tắt / bật lịch

Đẩy bài lên GitHub: dùng GITHUB_TOKEN trong marketing/.env nếu có (token chỉ cần quyền
Contents: Read and write cho repo chatbot_fitman), không có thì dùng git trên máy
(thư mục BLOG_GIT_DIR, mặc định <thư mục project>/_blog_repo).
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
import base64
import random
import asyncio
import logging
import subprocess
import threading
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(ROOT_DIR / ".env")

sys.path.insert(0, str(BASE_DIR))

logger = logging.getLogger("blog_agent")

GITHUB_REPO = os.getenv("BLOG_GITHUB_REPO", "vn886252/chatbot_fitman")
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()
GIT_URL = os.getenv("BLOG_GIT_URL", f"https://github.com/{GITHUB_REPO}.git")
QUEUE_BRANCH = "blog-cho-dang"
POSTS_REL = "backend/app/content/blog"
IMAGES_REL = "static/blog"
# Bản code mới nhất (nhánh main) để lấy seo_auto/write_post.py + backend/app/blog.py,
# vì thư mục project trên máy có thể chưa pull. Thư mục riêng của bot, đừng sửa tay.
GIT_DIR = Path(os.getenv("BLOG_GIT_DIR", str(ROOT_DIR / "_blog_repo")))
QUEUE_DIR = GIT_DIR.parent / (GIT_DIR.name + "_queue")  # git worktree nhánh blog-cho-dang
SITE_URL = os.getenv("SITE_URL", "https://chatbot-fitman.onrender.com").rstrip("/")
STATE_PATH = Path(os.getenv("BLOG_STATE_PATH", str(BASE_DIR / "blog_state.json")))
IMG_W, IMG_H = 1200, 1500  # phải giống BLOG_IMG_W/H trong backend/app/blog.py
DEFAULT_SCHEDULE = {"days": [0, 3], "time": "09:00"}  # thứ 2, thứ 5 (weekday: 0 = thứ 2)

_state_lock = threading.Lock()
drafts: dict[str, dict] = {}


# ------------------------------------------------------------------
# TRẠNG THÁI
# ------------------------------------------------------------------
def load_state() -> dict:
    with _state_lock:
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data.setdefault("published", [])          # slug đã bấm Đăng
    data.setdefault("auto", {"on": True, "chat_id": None, "done": ""})
    return data


def save_state(data: dict) -> None:
    with _state_lock:
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_PATH)


# ------------------------------------------------------------------
# 1-2. CHỌN CHỦ ĐỀ + VIẾT BÀI
# ------------------------------------------------------------------
def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 600) -> str:
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout)
    if p.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} lỗi: {(p.stderr or p.stdout).strip()[-300:]}")
    return p.stdout


_code_lock = threading.Lock()
_wp_module = None


def update_code() -> None:
    """Clone / cập nhật bản main mới nhất vào GIT_DIR (thư mục riêng của bot)."""
    with _code_lock:
        if not (GIT_DIR / ".git").exists():
            _run(["git", "clone", "--branch", "main", GIT_URL, str(GIT_DIR)], timeout=1200)
        else:
            _run(["git", "-C", str(GIT_DIR), "fetch", "origin", "main"])
            _run(["git", "-C", str(GIT_DIR), "reset", "--hard", "origin/main"])


def _wp():
    """seo_auto/write_post.py của bản main mới nhất (nạp lại sau mỗi lần cập nhật code)."""
    global _wp_module
    seo_auto = str(GIT_DIR / "seo_auto")
    if seo_auto not in sys.path:
        sys.path.insert(0, seo_auto)
    if _wp_module is None:
        import write_post
        _wp_module = write_post
    return _wp_module


def refresh_code() -> None:
    global _wp_module
    try:
        update_code()
    except Exception as e:  # noqa: BLE001
        if not (GIT_DIR / "seo_auto").exists():
            raise
        logger.warning(f"Không cập nhật được code blog, dùng bản cũ: {e}")
    if _wp_module is not None:
        import importlib
        for name in ("app.seo", "app.blog"):
            if name in sys.modules:
                importlib.reload(sys.modules[name])
        _wp_module = importlib.reload(_wp_module)


def queued_slugs() -> list[str]:
    """Bài đã có trên web hoặc đang chờ 2h đăng (đọc nhánh blog-cho-dang trên GitHub)."""
    slugs = set(load_state()["published"])
    try:
        headers = {"Authorization": f"Bearer {GITHUB_TOKEN}"} if GITHUB_TOKEN else {}
        r = requests.get(f"https://api.github.com/repos/{GITHUB_REPO}/contents/{POSTS_REL}",
                         params={"ref": QUEUE_BRANCH}, headers=headers, timeout=20)
        if r.ok:
            slugs |= {f["name"][:-3] for f in r.json() if f.get("name", "").endswith(".md")}
    except Exception as e:  # noqa: BLE001
        logger.warning(f"Không đọc được danh sách bài trên GitHub: {e}")
    return sorted(slugs)


def choose_topic(args: list[str]) -> dict:
    wp = _wp()
    topics = json.loads(wp.TOPICS.read_text(encoding="utf-8"))
    for t in topics:
        t["slug"] = wp.slugify(t["keyword"])
    if not args:
        done = set(queued_slugs())
        for t in topics:
            if t["slug"] not in done:
                return t
        raise ValueError("Hết chủ đề trong seo_auto/blog_topics.json. Gõ /blog <chủ đề> để viết chủ đề mới.")
    text = " ".join(args).strip()
    products = "B1, R4, R9"
    first = args[0].upper().replace("-", "_")
    ids = {str(p.get("id", "")).upper() for p in wp.seo.load_products()}
    if first in ids and len(args) > 1:
        products, text = first, " ".join(args[1:])
    for t in topics:
        if wp.slugify(text) == t["slug"] or text.lower() == t["keyword"].lower():
            return t
    return {"keyword": text.lower(), "angle": f"Viết hướng dẫn thực tế về: {text}.", "products": products,
            "slug": wp.slugify(text)}


def write_article(topic: dict, previous: dict | None = None) -> dict:
    wp = _wp()
    prods = wp.product_lines(topic.get("products", ""))
    messages = [{"role": "system", "content": "Bạn là người viết nội dung SEO tiếng Việt cho shop đồ tập gym. Chỉ trả về JSON."},
                {"role": "user", "content": wp.brief(topic, prods, with_images=True)}]
    if previous:
        messages.append({"role": "user", "content": "Bài trước chủ shop chưa ưng, viết lại bài KHÁC hẳn (mở bài, ví dụ, cách trình bày):\n"
                                                     + previous.get("title", "")})
    errs: list[str] = ["chưa viết"]
    data: dict = {}
    for _ in range(3):
        data = wp.call_ai(messages)
        errs = wp.check_post(data, topic, with_images=True)
        if not errs:
            break
        logger.info(f"Bài blog chưa đạt, bắt AI sửa: {errs}")
        messages += [{"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                     {"role": "user", "content": "Sửa các lỗi sau rồi trả lại TOÀN BỘ bài dạng JSON như cũ:\n- " + "\n- ".join(errs)}]
    if errs:
        raise ValueError("AI viết chưa đạt sau 3 lần: " + "; ".join(errs))
    return {"title": str(data["title"]).strip().replace("\n", " "),
            "description": str(data["description"]).strip().replace("\n", " "),
            "body": str(data["body"]).strip(),
            "images": [{"scene": str(i["scene"]).strip(), "alt": str(i["alt"]).strip().replace("\n", " ")}
                       for i in data["images"][:2]],
            "model": wp.USED_MODEL.get("m", "")}


# ------------------------------------------------------------------
# 3. ẢNH COMFYUI
# ------------------------------------------------------------------
def to_blog_jpeg(img_bytes: bytes) -> bytes:
    """Cắt giữa về đúng 4:5 rồi thu về 1200x1500, JPEG nhẹ cho web."""
    from PIL import Image
    im = Image.open(io.BytesIO(img_bytes)).convert("RGB")
    w, h = im.size
    target = IMG_W / IMG_H
    if w / h > target:
        nw = int(h * target)
        im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = int(w / target)
        top = max(0, (h - nh) // 10)  # giữ trọn đầu người mẫu (ảnh Qwen 9:16 hay sát mép trên)
        im = im.crop((0, top, w, top + nh))
    im = im.resize((IMG_W, IMG_H), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=84, optimize=True, progressive=True)
    return buf.getvalue()


# Mẫu in lưng mà mô tả không có chữ "lưng" (xem ảnh sản phẩm 22/12)
BACK_PRINT_IDS = {"R2", "CBUM_07", "CBUM_47", "WOLVES_07_WHITE"}


def load_catalog() -> list[dict]:
    """Danh mục + ảnh sản phẩm lấy từ bản main mới nhất (_blog_repo), vì thư mục project có thể chưa pull."""
    import fanpage_agent
    root = GIT_DIR if (GIT_DIR / "backend" / "app" / "data" / "catalog_individual.json").exists() else ROOT_DIR
    items = json.loads((root / "backend" / "app" / "data" / "catalog_individual.json").read_text(encoding="utf-8"))
    out = []
    for p in items:
        img = p.get("image", "")
        rel = img[len("/static/"):] if img.startswith("/static/") else img.lstrip("/")
        path = root / "static" / rel
        if path.exists():
            out.append({**p, "image_path": str(path)})
    return out or fanpage_agent.load_catalog()


def render_images(topic: dict, article: dict, which: list[int] | None = None,
                  old: list[bytes] | None = None) -> tuple[list[bytes], str]:
    import fanpage_agent  # dùng chung hàm gọi ComfyUI + khoá VRAM của bài fanpage
    catalog = load_catalog()
    product = None
    for code in (topic.get("products") or "").split(","):  # mẫu áo đầu tiên của bài (bỏ qua quần)
        p = fanpage_agent.find_product(code.strip(), catalog) if code.strip() else None
        if p and p.get("category") != "quan":
            product = p
            break
    product = product or fanpage_agent.find_product("B1", catalog)
    # Ảnh sản phẩm của mẫu in lưng chỉ có mặt lưng: vẽ người mẫu quay mặt ra trước thì Qwen in
    # nhầm hình lên ngực (thử 22/12). Mẫu in lưng thì luôn vẽ từ phía sau.
    back_print = product["id"].upper() in BACK_PRINT_IDS or "lưng" in str(product.get("desc", "")).lower()
    view = (" Rear back view, seen from behind, turned away from the camera, the full back print clearly visible."
            if back_print else " Front view, facing the camera.")
    out = list(old or [b"", b""])
    notes = []
    for i in (which if which is not None else [0, 1]):
        scene = article["images"][i]["scene"].rstrip(". ") + "." + view
        img, note = fanpage_agent.render_image(product, scene, random.randint(1, 10**14))
        out[i] = to_blog_jpeg(img)
        notes.append(note)
    note = "ảnh Qwen tạo mới" if all("Qwen" in n for n in notes) else "; ".join(sorted(set(notes)))
    return out, f"{note} (mặc mẫu {product['id']})"


# ------------------------------------------------------------------
# GHÉP FILE BÀI
# ------------------------------------------------------------------
def build_markdown(d: dict) -> str:
    a, slug = d["article"], d["topic"]["slug"]
    img2 = f"![{a['images'][1]['alt']}](/{IMAGES_REL}/{slug}-2.jpg)"
    parts = re.split(r"(?m)^(?=## )", a["body"])
    if len(parts) >= 4:  # chèn ảnh 2 trước mục H2 thứ 3 (giữa bài)
        parts.insert(3, img2 + "\n\n")
        body = "".join(parts)
    else:
        body = a["body"] + "\n\n" + img2
    day = datetime.now().strftime("%Y-%m-%d")
    return (f"---\ntitle: {a['title']}\ndescription: {a['description']}\ndate: {day}\n"
            f"keyword: {d['topic']['keyword']}\nproducts: {d['topic'].get('products', '')}\n"
            f"image: /{IMAGES_REL}/{slug}-1.jpg\nimage_alt: {a['images'][0]['alt']}\n---\n\n{body.strip()}\n")


def create_draft(args: list[str] | None = None) -> dict:
    refresh_code()
    topic = choose_topic(args or [])
    article = write_article(topic)
    images, note = render_images(topic, article)
    d = {"id": uuid.uuid4().hex[:10], "topic": topic, "article": article, "images": images, "image_note": note}
    drafts[d["id"]] = d
    return d


# ------------------------------------------------------------------
# 5. ĐẨY LÊN GITHUB (nhánh blog-cho-dang)
# ------------------------------------------------------------------
def _files(d: dict) -> dict[str, bytes]:
    slug = d["topic"]["slug"]
    return {f"{POSTS_REL}/{slug}.md": build_markdown(d).encode("utf-8"),
            f"{IMAGES_REL}/{slug}-1.jpg": d["images"][0],
            f"{IMAGES_REL}/{slug}-2.jpg": d["images"][1]}


def _push_api(files: dict[str, bytes], message: str) -> None:
    api = f"https://api.github.com/repos/{GITHUB_REPO}"
    h = {"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"}

    def call(method, path, **kw):
        r = requests.request(method, api + path, headers=h, timeout=60, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"GitHub {method} {path}: {r.status_code} {r.text[:200]}")
        return r.json()

    ref = call("GET", f"/git/ref/heads/{QUEUE_BRANCH}")
    base = ref["object"]["sha"]
    base_tree = call("GET", f"/git/commits/{base}")["tree"]["sha"]
    tree = []
    for path, data in files.items():
        blob = call("POST", "/git/blobs", json={"content": base64.b64encode(data).decode(), "encoding": "base64"})
        tree.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    new_tree = call("POST", "/git/trees", json={"base_tree": base_tree, "tree": tree})
    commit = call("POST", "/git/commits", json={"message": message, "tree": new_tree["sha"], "parents": [base]})
    call("PATCH", f"/git/refs/heads/{QUEUE_BRANCH}", json={"sha": commit["sha"]})


def _git(*args: str) -> str:
    return _run(["git", "-C", str(QUEUE_DIR), *args], timeout=300)


def _push_git(files: dict[str, bytes], message: str) -> None:
    update_code()
    if not (QUEUE_DIR / ".git").exists():
        _run(["git", "-C", str(GIT_DIR), "fetch", "origin", QUEUE_BRANCH])
        _run(["git", "-C", str(GIT_DIR), "worktree", "prune"])
        _run(["git", "-C", str(GIT_DIR), "worktree", "add", "-B", QUEUE_BRANCH, str(QUEUE_DIR), f"origin/{QUEUE_BRANCH}"])
    _git("fetch", "origin", QUEUE_BRANCH)
    _git("reset", "--hard", f"origin/{QUEUE_BRANCH}")
    for path, data in files.items():
        target = QUEUE_DIR / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        _git("add", path)
    _git("-c", "user.name=fitman-blog-bot", "-c", "user.email=blog-bot@fitman.local", "commit", "-m", message)
    _git("push", "origin", f"HEAD:{QUEUE_BRANCH}")


def publish_draft(d: dict) -> str:
    slug = d["topic"]["slug"]
    msg = f"Bài blog đã duyệt (Telegram): {slug}"
    files = _files(d)
    if GITHUB_TOKEN:
        _push_api(files, msg)
    else:
        _push_git(files, msg)
    st = load_state()
    if slug not in st["published"]:
        st["published"].append(slug)
    save_state(st)
    return f"{SITE_URL}/blog/{slug}"


# ------------------------------------------------------------------
# TELEGRAM
# ------------------------------------------------------------------
def _keyboard(draft_id: str):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("✅ Đăng lên web", callback_data=f"bl_post:{draft_id}")],
        [InlineKeyboardButton("🖼 Ảnh khác", callback_data=f"bl_img:{draft_id}"),
         InlineKeyboardButton("✍️ Viết lại", callback_data=f"bl_text:{draft_id}")],
        [InlineKeyboardButton("❌ Bỏ", callback_data=f"bl_cancel:{draft_id}")],
    ])


def _chunks(text: str, size: int = 3800) -> list[str]:
    out, cur = [], ""
    for para in text.split("\n\n"):
        if len(cur) + len(para) + 2 > size and cur:
            out.append(cur)
            cur = ""
        cur = (cur + "\n\n" + para) if cur else para
    if cur:
        out.append(cur)
    return out


def _readable(md: str) -> str:
    md = re.sub(r"(?m)^### (.*)$", r"▫️ \1", md)
    md = re.sub(r"(?m)^## (.*)$", r"🔸 \1", md)
    md = re.sub(r"\*\*(.+?)\*\*", r"\1", md)
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r"\1 (\2)", md)


def _summary(d: dict) -> str:
    a = d["article"]
    wp = _wp()
    return (f"📝 BÀI BLOG NHÁP\n{a['title']}\n\nMô tả Google: {a['description']}\n"
            f"{wp.blog.word_count(a['body'])} chữ • AI {a.get('model', '')} • 🖼 {d['image_note']}\n"
            f"Địa chỉ khi đăng: {SITE_URL}/blog/{d['topic']['slug']}\n\n"
            "Đọc bài ở các tin trên. Bấm Đăng lên web thì 2h sáng bài + ảnh lên web.")


async def _tg(func, *args, **kwargs):
    from fanpage_agent import _tg as fp_tg
    return await fp_tg(func, *args, **kwargs)


def _allowed(chat_id: int) -> bool:
    from fanpage_agent import _allowed as fp_allowed
    return fp_allowed(chat_id)


async def _send_draft(bot, chat_id: int, d: dict):
    from telegram import InputMediaPhoto
    a = d["article"]
    media = [InputMediaPhoto(io.BytesIO(img), caption=(f"Ảnh {i + 1}: {a['images'][i]['alt']}")[:1000])
             for i, img in enumerate(d["images"])]
    await _tg(bot.send_media_group, chat_id=chat_id, media=media)
    for part in _chunks(f"{a['title']}\n\n" + _readable(a["body"])):
        await _tg(bot.send_message, chat_id=chat_id, text=part, disable_web_page_preview=True)
    await _tg(bot.send_message, chat_id=chat_id, text=_summary(d)[:4000], reply_markup=_keyboard(d["id"]),
              disable_web_page_preview=True)


async def _make_and_send(bot, chat_id: int, args: list[str]):
    try:
        d = await asyncio.to_thread(create_draft, args)
        await _send_draft(bot, chat_id, d)
    except (Exception, SystemExit) as e:  # SystemExit: không để lỗi AI làm tắt cả bot
        logger.error("blog lỗi", exc_info=True)
        try:
            await _tg(bot.send_message, chat_id=chat_id, text=f"❌ Bài blog lỗi: {e}")
        except Exception:
            pass


async def cmd_blog(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        await _tg(update.message.reply_text, "⛔ Bạn không có quyền.")
        return
    st = load_state()
    if st["auto"].get("chat_id") is None:
        st["auto"]["chat_id"] = chat_id
        save_state(st)
    try:
        await _tg(update.message.reply_text, "🧠 Đang viết bài blog SEO và tạo 2 ảnh Qwen (khoảng 2-5 phút)...")
    except Exception:
        pass
    await _make_and_send(context.bot, chat_id, list(context.args or []))


async def cmd_blogtudong(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        return
    st = load_state()
    arg = (context.args or [""])[0].lower()
    if arg in ("tat", "tắt", "off"):
        st["auto"]["on"] = False
    elif arg in ("bat", "bật", "on"):
        st["auto"]["on"], st["auto"]["chat_id"] = True, chat_id
    save_state(st)
    if st["auto"]["on"]:
        text = "⏰ Lịch blog: thứ 2 và thứ 5 lúc 9h, bot tự viết 1 bài + ảnh rồi gửi anh duyệt.\nTắt: /blogtudong tat"
    else:
        text = "⏸ Lịch blog đang TẮT. Bật: /blogtudong bat. Viết ngay: /blog"
    await _tg(update.message.reply_text, text)


async def on_button(update, context):
    from telegram.ext import ApplicationHandlerStop
    q = update.callback_query
    try:
        await _tg(q.answer)
    except Exception:
        pass
    chat_id = update.effective_chat.id
    try:
        action, draft_id = q.data.split(":", 1)
        d = drafts.get(draft_id)
        if not _allowed(chat_id):
            pass
        elif not d:
            await _tg(q.edit_message_text, "⚠️ Bản nháp này đã hết hạn (bot vừa khởi động lại). Gõ /blog để viết bài mới.")
        elif action == "bl_cancel":
            drafts.pop(draft_id, None)
            await _tg(q.edit_message_text, "❌ Đã bỏ bài nháp.")
        elif action == "bl_post":
            await _tg(q.edit_message_text, _summary(d) + "\n\n⏳ Đang đưa bài lên GitHub...")
            try:
                url = await asyncio.to_thread(publish_draft, d)
                drafts.pop(draft_id, None)
                await _tg(q.edit_message_text, f"✅ ĐÃ DUYỆT: {d['article']['title']}\n2h sáng bài lên web: {url}",
                          disable_web_page_preview=True)
            except (Exception, SystemExit) as e:
                await _tg(q.edit_message_text, _summary(d) + f"\n\n❌ Chưa đăng được: {e}", reply_markup=_keyboard(draft_id))
        elif action == "bl_img":
            await _tg(q.edit_message_text, "🖼 Đang tạo 2 ảnh khác...")
            d["images"], d["image_note"] = await asyncio.to_thread(render_images, d["topic"], d["article"])
            await _send_draft(context.bot, chat_id, d)
        elif action == "bl_text":
            await _tg(q.edit_message_text, "✍️ Đang viết lại bài và tạo ảnh mới...")

            def redo():
                d["article"] = write_article(d["topic"], previous=d["article"])
                d["images"], d["image_note"] = render_images(d["topic"], d["article"])
            await asyncio.to_thread(redo)
            await _send_draft(context.bot, chat_id, d)
    except (Exception, SystemExit) as e:
        logger.error("Nút blog lỗi", exc_info=True)
        try:
            await context.bot.send_message(chat_id=chat_id, text=f"❌ {e}")
        except Exception:
            pass
    raise ApplicationHandlerStop


def due_now(auto: dict, now: datetime) -> bool:
    if not auto.get("on") or not auto.get("chat_id") or now.weekday() not in DEFAULT_SCHEDULE["days"]:
        return False
    hh, mm = map(int, DEFAULT_SCHEDULE["time"].split(":"))
    minutes = now.hour * 60 + now.minute - (hh * 60 + mm)
    return 0 <= minutes < 180 and auto.get("done") != now.strftime("%Y-%m-%d")


async def scheduler_loop(bot):
    while True:
        try:
            st = load_state()
            now = datetime.now()
            if due_now(st["auto"], now):
                st["auto"]["done"] = now.strftime("%Y-%m-%d")
                save_state(st)
                await _tg(bot.send_message, chat_id=st["auto"]["chat_id"], text="⏰ Tới lịch viết bài blog, em đang viết + tạo ảnh...")
                await _make_and_send(bot, st["auto"]["chat_id"], [])
        except (Exception, SystemExit):
            logger.error("blog scheduler lỗi", exc_info=True)
        await asyncio.sleep(60)


def register(app) -> None:
    """Gắn lệnh blog vào bot Telegram có sẵn (bot marketing)."""
    from telegram.ext import CommandHandler, CallbackQueryHandler
    app.add_handler(CommandHandler("blog", cmd_blog), group=-1)
    app.add_handler(CommandHandler("blogtudong", cmd_blogtudong), group=-1)
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^bl_"), group=-1)

    previous = app.post_init

    async def _post_init(application):
        if previous:
            await previous(application)
        application.create_task(scheduler_loop(application.bot))

    app.post_init = _post_init
