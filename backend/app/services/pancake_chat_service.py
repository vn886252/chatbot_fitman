"""
Chat SHOPEE qua hộp thư Pancake (pages.fm). Pancake không có webhook công khai nên bot hỏi Pancake mỗi PANCAKE_POLL_SECONDS:
1. Lấy các cuộc chat mới cập nhật của trang Shopee.
2. Cuộc nào tin cuối là của khách (chưa trả lời) -> lấy tin, trả lời bằng shopee_reply, gửi qua Pancake.
3. Tin cuối là của shop mà không phải bot gửi -> nhân viên đang chat: bot im SHOPEE_HUMAN_PAUSE_HOURS.

API theo docs.pancake.vn/vi/developers/api-reference (2 bản VI/EN ghi khác nhau, nên thử cả 2):
- GET  /v1/pages?access_token=                                   (trang của tài khoản)
- POST /v1/pages/{page_id}/generate_page_access_token?access_token=
- GET  /public_api/v2/pages/{page_id}/conversations?page_access_token=   (VI)  | /public_api/v1/...&page_number&since&until (EN)
- GET  /public_api/v1/pages/{page_id}/conversations/{conv_id}/messages?page_access_token=&customer_id=
- POST /v1/pages/{page_id}/conversations/{conv_id}/messages?access_token=  body action=reply_inbox, message
Chưa thử trên Pancake thật: chạy scripts/pancake_check.py trên máy kyle trước khi bật.
"""
import asyncio
import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

_page_tokens: Dict[str, str] = {}
_state: Dict[str, Any] = {"convs": {}, "sent_ids": [], "started_at": None}
_STATE_FILE = "shopee_chat_state.json"


# ---------------------------------------------------------------- trạng thái (tin đã trả lời, chat nhân viên đang giữ)
def _state_path():
    from app.storage import data_file
    return data_file(_STATE_FILE)


def load_state() -> None:
    try:
        with open(_state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            _state.update(data)
    except Exception:
        pass


def save_state() -> None:
    try:
        _state["sent_ids"] = list(_state.get("sent_ids", []))[-500:]
        with open(_state_path(), "w", encoding="utf-8") as f:
            json.dump(_state, f, ensure_ascii=False)
    except Exception as e:
        logger.warning(f"[Shopee] Không lưu được trạng thái: {e}")


def _conv_state(conv_id: str) -> Dict[str, Any]:
    return _state["convs"].setdefault(str(conv_id), {"done_ids": [], "paused_until": 0})


# ---------------------------------------------------------------- Pancake API
def _base() -> str:
    return settings.PANCAKE_API_BASE.rstrip("/")


async def _get(client: httpx.AsyncClient, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
    r = await client.get(f"{_base()}{path}", params=params)
    r.raise_for_status()
    return r.json()


async def list_pages(client: httpx.AsyncClient) -> List[Dict[str, Any]]:
    data = await _get(client, "/v1/pages", {"access_token": settings.PANCAKE_CHAT_TOKEN})
    pages = data.get("pages") or data.get("categorized", {}).get("activated") or data.get("data") or []
    return [p for p in pages if isinstance(p, dict)]


def is_shopee_page(page: Dict[str, Any]) -> bool:
    pid = str(page.get("id") or "")
    plat = str(page.get("platform") or page.get("type") or "").lower()
    return pid.startswith("spo_") or "shopee" in plat


async def shopee_page_ids(client: httpx.AsyncClient) -> List[str]:
    if settings.PANCAKE_CHAT_PAGE_IDS.strip():
        return [p.strip() for p in settings.PANCAKE_CHAT_PAGE_IDS.split(",") if p.strip()]
    return [str(p["id"]) for p in await list_pages(client) if is_shopee_page(p)]


async def page_token(client: httpx.AsyncClient, page_id: str) -> str:
    if page_id in _page_tokens:
        return _page_tokens[page_id]
    r = await client.post(f"{_base()}/v1/pages/{page_id}/generate_page_access_token",
                          params={"page_id": page_id, "access_token": settings.PANCAKE_CHAT_TOKEN})
    r.raise_for_status()
    data = r.json()
    tok = data.get("page_access_token") or data.get("data", {}).get("page_access_token") or data.get("token") or ""
    if not tok:
        raise RuntimeError("Pancake không trả page_access_token")
    _page_tokens[page_id] = tok
    return tok


async def list_conversations(client: httpx.AsyncClient, page_id: str) -> List[Dict[str, Any]]:
    tok = await page_token(client, page_id)
    try:
        data = await _get(client, f"/public_api/v2/pages/{page_id}/conversations",
                          {"page_access_token": tok, "page_id": page_id})
    except httpx.HTTPStatusError:
        now = int(time.time())
        data = await _get(client, f"/public_api/v1/pages/{page_id}/conversations",
                          {"page_access_token": tok, "page_id": page_id, "page_number": 1,
                           "since": now - 3 * 86400, "until": now, "order_by": "updated_at"})
    return [c for c in (data.get("conversations") or []) if isinstance(c, dict)]


async def get_messages(client: httpx.AsyncClient, page_id: str, conv: Dict[str, Any]) -> List[Dict[str, Any]]:
    tok = await page_token(client, page_id)
    params = {"page_access_token": tok, "page_id": page_id, "conversation_id": conv["id"]}
    cid = customer_id(conv)
    if cid:
        params["customer_id"] = cid
    data = await _get(client, f"/public_api/v1/pages/{page_id}/conversations/{conv['id']}/messages", params)
    msgs = [m for m in (data.get("messages") or []) if isinstance(m, dict)]
    return sorted(msgs, key=lambda m: str(m.get("inserted_at") or ""))


async def send_text(client: httpx.AsyncClient, page_id: str, conv: Dict[str, Any], text: str) -> Optional[str]:
    body = {"action": "reply_inbox", "message": text}
    if conv.get("thread_key"):
        body["thread_key"] = conv["thread_key"]
    r = await client.post(f"{_base()}/v1/pages/{page_id}/conversations/{conv['id']}/messages",
                          params={"access_token": settings.PANCAKE_CHAT_TOKEN}, json=body)
    r.raise_for_status()
    data = r.json()
    if data.get("success") is False:
        raise RuntimeError(f"Pancake không gửi được: {str(data)[:200]}")
    mid = str(data.get("id") or data.get("message_id") or "")
    if mid:
        _state["sent_ids"].append(mid)
    return mid


# ---------------------------------------------------------------- đọc tin
def customer_id(conv: Dict[str, Any]) -> str:
    if conv.get("customer_id"):
        return str(conv["customer_id"])
    for c in conv.get("customers") or []:
        if isinstance(c, dict) and (c.get("id") or c.get("fb_id")):
            return str(c.get("id") or c.get("fb_id"))
    return ""


def customer_name(conv: Dict[str, Any]) -> str:
    for c in conv.get("customers") or []:
        if isinstance(c, dict) and c.get("name"):
            return str(c["name"])
    f = conv.get("from")
    return str(f.get("name")) if isinstance(f, dict) and f.get("name") else "Khách Shopee"


def from_customer(msg: Dict[str, Any], page_id: str, conv: Dict[str, Any]) -> bool:
    """Tin của khách hay của shop. Tin shop có from.id = page_id (hoặc cờ from_page / is_page)."""
    if msg.get("from_page") is True or msg.get("is_page") is True:
        return False
    f = msg.get("from") or {}
    fid = str(f.get("id") or f.get("fb_id") or "") if isinstance(f, dict) else ""
    if fid and fid == str(page_id):
        return False
    return bool(fid) and fid != str(page_id)


def msg_text(msg: Dict[str, Any]) -> str:
    t = msg.get("original_message") or msg.get("message") or ""
    return str(t).strip()


def msg_time(msg: Dict[str, Any]) -> float:
    v = msg.get("inserted_at") or msg.get("created_time") or ""
    try:
        if isinstance(v, (int, float)):
            return float(v) / (1000 if v > 1e12 else 1)
        s = str(v).replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)  # Pancake trả giờ UTC không ghi múi
        return dt.timestamp()
    except Exception:
        return 0.0


# ---------------------------------------------------------------- xử lý 1 cuộc chat
async def handle_conversation(client: httpx.AsyncClient, page_id: str, conv: Dict[str, Any]) -> Optional[str]:
    """Trả câu bot đã gửi (hoặc None)."""
    from app.services.shopee_reply import shopee_reply
    if str(conv.get("type") or "INBOX").upper() != "INBOX":
        return None
    st = _conv_state(conv["id"])
    now = time.time()
    if st.get("paused_until", 0) > now:
        return None
    msgs = await get_messages(client, page_id, conv)
    if not msgs:
        return None
    done = set(st.get("done_ids", []))
    sent = set(_state.get("sent_ids", []))
    last = msgs[-1]
    if not from_customer(last, page_id, conv):
        if str(last.get("id")) not in sent and str(last.get("id")) not in done:
            # Shop nhắn mà không phải bot: nhân viên đang chat với khách -> bot im
            st["paused_until"] = now + settings.SHOPEE_HUMAN_PAUSE_HOURS * 3600
            st["done_ids"] = (st.get("done_ids", []) + [str(m.get("id")) for m in msgs])[-200:]
            logger.info(f"[Shopee] Nhân viên đang chat {conv['id']}, bot im {settings.SHOPEE_HUMAN_PAUSE_HOURS}h")
        return None
    # Các tin khách chưa trả lời (sau tin cuối của shop)
    new: List[Dict[str, Any]] = []
    for m in reversed(msgs):
        if not from_customer(m, page_id, conv) or str(m.get("id")) in done:
            break
        new.insert(0, m)
    if not new:
        return None
    max_age = settings.SHOPEE_REPLY_MAX_AGE_MINUTES * 60
    if max_age and now - msg_time(new[-1]) > max_age:
        st["done_ids"] = (st.get("done_ids", []) + [str(m.get("id")) for m in new])[-200:]
        return None  # tin cũ (lúc mới bật bot): không trả lời muộn
    if settings.MESSAGE_GATHER_SECONDS and now - msg_time(new[-1]) < settings.MESSAGE_GATHER_SECONDS:
        return None  # khách còn đang gõ: lượt sau trả lời 1 lần cho cả cụm
    text = "\n".join(t for t in (msg_text(m) for m in new) if t)
    for m in new:
        st["done_ids"] = (st.get("done_ids", []) + [str(m.get("id"))])[-200:]
    if not text:
        return None  # chỉ gửi ảnh / sticker: để nhân viên xem
    history = []
    for m in msgs[:len(msgs) - len(new)][-10:]:
        t = msg_text(m)
        if t:
            history.append({"role": "user" if from_customer(m, page_id, conv) else "assistant", "content": t})
    res = await shopee_reply(text, history)
    reply = str(res["reply"])
    await send_text(client, page_id, conv, reply)
    logger.info(f"[Shopee] Trả lời {conv['id']} ({res['by']}): {reply[:80]}")
    if res.get("need_owner"):
        try:
            from app.services.telegram_service import send_telegram_message
            await send_telegram_message(
                f"🛒 <b>Khách SHOPEE cần anh trả lời</b>\nKhách: {customer_name(conv)}\nKhách hỏi: {text[:300]}\n"
                f"Bot đã nói: {reply}\n(Mở hộp thư Pancake / Shopee để trả lời)")
        except Exception as e:
            logger.warning(f"[Shopee] Không báo Telegram được: {e}")
    return reply


async def poll_once(client: Optional[httpx.AsyncClient] = None) -> int:
    """1 vòng hỏi Pancake. Trả số câu bot đã gửi."""
    if client is None:
        async with httpx.AsyncClient(timeout=20.0) as c:
            return await poll_once(c)
    n = 0
    if True:
        for page_id in await shopee_page_ids(client):
            try:
                convs = await list_conversations(client, page_id)
            except Exception as e:
                logger.warning(f"[Shopee] Không đọc được chat trang {page_id}: {e}")
                _page_tokens.pop(page_id, None)
                continue
            for conv in convs[:30]:
                if not conv.get("id"):
                    continue
                try:
                    if await handle_conversation(client, page_id, conv):
                        n += 1
                except Exception as e:
                    logger.warning(f"[Shopee] Lỗi chat {conv.get('id')}: {e}")
    save_state()
    return n


async def poll_loop() -> None:
    if not (settings.SHOPEE_CHAT_ENABLED and settings.PANCAKE_CHAT_TOKEN):
        logger.info("[Shopee] Chat Shopee qua Pancake đang tắt.")
        return
    load_state()
    logger.info("[Shopee] Bắt đầu trả lời chat Shopee qua Pancake.")
    while True:
        try:
            await poll_once()
        except Exception as e:
            logger.error(f"[Shopee] Vòng hỏi Pancake lỗi: {e}")
        await asyncio.sleep(max(5.0, float(settings.PANCAKE_POLL_SECONDS)))
