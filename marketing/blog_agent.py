"""
AGENT VIẾT BÀI BLOG SEO CHO WEB FITMAN (chạy trong bot marketing trên máy kyle)
==============================================================================
Quy trình 1 bài:
  1. Chọn chủ đề kế tiếp trong seo_auto/blog_topics.json (hoặc chủ đề anh gõ)
  2. AI (OpenAI) viết bài theo dàn ý kiểu claude-seo + bảng sự thật của shop, tự kiểm
     giá/size/link/không nhắc sàn (dùng chung seo_auto/write_post.py)
  3. Gửi toàn bài lên Telegram, rồi ComfyUI (Qwen Image, blog_images.py) vẽ 6 ảnh người mẫu mặc
     đúng mẫu áo của bài, xen kẽ quay mặt trước / quay lưng, xong ảnh nào gửi ảnh đó
  4. Dưới mỗi ảnh: nút ⭐ Ảnh đầu bài / 📍 Ảnh giữa bài. Tin tóm tắt: nút Đăng / Lên web ngay /
     Vẽ thêm 4 ảnh / Viết lại bài / Bỏ
  5. "Đăng": bài + 2 ảnh đã chọn vào nhánh blog-cho-dang, 2h sáng GitHub tự đưa lên web (Render
     chạy lại lúc vắng khách). "Lên web ngay": đẩy thẳng lên main, web chạy lại ngay (mất chat dở).

Lệnh Telegram:
  /blog                       -> chủ đề kế tiếp trong danh sách
  /blog cách phối đồ gym      -> viết theo chủ đề anh gõ
  /blog B1 áo bóng rổ đi tập  -> chủ đề anh gõ, ảnh mặc mẫu B1
  /blog sua [slug]            -> giữ chữ bài đã đăng, vẽ lại ảnh (không ghi slug = bài đăng gần nhất);
                                 bài còn trong hàng chờ 2h thì rút ra tới khi anh đăng lại
  /blogtudong                 -> xem lịch (mặc định thứ 2 và thứ 5, 9h sáng gửi nháp)
  /blogtudong tat | bat       -> tắt / bật lịch

Chạy tay trên máy (gửi vào Telegram của chủ shop, bot đang chạy vẫn nhận nút bấm):
  python blog_agent.py --sua [slug]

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
import hashlib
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
# Bản nháp lưu ra đĩa (bot khởi động lại vẫn bấm nút được; lệnh chạy tay dùng chung với bot)
DRAFT_DIR = Path(os.getenv("BLOG_DRAFT_DIR", str(BASE_DIR / "blog_drafts")))
FIRST_BATCH = int(os.getenv("BLOG_IMAGE_COUNT", "6"))
MORE_BATCH = 4
MAX_INSIDE = 6  # ảnh rải trong bài (ngoài ảnh đầu bài): kyle 23/12 muốn bài nhiều ảnh, có đủ các mẫu trong bài
MAX_PRODUCTS = 3  # số mẫu áo được vẽ cho 1 bài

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
    # encoding utf-8: Windows mặc định cp1252 làm hỏng chữ tiếng Việt khi đọc bài bằng git show
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=timeout)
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
                       for i in data["images"][:3]],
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
        top = max(0, (h - nh) // 10)  # giữ trọn đầu người mẫu
        im = im.crop((0, top, w, top + nh))
    im = im.resize((IMG_W, IMG_H), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=86, optimize=True, progressive=True)
    return buf.getvalue()


# Mẫu in lưng mà mô tả không có chữ "lưng" (xem ảnh sản phẩm 22/12)
BACK_PRINT_IDS = {"R2", "CBUM_07", "CBUM_47", "WOLVES_07_WHITE"}


def _site_root() -> Path:
    """Bản main mới nhất (_blog_repo) nếu có, vì thư mục project trên máy có thể chưa pull."""
    return GIT_DIR if (GIT_DIR / "backend" / "app" / "data" / "catalog_individual.json").exists() else ROOT_DIR


def load_catalog() -> list[dict]:
    root = _site_root()
    items = json.loads((root / "backend" / "app" / "data" / "catalog_individual.json").read_text(encoding="utf-8"))
    out = []
    for p in items:
        img = p.get("image", "")
        rel = img[len("/static/"):] if img.startswith("/static/") else img.lstrip("/")
        path = root / "static" / rel
        if path.exists():
            out.append({**p, "image_path": str(path)})
    if not out:
        import fanpage_agent
        return fanpage_agent.load_catalog()
    return out


def _find(code: str, catalog: list[dict]) -> dict | None:
    c = code.strip().upper().replace("-", "_")
    return next((p for p in catalog if str(p.get("id", "")).upper() == c), None)


def pick_products(topic: dict, catalog: list[dict]) -> list[dict]:
    """Các mẫu áo của bài (bỏ qua quần), tối đa MAX_PRODUCTS, không có thì B1."""
    out: list[dict] = []
    for code in (topic.get("products") or "").split(","):
        p = _find(code, catalog) if code.strip() else None
        if p and p.get("category") != "quan" and p not in out:
            out.append(p)
    return out[:MAX_PRODUCTS] or [_find("B1", catalog) or catalog[0]]


def pick_product(topic: dict, catalog: list[dict]) -> dict:
    return pick_products(topic, catalog)[0]


def _products(d: dict) -> list[tuple[dict, dict]]:
    """[(mẫu, khung ảnh)] của bản nháp; bản nháp cũ chỉ có 1 mẫu."""
    if d.get("products"):
        return [(p, d["views_by"][p["id"]]) for p in d["products"] if p["id"] in d.get("views_by", {})]
    return [(d["product"], d["views"])]


def _product_views(d: dict, pid: str | None) -> tuple[dict, dict]:
    pairs = _products(d)
    return next(((p, v) for p, v in pairs if p["id"] == pid), pairs[0])


def short_name(product: dict) -> str:
    name = re.sub(r"(?i)^áo thun gym oversize fitman\s*", "", str(product.get("name", ""))).strip()
    return f"{name} {product['id']}".strip() if name else product["id"]


def is_back_print(product: dict) -> bool:
    return product["id"].upper() in BACK_PRINT_IDS or "lưng" in str(product.get("desc", "")).lower()


def plan_shots(d: dict, count: int) -> list[tuple[int, str, str]]:
    """(số bối cảnh, hướng, mã mẫu) cho `count` ảnh tiếp theo: lần lượt từng mẫu trong bài, mỗi mẫu xen kẽ
    mặt trước / mặt sau, đổi bối cảnh mỗi ảnh. 1 mẫu: trước, sau, trước... 3 mẫu: mỗi mẫu đủ 2 mặt sau 6 ảnh."""
    pairs = _products(d)
    n_scenes = max(1, len(d["article"]["images"]))
    start = d.get("shots", 0)
    d["shots"] = start + count
    out = []
    for i in range(start, start + count):
        k = i % len(pairs)
        product, views = pairs[k]
        sides = [s for s in ("front", "back") if views.get(s)] or ["back" if is_back_print(product) else "front"]
        out.append((i % n_scenes, sides[(i // len(pairs) + k) % len(sides)], product["id"]))
    return out


def _guessed(d: dict, side: str, pid: str | None = None) -> bool:
    try:
        import blog_images
        return blog_images.guessed_print(_product_views(d, pid)[1], side)
    except Exception:
        return False


def render_candidate(d: dict, scene_idx: int, side: str, pid: str | None = None,
                     variant: int | None = None, pose: str | None = None) -> tuple[bytes, str]:
    import blog_images
    scene = d["article"]["images"][scene_idx]["scene"]
    product, views = _product_views(d, pid)
    raw, note = blog_images.render(product, scene, side, views, random.randint(1, 10**14), variant=variant,
                                   pose=pose)
    return to_blog_jpeg(raw), note


def next_pose(d: dict, side: str) -> str:
    """Tư thế cho ảnh kế tiếp (bỏ qua tư thế anh đã bấm 👎), lưu kèm ảnh để biết cấm tư thế nào khi anh chê."""
    try:
        import blog_images
        return blog_images.pick_pose(blog_images.config(), side, pose_variant(d, side))
    except Exception:
        return ""


def next_shot(d: dict, queue: list) -> tuple[tuple[int, str, str] | None, int | None]:
    """Ảnh kế tiếp cần vẽ: theo lượt đã lên kế hoạch, hết thì vẽ thay các ảnh anh vừa bấm 👎
    (cùng mẫu, cùng mặt, bối cảnh kế tiếp). Trả (ảnh, số ảnh bị thay) hoặc (None, None) khi hết việc."""
    if queue:
        return queue.pop(0), None
    n_scenes = max(1, len(d["article"]["images"]))
    while d.get("redo"):
        n = d["redo"].pop(0)
        old = _cand(d, n)
        if old and old.get("bad"):
            return ((old.get("scene", 0) + 1) % n_scenes, old["side"], old.get("pid")), n
    return None, None


REJECT_REASONS = {  # mã: (nút, dòng ghi dưới ảnh)
    "p": ("🧍 Tư thế, dáng ảo", "tư thế này không dùng nữa ở các bài sau"),
    "l": ("💡 Áo sáng lệch ánh sáng", "lỗi ánh sáng áo, em vẽ lại"),
    "o": ("🤷 Lý do khác", "em vẽ ảnh khác"),
}


def reject(d: dict, n: int, reason: str = "p") -> dict | None:
    """Anh bấm 👎 ảnh n rồi chọn lý do: bỏ ảnh khỏi bài, xếp lượt vẽ ảnh khác thay. Chỉ lý do "tư thế"
    mới cấm tư thế của ảnh (kyle 24/12: Ảnh 5 ảo vì áo trắng sáng quá, không phải vì tư thế)."""
    c = _cand(d, n)
    if not c or c.get("bad"):
        return None
    reason = reason if reason in REJECT_REASONS else "o"
    c["bad"], c["reject_reason"] = True, reason
    if d.get("hero") == n:
        d["hero"] = None
    picks = _inside_picks(d)
    if picks is not None and n in picks:
        d["inside"], d["inside_set"], d["mid"] = [x for x in picks if x != n], True, None
    if reason == "p" and c.get("pose"):
        import blog_images
        blog_images.ban_pose(c["side"], c["pose"])
    d.setdefault("redo", []).append(n)
    return c


def unreject(d: dict, n: int) -> dict | None:
    """↩️ Lấy lại ảnh đã chê: ảnh dùng lại được, bỏ cấm tư thế, chưa kịp vẽ ảnh thay thì thôi không vẽ."""
    c = _cand(d, n)
    if not c or not c.get("bad"):
        return None
    c["bad"] = False
    if n in d.get("redo", []):
        d["redo"].remove(n)
    if c.pop("reject_reason", "p") == "p" and c.get("pose"):
        import blog_images
        blog_images.ban_pose(c["side"], c["pose"], banned=False)
    return c


def pose_variant(d: dict, side: str) -> int:
    """Số tư thế cho ảnh kế tiếp của mặt này: mỗi ảnh một tư thế, mỗi bài bắt đầu ở tư thế khác nhau."""
    start = int(hashlib.md5(str(d.get("id", "")).encode()).hexdigest(), 16) % 97
    return start + d.get("poses_used", {}).get(side, 0)


def cand_alt(d: dict, scene_idx: int, side: str, pid: str | None) -> str:
    """Chú thích ảnh = bối cảnh AI viết + tên mẫu thật đang mặc (để ảnh R4 không ghi nhầm B1)."""
    product = _product_views(d, pid)[0]
    return f"{d['article']['images'][scene_idx]['alt']} - áo {short_name(product)}, {SIDE_VI[side]}"


def _inside_picks(d: dict) -> list[int] | None:
    """Ảnh anh đã bấm 📍 (theo thứ tự bấm), None = anh chưa bấm. Bản nháp cũ chỉ có 1 ảnh "mid"."""
    if d.get("inside_set"):
        return list(d.get("inside") or [])
    if d.get("mid") is not None:
        return [d["mid"]]
    return None


def chosen(d: dict) -> tuple[int | None, list[int]]:
    """(ảnh đầu bài, các ảnh rải trong bài). Anh chưa chọn thì lấy ảnh đầu tiên làm ảnh đầu bài và
    tối đa MAX_INSIDE ảnh kế tiếp (vẽ xen kẽ mặt trước / mặt sau nên tự có cả 2 mặt)."""
    by_n = {c["n"]: c for c in d.get("cands", []) if not c.get("bad")}  # bỏ ảnh anh đã bấm 👎
    picks = _inside_picks(d)
    inside = [n for n in (picks or []) if n in by_n]
    hero = d.get("hero") if d.get("hero") in by_n else None
    if hero is not None and hero in inside:
        inside.remove(hero)
    if hero is None:
        rest = [n for n in by_n if n not in inside]
        hero = rest[0] if rest else None
    if picks is None and hero is not None:
        inside = [n for n in by_n if n != hero][:MAX_INSIDE]
    return hero, inside[:MAX_INSIDE]


def toggle_inside(d: dict, n: int) -> str:
    """Bấm 📍: thêm ảnh vào bài, bấm lần nữa thì bỏ. Lần bấm đầu tiên bắt đầu từ danh sách trống."""
    inside = _inside_picks(d) or []
    note = ""
    if n in inside:
        inside.remove(n)
    else:
        inside.append(n)
        if len(inside) > MAX_INSIDE:
            note = f" (tối đa {MAX_INSIDE} ảnh, bỏ ảnh {inside.pop(0)})"
        if d.get("hero") == n:
            d["hero"] = None
    d["inside"], d["inside_set"], d["mid"] = inside, True, None
    return note


def picks_text(d: dict) -> str:
    hero, inside = chosen(d)
    return f"Đầu bài: ảnh {hero} • Trong bài: " + (", ".join(f"ảnh {n}" for n in inside) or "không có")


# ------------------------------------------------------------------
# BẢN NHÁP (lưu ra đĩa)
# ------------------------------------------------------------------
def _ddir(draft_id: str) -> Path:
    return DRAFT_DIR / re.sub(r"[^a-z0-9]", "", draft_id.lower())


def cand_path(d: dict, n: int) -> Path:
    return _ddir(d["id"]) / f"anh_{n}.jpg"


def save_draft(d: dict) -> None:
    folder = _ddir(d["id"])
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / "draft.tmp"
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, folder / "draft.json")
    drafts[d["id"]] = d


def get_draft(draft_id: str) -> dict | None:
    d = drafts.get(draft_id)
    if d is not None:
        return d
    try:
        d = json.loads((_ddir(draft_id) / "draft.json").read_text(encoding="utf-8"))
    except Exception:
        return None
    d["drawing"] = False  # nạp lại từ đĩa = bot vừa khởi động lại, không còn đang vẽ
    drafts[draft_id] = d
    return d


def clean_old_drafts(days: int = 14) -> None:
    import shutil
    if not DRAFT_DIR.exists():
        return
    limit = datetime.now().timestamp() - days * 86400
    for f in DRAFT_DIR.iterdir():
        try:
            if f.is_dir() and f.stat().st_mtime < limit:
                shutil.rmtree(f, ignore_errors=True)
        except OSError:
            pass


def _new_draft(topic: dict, article: dict, fixing: bool = False) -> dict:
    import blog_images
    catalog = load_catalog()
    products, views_by = [], {}
    for i, p in enumerate(pick_products(topic, catalog)):
        try:
            views_by[p["id"]] = blog_images.find_views(p, _site_root() / "static", is_back_print(p))
            products.append(p)
        except Exception:  # noqa: BLE001  mẫu phụ lỗi thì bỏ, mẫu đầu lỗi thì báo
            if i == 0:
                raise
            logger.warning(f"Không tìm được khung ảnh mẫu {p['id']}, bỏ qua", exc_info=True)
    product, views = products[0], views_by[products[0]["id"]]
    d = {"id": uuid.uuid4().hex[:10], "topic": topic, "article": article, "product": product,
         "views": views, "products": products, "views_by": views_by, "cands": [], "hero": None,
         "inside": [], "inside_set": False, "shots": 0, "fixing": fixing,
         "drawing": False, "closed": False, "queued": False, "summary_msg": None}
    save_draft(d)
    return d


def create_draft(args: list[str] | None = None) -> dict:
    refresh_code()
    topic = choose_topic(args or [])
    return _new_draft(topic, write_article(topic))


# ------------------------------------------------------------------
# VẼ LẠI ẢNH CHO BÀI ĐÃ ĐĂNG (giữ nguyên chữ)
# ------------------------------------------------------------------
FIX_SCENES = [
    ("old concrete neighborhood basketball court in Vietnam on an overcast afternoon, chain-link fence, trees and low "
     "houses behind him", "sân bóng rổ ngoài trời"),
    ("quiet tree-lined street in a Vietnamese city in open shade", "đi dạo phố"),
    ("outdoor workout area with pull-up bars in a Vietnamese park on a cloudy morning", "công viên tập thể dục ngoài trời"),
]


def _front_matter(md: str) -> tuple[dict, str]:
    m = re.match(r"(?s)^---\n(.*?)\n---\n(.*)$", md.replace("\r\n", "\n"))
    if not m:
        raise ValueError("file bài không có phần đầu ---")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    return meta, m.group(2)


def _main_has(rel: str) -> bool:
    return (GIT_DIR / rel).exists()


def load_post_for_fix(slug: str | None) -> tuple[dict, dict, bool]:
    """(topic, article, đang_trong_hàng_chờ_chưa_lên_web)."""
    update_code()
    _run(["git", "-C", str(GIT_DIR), "fetch", "origin", QUEUE_BRANCH])
    if not slug:
        published = load_state()["published"]
        if not published:
            raise ValueError("chưa có bài nào đăng từ bot. Gõ /blog sua <slug bài>")
        slug = published[-1]
    slug = slug.strip().strip("/").split("/")[-1]
    rel = f"{POSTS_REL}/{slug}.md"
    if _main_has(rel):
        md, waiting = (GIT_DIR / rel).read_text(encoding="utf-8"), False
    else:
        try:
            md = _run(["git", "-C", str(GIT_DIR), "show", f"origin/{QUEUE_BRANCH}:{rel}"])
        except RuntimeError:
            raise ValueError(f"không thấy bài {slug} trên web lẫn hàng chờ")
        waiting = True
    meta, body = _front_matter(md)
    old_images = []  # ảnh đang có trong bài: giữ làm ảnh để chọn, anh không phải vẽ lại từ đầu
    if str(meta.get("image", "")).startswith(f"/{IMAGES_REL}/"):
        old_images.append({"src": meta["image"], "alt": meta.get("image_alt", ""), "hero": True})
    for alt, src in re.findall(r"(?m)^!\[([^\]]*)\]\((/static/blog/[^)\s]+)\)\s*$", body):
        if src not in {o["src"] for o in old_images}:
            old_images.append({"src": src, "alt": alt, "hero": False})
    body = re.sub(r"(?m)^!\[[^\]]*\]\([^)]*\)\s*$\n?", "", body)
    body = re.sub(r"\n{3,}", "\n\n", body).strip()
    kw = meta.get("keyword", slug.replace("-", " "))
    topic = {"slug": slug, "keyword": kw, "products": meta.get("products", "B1"), "angle": ""}
    article = {"title": meta.get("title", slug), "description": meta.get("description", ""), "body": body,
               "images": [{"scene": sc, "alt": f"Người mẫu mặc áo gym oversize ở {where} - {kw}"}
                          for sc, where in FIX_SCENES],
               "model": "giữ chữ bài cũ", "old_images": old_images}
    return topic, article, waiting


def _read_post_image(src: str, waiting: bool) -> bytes | None:
    rel = src.lstrip("/")
    if not waiting:
        path = GIT_DIR / rel
        return path.read_bytes() if path.exists() else None
    r = subprocess.run(["git", "-C", str(GIT_DIR), "show", f"origin/{QUEUE_BRANCH}:{rel}"], capture_output=True)
    return r.stdout if r.returncode == 0 and r.stdout else None


def add_old_candidates(d: dict, old: list[tuple[dict, bytes]]) -> None:
    """Ảnh cũ của bài thành ảnh 1, 2, ...; giữ nguyên chỗ cũ (đầu bài / trong bài) cho tới khi anh đổi."""
    inside = []
    for info, data in old:
        n = max([c["n"] for c in d["cands"]] or [0]) + 1
        cand_path(d, n).parent.mkdir(parents=True, exist_ok=True)
        cand_path(d, n).write_bytes(data)
        d["cands"].append({"n": n, "side": "old", "scene": None, "pid": None, "alt": info["alt"], "old": True})
        if info["hero"] and d.get("hero") is None:
            d["hero"] = n
        else:
            inside.append(n)
    if old:
        d["inside"], d["inside_set"] = inside[:MAX_INSIDE], True
    save_draft(d)


def unqueue(slug: str) -> None:
    """Rút bài khỏi hàng chờ 2h (chưa lên web) để ảnh cũ không lên web trước khi anh chọn ảnh mới."""
    files = {f"{POSTS_REL}/{slug}.md": None, **{f"{IMAGES_REL}/{slug}-{k}.jpg": None for k in range(1, MAX_INSIDE + 2)}}
    push_files(files, f"Rút bài blog khỏi hàng chờ để vẽ lại ảnh: {slug}", QUEUE_BRANCH)
    st = load_state()
    st["published"] = [x for x in st["published"] if x != slug]
    save_state(st)


def create_fix_draft(slug: str | None) -> tuple[dict, bool]:
    topic, article, waiting = load_post_for_fix(slug)
    old = [(o, data) for o in article.get("old_images", []) if (data := _read_post_image(o["src"], waiting))]
    if waiting:
        unqueue(topic["slug"])
    d = _new_draft(topic, article, fixing=True)
    add_old_candidates(d, old)
    return d, waiting


# ------------------------------------------------------------------
# GHÉP FILE BÀI
# ------------------------------------------------------------------
def _cand(d: dict, n: int | None) -> dict | None:
    return next((c for c in d.get("cands", []) if c["n"] == n), None)


def place_images(body: str, imgs: list[str]) -> str:
    """Rải ảnh đều giữa các mục ## (không chèn trước mục đầu tiên, để mở bài + mục 1 liền ảnh đầu bài).
    Nhiều ảnh hơn số chỗ thì một chỗ có 2 ảnh liền nhau."""
    if not imgs:
        return body
    parts = re.split(r"(?m)^(?=## )", body)
    slots = list(range(2, len(parts)))  # chèn trước mục ## thứ 2, 3, ... (parts[0] là mở bài)
    if not slots:
        return body.rstrip() + "".join("\n\n" + img for img in imgs)
    groups: dict[int, list[str]] = {}
    for i, img in enumerate(imgs):
        groups.setdefault(slots[int((i + 0.5) * len(slots) / len(imgs))], []).append(img)
    for p in sorted(groups, reverse=True):
        parts[p - 1] = parts[p - 1].rstrip("\n") + "\n\n"
        parts.insert(p, "".join(img + "\n\n" for img in groups[p]))
    return "".join(parts)


def _mentioned_products(body: str, ids: str) -> str:
    """Chỉ ghi mẫu bài thật sự nhắc tới, để cuối bài không hiện mẫu không liên quan (kyle 23/12)."""
    try:
        return ", ".join(_wp().blog.mentioned_ids(body, ids))
    except Exception:  # noqa: BLE001  (chưa có bản main mới): lọc theo mã ghi trong bài / trong link
        keep = [x.strip() for x in ids.split(",") if x.strip() and re.search(
            rf"(?<![A-Za-z0-9]){re.escape(x.strip()).replace('_', '[_ -]?')}(?![A-Za-z0-9])", body, re.I)]
        return ", ".join(keep)


def build_markdown(d: dict) -> str:
    a, slug = d["article"], d["topic"]["slug"]
    hero, inside = chosen(d)
    hero_alt = _cand(d, hero)["alt"] if _cand(d, hero) else a["images"][0]["alt"]
    imgs = [f"![{_cand(d, n)['alt']}](/{IMAGES_REL}/{slug}-{k + 2}.jpg)" for k, n in enumerate(inside)]
    body = place_images(a["body"], imgs)
    products = _mentioned_products(a["body"], d["topic"].get("products", ""))
    day = datetime.now().strftime("%Y-%m-%d")
    return (f"---\ntitle: {a['title']}\ndescription: {a['description']}\ndate: {day}\n"
            f"keyword: {d['topic']['keyword']}\nproducts: {products}\n"
            f"image: /{IMAGES_REL}/{slug}-1.jpg\nimage_alt: {hero_alt}\n---\n\n{body.strip()}\n")


# ------------------------------------------------------------------
# 5. ĐẨY LÊN GITHUB (nhánh blog-cho-dang, và main nếu "Lên web ngay")
# ------------------------------------------------------------------
def _files(d: dict) -> dict[str, bytes | None]:
    slug = d["topic"]["slug"]
    hero, inside = chosen(d)
    files: dict[str, bytes | None] = {f"{POSTS_REL}/{slug}.md": build_markdown(d).encode("utf-8"),
                                      f"{IMAGES_REL}/{slug}-1.jpg": cand_path(d, hero).read_bytes()}
    for k in range(MAX_INSIDE):  # ô thừa = xoá ảnh cũ của lần đăng trước
        files[f"{IMAGES_REL}/{slug}-{k + 2}.jpg"] = cand_path(d, inside[k]).read_bytes() if k < len(inside) else None
    return files


def _push_api(files: dict[str, bytes | None], message: str, branch: str) -> None:
    api = f"https://api.github.com/repos/{GITHUB_REPO}"
    h = {"Authorization": f"Bearer {GITHUB_TOKEN}", "Accept": "application/vnd.github+json"}

    def call(method, path, **kw):
        r = requests.request(method, api + path, headers=h, timeout=60, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"GitHub {method} {path}: {r.status_code} {r.text[:200]}")
        return r.json()

    ref = call("GET", f"/git/ref/heads/{branch}")
    base = ref["object"]["sha"]
    base_tree = call("GET", f"/git/commits/{base}")["tree"]["sha"]
    existing = {t["path"] for t in call("GET", f"/git/trees/{base_tree}", params={"recursive": "1"})["tree"]}
    tree = []
    for path, data in files.items():
        if data is None:
            if path in existing:
                tree.append({"path": path, "mode": "100644", "type": "blob", "sha": None})
            continue
        blob = call("POST", "/git/blobs", json={"content": base64.b64encode(data).decode(), "encoding": "base64"})
        tree.append({"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]})
    if not tree:
        return
    new_tree = call("POST", "/git/trees", json={"base_tree": base_tree, "tree": tree})
    if new_tree["sha"] == base_tree:
        return  # không có gì đổi
    commit = call("POST", "/git/commits", json={"message": message, "tree": new_tree["sha"], "parents": [base]})
    call("PATCH", f"/git/refs/heads/{branch}", json={"sha": commit["sha"]})


def _git_in(folder: Path, *args: str) -> str:
    return _run(["git", "-C", str(folder), *args], timeout=300)


def _write_and_commit(folder: Path, files: dict[str, bytes | None], message: str) -> bool:
    for path, data in files.items():
        target = folder / path
        if data is None:
            _git_in(folder, "rm", "-q", "--ignore-unmatch", "--", path)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        _git_in(folder, "add", "--", path)
    if subprocess.run(["git", "-C", str(folder), "diff", "--cached", "--quiet"]).returncode == 0:
        return False  # không có gì đổi
    _git_in(folder, "-c", "user.name=fitman-blog-bot", "-c", "user.email=blog-bot@fitman.local",
            "commit", "-q", "-m", message)
    return True


def _push_git(files: dict[str, bytes | None], message: str, branch: str) -> None:
    update_code()
    if branch == "main":
        folder = GIT_DIR  # update_code() vừa đưa về đúng origin/main
    else:
        folder = QUEUE_DIR
        if not (QUEUE_DIR / ".git").exists():
            _run(["git", "-C", str(GIT_DIR), "fetch", "origin", branch])
            _run(["git", "-C", str(GIT_DIR), "worktree", "prune"])
            _run(["git", "-C", str(GIT_DIR), "worktree", "add", "-B", branch, str(QUEUE_DIR), f"origin/{branch}"])
    for attempt in range(2):
        _git_in(folder, "fetch", "origin", branch)
        _git_in(folder, "reset", "-q", "--hard", f"origin/{branch}")
        if not _write_and_commit(folder, files, message):
            return
        try:
            _git_in(folder, "push", "origin", f"HEAD:{branch}")
            return
        except RuntimeError:
            if attempt:
                raise  # lần 2 vẫn bị từ chối (nhánh vừa đổi): báo lỗi


def push_files(files: dict[str, bytes | None], message: str, branch: str) -> None:
    if GITHUB_TOKEN:
        _push_api(files, message, branch)
    else:
        _push_git(files, message, branch)


def publish_draft(d: dict, now: bool = False) -> str:
    """Đăng = vào hàng chờ 2h. now=True: vào hàng chờ + đẩy thẳng lên main (web chạy lại ngay)."""
    slug = d["topic"]["slug"]
    files = _files(d)
    push_files(files, f"Bài blog đã duyệt (Telegram): {slug}", QUEUE_BRANCH)
    if now:
        # Hàng chờ cũng có bản này, nên 2h sáng chép sang main không đổi gì thêm
        push_files(files, f"Đăng bài blog ngay (Telegram): {slug}", "main")
    st = load_state()
    if slug not in st["published"]:
        st["published"].append(slug)
    save_state(st)
    return f"{SITE_URL}/blog/{slug}"


# ------------------------------------------------------------------
# TELEGRAM
# ------------------------------------------------------------------
def _keyboard(d: dict):
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup
    i = d["id"]
    if d.get("queued"):
        return InlineKeyboardMarkup([[B("⚡ Lên web ngay (không đợi 2h)", callback_data=f"bl_now:{i}")]])
    return InlineKeyboardMarkup([
        [B("✅ Đăng (2h sáng tự lên web)", callback_data=f"bl_post:{i}")],
        [B("⚡ Đăng và lên web ngay", callback_data=f"bl_now:{i}")],
        [B(f"🎨 Vẽ thêm {MORE_BATCH} ảnh", callback_data=f"bl_more:{i}"),
         B("✍️ Viết lại bài", callback_data=f"bl_text:{i}")],
        [B("❌ Bỏ", callback_data=f"bl_cancel:{i}")],
    ])


def _pick_keyboard(draft_id: str, n: int):
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup
    return InlineKeyboardMarkup([[B("⭐ Ảnh đầu bài", callback_data=f"bl_h:{draft_id}:{n}"),
                                  B("📍 Thêm/bỏ trong bài", callback_data=f"bl_m:{draft_id}:{n}")],
                                 [B("👎 Ảnh ảo: bỏ, vẽ ảnh khác", callback_data=f"bl_x:{draft_id}:{n}")]])


def _reason_keyboard(draft_id: str, n: int):
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup
    r = {k: B(v[0], callback_data=f"bl_xr:{draft_id}:{n}:{k}") for k, v in REJECT_REASONS.items()}
    return InlineKeyboardMarkup([[r["p"], r["l"]],
                                 [r["o"], B("↩️ Thôi, giữ ảnh", callback_data=f"bl_xc:{draft_id}:{n}")]])


def _undo_keyboard(draft_id: str, n: int):
    from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup
    return InlineKeyboardMarkup([[B("↩️ Lấy lại ảnh này", callback_data=f"bl_u:{draft_id}:{n}")]])


REJECT_MARK = "\n👎 ĐÃ BỎ ảnh này"


def reject_note(reason: str) -> str:
    return f"{REJECT_MARK}: {REJECT_REASONS.get(reason, REJECT_REASONS['o'])[1]}."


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


SIDE_VI = {"front": "mặt trước", "back": "mặt sau"}


def _summary(d: dict) -> str:
    a = d["article"]
    words = len(re.findall(r"\w+", a["body"]))
    picked = "" if d.get("hero") or _inside_picks(d) is not None else " (anh chưa chọn, em lấy tạm)"
    good = [c for c in d.get("cands", []) if not c.get("bad")]
    if good:
        dropped = len(d["cands"]) - len(good)
        pics = (f"🖼 {len(good)} ảnh mẫu {', '.join(p['id'] for p, _ in _products(d))}"
                f"{f' (đã bỏ {dropped} ảnh ảo)' if dropped else ''}. {picks_text(d)}{picked}.\n"
                f"Đổi: ⭐ chọn ảnh đầu bài, 📍 thêm/bỏ ảnh trong bài (tối đa {MAX_INSIDE}), 👎 bỏ ảnh ảo và vẽ "
                "ảnh khác, bấm dưới từng ảnh.")
    else:
        pics = "🖼 Chưa có ảnh nào."
    if d.get("drawing"):
        pics += "\n🎨 Đang vẽ tiếp, xong ảnh nào em gửi ảnh đó."
    url = f"{SITE_URL}/blog/{d['topic']['slug']}"
    if d.get("queued"):
        tail = (f"✅ ĐÃ DUYỆT, bài đang trong hàng chờ. 2h sáng web tự đăng, SAU 2h mới mở được: {url}\n"
                "Muốn lên ngay thì bấm ⚡ (web chạy lại khoảng 5 phút, khách đang chat dở bị mất lịch sử chat).")
    else:
        tail = ("✅ Đăng: bài vào hàng chờ, 2h sáng web tự đăng (trước 2h bấm link sẽ báo không tồn tại).\n"
                "⚡ Lên web ngay: khoảng 5 phút sau mở được, nhưng web chạy lại nên khách đang chat dở bị mất lịch sử chat.\n"
                f"Địa chỉ bài: {url}")
    head = "📝 VẼ LẠI ẢNH CHO BÀI" if d.get("fixing") else "📝 BÀI BLOG NHÁP"
    return (f"{head}\n{a['title']}\n\nMô tả Google: {a['description']}\n"
            f"{words} chữ • AI {a.get('model', '')}\n{pics}\n\n{tail}")


async def _tg(func, *args, **kwargs):
    from fanpage_agent import _tg as fp_tg
    return await fp_tg(func, *args, **kwargs)


def _allowed(chat_id: int) -> bool:
    from fanpage_agent import _allowed as fp_allowed
    return fp_allowed(chat_id)


async def _send_article(bot, chat_id: int, d: dict):
    a = d["article"]
    for part in _chunks(f"📝 {a['title']}\n\n" + _readable(a["body"])):
        await _tg(bot.send_message, chat_id=chat_id, text=part, disable_web_page_preview=True)


async def _send_summary(bot, chat_id: int, d: dict):
    old = d.get("summary_msg")
    if old:
        try:
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=old, reply_markup=None)
        except Exception:
            pass
    m = await _tg(bot.send_message, chat_id=chat_id, text=_summary(d)[:4000], reply_markup=_keyboard(d),
                  disable_web_page_preview=True)
    d["summary_msg"] = getattr(m, "message_id", None)
    save_draft(d)


async def _refresh_summary(bot, chat_id: int, d: dict):
    if not d.get("summary_msg"):
        return
    try:
        await bot.edit_message_text(chat_id=chat_id, message_id=d["summary_msg"], text=_summary(d)[:4000],
                                    reply_markup=None if d.get("closed") else _keyboard(d),
                                    disable_web_page_preview=True)
    except Exception:
        pass  # tin cũ quá / không đổi gì


async def _draw(bot, chat_id: int, d: dict, count: int):
    """Vẽ `count` ảnh, xong ảnh nào gửi ảnh đó kèm nút chọn, cuối cùng gửi tin tóm tắt có nút Đăng."""
    d["drawing"] = True
    shots = plan_shots(d, count) if count else []
    save_draft(d)
    if shots:
        sides = [SIDE_VI[s] for s in ("front", "back") if any(x == s for _, x, _ in shots)]
        pids = list(dict.fromkeys(pid for _, _, pid in shots))
        await _tg(bot.send_message, chat_id=chat_id,
                  text=f"🎨 Đang vẽ {count} ảnh mặc mẫu {', '.join(pids)} ({' + '.join(sides)}), mỗi ảnh khoảng "
                       "2 phút (máy đang chơi game thì lâu hơn nhiều), xong ảnh nào em gửi ảnh đó. Anh bấm ⭐ chọn ảnh "
                       f"đầu bài, 📍 thêm ảnh vào trong bài (tối đa {MAX_INSIDE}), 👎 nếu ảnh nhìn ảo.")
    ok = fails = 0
    queue = list(shots)
    while not d.get("closed"):
        shot, replaces = next_shot(d, queue)
        if shot is None:
            break
        scene_idx, side, pid = shot
        n = max([c["n"] for c in d["cands"]] or [0]) + 1
        pose = next_pose(d, side)
        try:
            img, note = await asyncio.to_thread(render_candidate, d, scene_idx, side, pid, pose_variant(d, side),
                                                pose or None)
        except (Exception, SystemExit) as e:
            fails += 1
            logger.error("Vẽ ảnh blog lỗi", exc_info=True)
            await _tg(bot.send_message, chat_id=chat_id, text=f"⚠️ 1 ảnh vẽ lỗi: {str(e)[:300]}")
            if fails >= 2 and ok == 0:
                await _tg(bot.send_message, chat_id=chat_id,
                          text="❌ Vẽ lỗi liên tục, em dừng. Anh xem ComfyUI trên máy còn bật không rồi bấm Vẽ thêm.")
                break
            continue
        d.setdefault("poses_used", {})[side] = d.get("poses_used", {}).get(side, 0) + 1  # ảnh sau tư thế khác
        cand_path(d, n).write_bytes(img)
        alt = cand_alt(d, scene_idx, side, pid)
        d["cands"].append({"n": n, "side": side, "scene": scene_idx, "pid": pid, "note": note, "alt": alt,
                           "pose": pose})
        save_draft(d)
        ok += 1
        caption = f"Ảnh {n} • {pid} {SIDE_VI[side]} • {alt}\n({note})"
        if replaces:
            caption = f"(Thay ảnh {replaces}) " + caption
        if side == "back" and _guessed(d, side, pid):
            caption += "\n⚠️ Ảnh lưng mẫu này lấy từ ảnh ghép bị che một phần: xem kỹ chữ trên lưng trước khi chọn."
        await _tg(bot.send_photo, chat_id=chat_id, photo=io.BytesIO(img), caption=caption[:1000],
                  reply_markup=_pick_keyboard(d["id"], n))
    d["drawing"] = False
    save_draft(d)
    if not d.get("closed"):
        await _send_summary(bot, chat_id, d)


async def _make_and_send(bot, chat_id: int, args: list[str]):
    try:
        d = await asyncio.to_thread(create_draft, args)
        d["chat_id"] = chat_id
        await _send_article(bot, chat_id, d)
        await _draw(bot, chat_id, d, FIRST_BATCH)
    except (Exception, SystemExit) as e:  # SystemExit: không để lỗi AI làm tắt cả bot
        logger.error("blog lỗi", exc_info=True)
        try:
            await _tg(bot.send_message, chat_id=chat_id, text=f"❌ Bài blog lỗi: {e}")
        except Exception:
            pass


async def _fix_and_send(bot, chat_id: int, slug: str | None):
    try:
        d, waiting = await asyncio.to_thread(create_fix_draft, slug)
        d["chat_id"] = chat_id
        note = ("Bài đang chờ 2h sáng nên em đã RÚT khỏi hàng chờ, chọn xong anh bấm Đăng lại." if waiting else
                "Bài đang có trên web, chữ giữ nguyên. Chọn xong anh bấm Đăng để thay ảnh.")
        olds = [c for c in d["cands"] if c.get("old")]
        if olds:
            note += (f"\nẢnh 1-{len(olds)} là ảnh đang có trong bài, giữ nguyên chỗ cũ nếu anh không đổi. "
                     "📍 dưới ảnh cũ = bỏ khỏi bài, 📍 dưới ảnh mới = thêm vào bài.")
        await _tg(bot.send_message, chat_id=chat_id,
                  text=f"🖼 Vẽ thêm ảnh cho bài: {d['article']['title']}\n{note}")
        hero, inside = chosen(d)
        for c in olds:
            where = "đầu bài" if c["n"] == hero else ("trong bài" if c["n"] in inside else "chưa dùng")
            await _tg(bot.send_photo, chat_id=chat_id, photo=io.BytesIO(cand_path(d, c["n"]).read_bytes()),
                      caption=f"Ảnh {c['n']} • ảnh cũ, đang ở {where} • {c['alt']}"[:1000],
                      reply_markup=_pick_keyboard(d["id"], c["n"]))
        await _draw(bot, chat_id, d, FIRST_BATCH)
    except (Exception, SystemExit) as e:
        logger.error("blog sua lỗi", exc_info=True)
        try:
            await _tg(bot.send_message, chat_id=chat_id, text=f"❌ Vẽ lại ảnh lỗi: {e}")
        except Exception:
            pass


def _spawn(context, coro):
    """Chạy việc dài (vẽ ảnh 15-20 phút) ở nền để bot vẫn nhận nút bấm trong lúc vẽ."""
    app = getattr(context, "application", None)
    if app is not None:
        app.create_task(coro)
    else:
        asyncio.get_running_loop().create_task(coro)


async def cmd_blog(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        await _tg(update.message.reply_text, "⛔ Bạn không có quyền.")
        return
    st = load_state()
    if st["auto"].get("chat_id") is None:
        st["auto"]["chat_id"] = chat_id
        save_state(st)
    args = list(context.args or [])
    if args and args[0].lower() in ("sua", "sửa"):
        await _tg(update.message.reply_text, "🖼 Đang lấy bài để vẽ lại ảnh...")
        _spawn(context, _fix_and_send(context.bot, chat_id, args[1] if len(args) > 1 else None))
        return
    try:
        await _tg(update.message.reply_text,
                  f"🧠 Đang viết bài (1-2 phút), xong em gửi bài rồi vẽ {FIRST_BATCH} ảnh cho anh chọn.")
    except Exception:
        pass
    _spawn(context, _make_and_send(context.bot, chat_id, args))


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
        text = ("⏰ Lịch blog: thứ 2 và thứ 5 lúc 9h, bot tự viết 1 bài + vẽ ảnh rồi gửi anh chọn ảnh và duyệt.\n"
                "Tắt: /blogtudong tat")
    else:
        text = "⏸ Lịch blog đang TẮT. Bật: /blogtudong bat. Viết ngay: /blog"
    await _tg(update.message.reply_text, text)


async def on_button(update, context):
    from telegram.ext import ApplicationHandlerStop
    q = update.callback_query
    chat_id = update.effective_chat.id
    toast, answered = None, False
    try:
        parts = q.data.split(":")
        action, draft_id = parts[0], parts[1]
        d = get_draft(draft_id)
        if not _allowed(chat_id):
            toast = "Không có quyền"
        elif not d:
            toast = "Bản nháp này không còn, gõ /blog để viết bài mới"
        elif d.get("closed") and not (action == "bl_now" and d.get("queued")):
            toast = "Bài này đã xong rồi"
        elif action in ("bl_h", "bl_m") and (_cand(d, int(parts[2])) or {}).get("bad"):
            toast = f"Ảnh {parts[2]} đã bỏ (👎). Bấm ↩️ Lấy lại dưới ảnh đó trước"
        elif action in ("bl_h", "bl_m"):
            n = int(parts[2])
            note = ""
            if action == "bl_h":
                d["hero"] = n
                picks = _inside_picks(d)
                if picks is not None and n in picks:
                    d["inside"], d["inside_set"], d["mid"] = [x for x in picks if x != n], True, None
            else:
                note = toggle_inside(d, n)
            save_draft(d)
            toast = picks_text(d) + note
            await _refresh_summary(context.bot, chat_id, d)
        elif action in ("bl_x", "bl_xc"):  # 👎: hỏi lý do trước / Thôi: trả lại nút cũ
            n = int(parts[2])
            if (_cand(d, n) or {}).get("bad"):
                toast = f"Ảnh {n} đã bỏ rồi"
            else:
                kb = _reason_keyboard(d["id"], n) if action == "bl_x" else _pick_keyboard(d["id"], n)
                await _tg(q.edit_message_reply_markup, reply_markup=kb)
                toast = "Ảnh này ảo vì sao anh?" if action == "bl_x" else None
        elif action in ("bl_xr", "bl_u"):
            n = int(parts[2])
            caption = (getattr(q.message, "caption", None) or "").split(REJECT_MARK)[0]
            if action == "bl_xr":
                reason = parts[3] if len(parts) > 3 else "o"
                if not reject(d, n, reason):
                    toast = f"Ảnh {n} đã bỏ rồi"
                else:
                    save_draft(d)
                    await _tg(q.edit_message_caption, caption=(caption + reject_note(reason))[:1000],
                              reply_markup=_undo_keyboard(d["id"], n))
                    if d.get("drawing"):
                        toast = f"Đã bỏ ảnh {n}. Vẽ xong mấy ảnh đang dở em vẽ ảnh thay"
                    else:
                        d["drawing"] = True  # chặn bấm 2 lần
                        _spawn(context, _draw(context.bot, chat_id, d, 0))
                        toast = f"Đã bỏ ảnh {n}, đang vẽ ảnh khác thay (khoảng 2 phút)"
            else:
                if not unreject(d, n):
                    toast = f"Ảnh {n} đang dùng được rồi"
                else:
                    save_draft(d)
                    await _tg(q.edit_message_caption, caption=caption[:1000], reply_markup=_pick_keyboard(d["id"], n))
                    toast = f"Đã lấy lại ảnh {n}"
            await _refresh_summary(context.bot, chat_id, d)
        elif action == "bl_cancel":
            d["closed"] = True
            save_draft(d)
            await _tg(q.edit_message_text, "❌ Đã bỏ bài nháp." + (" Đang dừng vẽ." if d.get("drawing") else ""))
        elif action in ("bl_post", "bl_now"):
            now = action == "bl_now"
            if chosen(d)[0] is None:
                toast = "Chưa có ảnh nào dùng được, đợi vẽ xong hoặc bấm Vẽ thêm"
            else:
                answered = True
                try:
                    await _tg(q.answer, "Đang đăng...")
                except Exception:
                    pass
                await _tg(q.edit_message_text, _summary(d) + "\n\n⏳ Đang đưa bài lên GitHub...")
                try:
                    url = await asyncio.to_thread(publish_draft, d, now)
                    d["closed"] = d["queued"] = True
                    save_draft(d)
                    if now:
                        text = (f"⚡ ĐÃ ĐƯA LÊN WEB: {d['article']['title']}\nWeb đang chạy lại, khoảng 5 phút nữa "
                                f"mở được: {url}")
                        await _tg(q.edit_message_text, text, disable_web_page_preview=True)
                    else:
                        await _tg(q.edit_message_text, _summary(d), reply_markup=_keyboard(d),
                                  disable_web_page_preview=True)
                except (Exception, SystemExit) as e:
                    logger.error("Đăng blog lỗi", exc_info=True)
                    await _tg(q.edit_message_text, _summary(d) + f"\n\n❌ Chưa đăng được: {e}",
                              reply_markup=_keyboard(d))
        elif action in ("bl_more", "bl_img"):
            if d.get("drawing"):
                toast = "Đang vẽ dở, đợi xong rồi bấm Vẽ thêm"
            else:
                d["drawing"] = True  # chặn bấm 2 lần
                _spawn(context, _draw(context.bot, chat_id, d, MORE_BATCH))
                toast = f"Đang vẽ thêm {MORE_BATCH} ảnh"
        elif action == "bl_text":
            if d.get("fixing"):
                toast = "Bài này đang vẽ lại ảnh, giữ chữ cũ. Muốn bài mới thì gõ /blog"
            else:
                await _tg(q.edit_message_text, "✍️ Đang viết lại bài (giữ các ảnh đã vẽ)...")

                async def redo():
                    try:
                        imgs = d["article"]["images"]
                        d["article"] = await asyncio.to_thread(write_article, d["topic"], d["article"])
                        d["article"]["images"] = d["article"]["images"] or imgs
                        save_draft(d)
                        await _send_article(context.bot, chat_id, d)
                        await _send_summary(context.bot, chat_id, d)
                    except (Exception, SystemExit) as e:
                        logger.error("Viết lại blog lỗi", exc_info=True)
                        await _tg(context.bot.send_message, chat_id=chat_id, text=f"❌ Viết lại lỗi: {e}",
                                  reply_markup=_keyboard(d))
                _spawn(context, redo())
    except (Exception, SystemExit) as e:
        logger.error("Nút blog lỗi", exc_info=True)
        toast = f"Lỗi: {str(e)[:150]}"
    if not answered:
        try:
            await _tg(q.answer, toast) if toast else await _tg(q.answer)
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
                await _tg(bot.send_message, chat_id=st["auto"]["chat_id"],
                          text="⏰ Tới lịch viết bài blog, em đang viết bài rồi vẽ ảnh...")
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
    try:
        clean_old_drafts()
    except Exception:
        pass

    previous = app.post_init

    async def _post_init(application):
        if previous:
            await previous(application)
        application.create_task(scheduler_loop(application.bot))

    app.post_init = _post_init
    # Hành trình khách trên web (/web, kéo số liệu 15 phút): bật cùng bot blog
    try:
        import web_journey
        web_journey.register(app)
    except Exception:
        logger.warning("Không bật được web_journey", exc_info=True)


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Chạy tay agent blog, gửi vào Telegram chủ shop")
    ap.add_argument("--sua", nargs="?", const="", help="vẽ lại ảnh cho bài (không ghi slug = bài đăng gần nhất)")
    ap.add_argument("--chat", type=int, help="chat_id Telegram (mặc định chat đã dùng /blog)")
    opts = ap.parse_args()
    logging.basicConfig(level=logging.INFO)

    async def _main():
        from telegram import Bot
        from config import TELEGRAM_BOT_TOKEN
        chat = opts.chat or load_state()["auto"].get("chat_id")
        if not chat:
            raise SystemExit("Chưa biết chat Telegram: thêm --chat <id> hoặc gõ /blog trong bot 1 lần")
        async with Bot(TELEGRAM_BOT_TOKEN) as bot:
            if opts.sua is not None:
                await _fix_and_send(bot, chat, opts.sua or None)
            else:
                await _make_and_send(bot, chat, [])

    asyncio.run(_main())
