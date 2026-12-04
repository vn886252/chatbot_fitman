"""
Tự xử lý BÌNH LUẬN trên bài viết / quảng cáo của fanpage.

Facebook gửi bình luận mới qua webhook field "feed":
  entry.changes[].value = {item: "comment", verb: "add", comment_id, post_id, parent_id,
                           from: {id, name}, message, created_time}

Cách xử lý (do CODE quyết định, không dùng AI):
- Bình luận của chính trang, bình luận trả lời trong luồng, sửa/xoá      -> bỏ qua
- Chê / phàn nàn                                                        -> KHÔNG tự trả lời, báo Telegram
- Chỉ tag bạn bè (vd "Minh Tuấn")                                        -> bỏ qua
- Có số điện thoại   -> ẩn bình luận + nhắn riêng xác nhận + báo Telegram ngay (khách nóng)
- Còn lại (hỏi giá, size, "ib", còn hàng...) -> trả lời ngắn công khai + nhắn riêng báo giá, xin chiều cao cân nặng
Mỗi khách chỉ được trả lời công khai 1 lần / bài / 24h (tránh spam), nhắn riêng 1 lần / bình luận (luật Facebook).

Cần quyền token trang: pages_read_user_content, pages_manage_engagement, pages_messaging
và app phải đăng ký webhook field "feed".
"""
import asyncio
import html
import logging
import random
import re
import time
import unicodedata
from typing import Any, Dict, Optional

import httpx

from app.config import settings
from app.storage import data_file, read_json, write_json

logger = logging.getLogger(__name__)

STATE_FILE = "comments_handled.json"
PUBLIC_REPLIES = [
    "Shop inbox anh rồi nha 💬",
    "Dạ shop đã nhắn tin cho anh, anh check inbox giúp shop ạ 📩",
    "Shop gửi giá và tư vấn size qua tin nhắn rồi ạ, anh xem inbox nhé 👕",
    "Dạ anh check tin nhắn giúp shop nha, shop tư vấn kỹ trong đó ạ 🙌",
    "Inbox anh rồi ạ, anh xem tin nhắn chờ nếu chưa thấy nha 💪",
]
PHONE_PUBLIC_REPLIES = [
    "Shop nhận được thông tin rồi ạ, shop inbox anh xác nhận ngay nha 💬",
    "Dạ shop đã nhắn tin cho anh để chốt đơn ạ, anh check inbox giúp shop nha 📩",
]
PHONE_PRIVATE_REPLY = (
    "Dạ shop FITMAN đã nhận được số điện thoại anh để lại ạ 📞\n"
    "Anh muốn lấy mẫu nào, size gì, và cho shop xin địa chỉ nhận hàng để shop lên đơn nha?"
)

_NEGATIVE = (
    "lua dao", "lua dao", "scam", "deu", "lừa", "đểu", "hang do", "hàng dỏm", "hang dom", "kem chat luong",
    "kém chất lượng", "tệ quá", "chán quá", "không giống hình", "không như hình", "bom hàng", "phốt",
    "thất vọng", "đồ mã", "chưa nhận được hàng", "chưa giao", "giao chậm", "trả hàng", "hoàn tiền",
)
# Từ cho biết khách đang hỏi/mua (so trên chữ đã bỏ dấu). Không có tên người phổ biến (Trang, Minh...).
_INTENT_WORDS = {
    "gia", "bn", "ib", "inbox", "check", "size", "sz", "ship", "mua", "lay", "dat", "cod", "mau",
    "kg", "xin", "dc", "duoc", "nhieu", "chot", "shop", "sop", "ao", "quan", "con", "hang", "ok", "oke",
}
_INTENT_PHRASES = ("bao nhieu", "tu van", "?", "1m", "m6", "m7", "m8", "trắng", "đen", "ib ", " ib")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?84|0)(?:[\s.\-]?\d){8,10}(?!\d)")


def _strip(text: str) -> str:
    t = unicodedata.normalize("NFD", (text or "").lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return t.replace("đ", "d")


def has_phone(text: str) -> bool:
    return bool(_PHONE_RE.search(text or ""))


def classify(message: str) -> str:
    """phone | negative | tag | ask"""
    msg = (message or "").strip()
    if has_phone(msg):
        return "phone"
    low, plain = msg.lower(), _strip(msg)
    if any(k in low or _strip(k) in plain for k in _NEGATIVE):
        return "negative"
    words = re.findall(r"\w+", msg)
    plain_words = set(re.findall(r"\w+", plain))
    if not msg:
        return "ask"  # chỉ có ảnh / sticker: vẫn coi là quan tâm
    looks_like_names = 1 <= len(words) <= 6 and all(w[:1].isupper() for w in words if w[:1].isalpha())
    has_intent = bool(plain_words & _INTENT_WORDS) or any(p in low or p in plain for p in _INTENT_PHRASES) \
        or bool(re.search(r"\d", msg))
    if looks_like_names and not has_intent:
        return "tag"
    # "Hùng ơi xem nè", "@Tuấn vào xem" : gọi bạn bè vào xem, không hỏi shop
    if not has_intent and words and words[0][:1].isupper() and re.search(r"\b(oi|xem|vao|nay|ne)\b", plain):
        return "tag"
    return "ask"


# ------------------------------------------------------------------
# Trạng thái chống trả lời trùng
# ------------------------------------------------------------------
def _load() -> Dict[str, Any]:
    st = read_json(data_file(STATE_FILE), {})
    st.setdefault("comments", {})
    st.setdefault("public", {})
    return st


def _save(st: Dict[str, Any]) -> None:
    cutoff = time.time() - 7 * 86400
    st["comments"] = {k: v for k, v in st["comments"].items() if v.get("t", 0) > cutoff}
    st["public"] = {k: v for k, v in st["public"].items() if v > cutoff}
    write_json(data_file(STATE_FILE), st)


# ------------------------------------------------------------------
# Gọi Facebook
# ------------------------------------------------------------------
def _url(path: str) -> str:
    return f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/{path}"


async def _post(path: str, *, json: Optional[dict] = None, data: Optional[dict] = None) -> Dict[str, Any]:
    params = {"access_token": settings.FB_PAGE_ACCESS_TOKEN}
    async with httpx.AsyncClient(timeout=30.0) as client:
        r = await client.post(_url(path), params=params, json=json, data=data)
    try:
        body = r.json()
    except Exception:
        body = {}
    if r.status_code != 200 or "error" in body:
        err = (body.get("error") or {}).get("message") or r.text[:200]
        raise RuntimeError(err)
    return body


async def reply_public(comment_id: str, text: str) -> bool:
    try:
        await _post(f"{comment_id}/comments", data={"message": text})
        return True
    except Exception as e:
        logger.warning(f"[Comment] public reply failed {comment_id}: {e}")
        return False


async def reply_private(page_id: str, comment_id: str, text: str) -> Optional[str]:
    """Nhắn riêng vào Messenger người bình luận. Trả về PSID khách (để chatbot nối tiếp) hoặc None."""
    from app.services.handover_service import record_bot_sent, record_bot_outgoing
    try:
        body = await _post(f"{page_id or 'me'}/messages",
                           json={"recipient": {"comment_id": comment_id}, "message": {"text": text}})
    except Exception as e:
        logger.warning(f"[Comment] private reply failed {comment_id}: {e}")
        return None
    psid = body.get("recipient_id")
    if body.get("message_id"):
        record_bot_sent(body["message_id"])  # tin echo quay về không bị coi là admin nhắn (không dừng bot)
    if psid:
        record_bot_outgoing(psid, text)
    return psid


async def hide_comment(comment_id: str) -> bool:
    try:
        await _post(comment_id, data={"is_hidden": "true"})
        return True
    except Exception as e:
        logger.warning(f"[Comment] hide failed {comment_id}: {e}")
        return False


async def _notify(text: str) -> None:
    try:
        from app.services.telegram_service import send_telegram_message
        await send_telegram_message(text)
    except Exception as e:
        logger.warning(f"[Comment] telegram failed: {e}")


def _post_link(post_id: str, comment_id: str) -> str:
    if post_id and "_" in post_id:
        page, post = post_id.split("_", 1)
        return f"https://www.facebook.com/{page}/posts/{post}?comment_id={comment_id.split('_')[-1]}"
    return f"https://www.facebook.com/{comment_id}"


# ------------------------------------------------------------------
# Xử lý 1 bình luận
# ------------------------------------------------------------------
async def handle_feed_change(page_id: str, value: Dict[str, Any], *, sleep=asyncio.sleep) -> str:
    """Trả về hành động đã làm (để log/test): skip:* | negative | tag | phone | ask"""
    if not settings.COMMENT_AUTO_REPLY:
        return "skip:off"
    if value.get("item") != "comment" or value.get("verb") != "add":
        return "skip:not_new_comment"
    comment_id = str(value.get("comment_id") or "")
    post_id = str(value.get("post_id") or "")
    parent_id = str(value.get("parent_id") or "")
    sender = value.get("from") or {}
    sender_id = str(sender.get("id") or "")
    message = value.get("message") or ""
    if not comment_id or not sender_id:
        return "skip:missing"
    if page_id and sender_id == str(page_id):
        return "skip:page_itself"
    if parent_id and parent_id != post_id:
        return "skip:thread_reply"  # trả lời trong luồng (vd khách đáp lại shop): để chatbot inbox lo

    st = _load()
    if comment_id in st["comments"]:
        return "skip:duplicate"
    kind = classify(message)
    st["comments"][comment_id] = {"t": time.time(), "kind": kind}
    _save(st)

    name = html.escape(str(sender.get("name") or "Khách"))
    quote = html.escape(message[:300]) or "(ảnh/sticker)"
    link = _post_link(post_id, comment_id)

    if kind == "negative":
        await _notify(f"⚠️ <b>Bình luận cần anh xử lý</b> (bot không tự trả lời)\n👤 {name}: “{quote}”\n🔗 {link}")
        return "negative"
    if kind == "tag":
        return "tag"

    lo, hi = settings.COMMENT_REPLY_DELAY_MIN, settings.COMMENT_REPLY_DELAY_MAX
    if hi > 0:
        await sleep(random.uniform(max(lo, 0), max(hi, lo)))

    hidden = False
    if kind == "phone" and settings.COMMENT_HIDE_PHONE:
        hidden = await hide_comment(comment_id)

    public_key = f"{sender_id}:{post_id}"
    did_public = False
    if settings.COMMENT_PUBLIC_REPLY and time.time() - st["public"].get(public_key, 0) > 86400:
        pool = PHONE_PUBLIC_REPLIES if kind == "phone" else PUBLIC_REPLIES
        did_public = await reply_public(comment_id, random.choice(pool))
        if did_public:
            st = _load()
            st["public"][public_key] = time.time()
            _save(st)

    private_text = PHONE_PRIVATE_REPLY if kind == "phone" else settings.COMMENT_PRIVATE_REPLY
    psid = await reply_private(page_id, comment_id, private_text)

    if psid:
        try:
            from app.services.customer_service import save_customer_profile
            save_customer_profile(psid, source="binh_luan", post_id=post_id,
                                  ten_khach_hang=sender.get("name") or None)
        except Exception as e:
            logger.warning(f"[Comment] save profile failed: {e}")
        try:
            from app.routers.webhook import _conversation_history
            _conversation_history[psid].append({"role": "assistant", "content": private_text})
        except Exception:
            pass

    status = []
    status.append("đã trả lời dưới bình luận" if did_public else "chưa trả lời công khai")
    status.append("đã nhắn riêng" if psid else "nhắn riêng KHÔNG được (đã nhắn trước đó hoặc thiếu quyền)")
    if kind == "phone":
        status.append("đã ẩn bình luận" if hidden else "chưa ẩn được bình luận")
        await _notify(f"🔥 <b>Khách để lại SĐT dưới bình luận</b>\n👤 {name}: “{quote}”\n"
                      f"✅ {', '.join(status)}\n🔗 {link}")
    else:
        await _notify(f"💬 <b>Bình luận mới</b>\n👤 {name}: “{quote}”\n✅ {', '.join(status)}\n🔗 {link}")
    return kind
