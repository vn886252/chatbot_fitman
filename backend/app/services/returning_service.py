"""
Khách cũ nhắn lại (kyle 10/12: khách Phú Gym mua 4 lần, bot chào như khách lạ, hỏi lại cao nặng, cãi size).

Khách cũ = trong đoạn chat Facebook / Instagram với Trang có tin nhắn cũ hơn RETURNING_MIN_DAYS ngày.
Tra 1 lần cho mỗi khách, lúc khách nhắn mà bot chưa có lịch sử chat với khách (khách mới, hoặc máy chủ vừa khởi động lại).

RETURNING_CUSTOMER_MODE (kyle 10/12 chọn "Bot trả lời ngay, báo anh" = notify):
- notify (mặc định): bot trả lời ngay như thường, Telegram báo "KHÁCH CŨ NHẮN LẠI" để chủ shop vào khi cần.
- wait: bot chưa trả lời, báo Telegram cho chủ shop kèm nút mở chat / "để bot trả lời luôn".
  Chủ shop nhắn khách trong RETURNING_WAIT_MINUTES phút thì bot im như mọi khi có người thật chat.
  Hết giờ mà chưa ai nhắn thì bot trả lời tất cả tin khách đã gửi trong lúc chờ.
- silent: bot không trả lời khách cũ, chỉ báo Telegram.
- off: không tra.
Tra không được (token không đủ quyền, mạng lỗi) thì coi như khách thường, bot trả lời như cũ.
"""
from __future__ import annotations

import html
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)
_transport: Optional[httpx.AsyncBaseTransport] = None  # test gắn MockTransport

# psid -> {"status": "no" | "waiting" | "released" | "silent", "since": ts, "texts": [...], "images": [...],
#          "count": số tin, "last_old": "dd/mm/yy"}
_state: Dict[str, Dict[str, Any]] = {}
_warned_token = False


def mode() -> str:
    m = str(getattr(settings, "RETURNING_CUSTOMER_MODE", "notify") or "notify").strip().lower()
    return m if m in ("wait", "notify", "silent", "off") else "notify"


def _token() -> str:
    return str(getattr(settings, "FB_CONVERSATIONS_TOKEN", "") or getattr(settings, "FB_PAGE_ACCESS_TOKEN", "") or "")


def _parse(ts: str) -> Optional[datetime]:
    try:
        return datetime.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except Exception:
        return None


async def lookup(psid: str, instagram: bool = False) -> Optional[Dict[str, Any]]:
    """Tin nhắn cũ của khách với Trang. None = không tra được."""
    global _warned_token
    token = _token()
    if not token or not psid:
        return None
    params = {"user_id": psid, "fields": "message_count,messages.limit(50){created_time}",
              "access_token": token}
    if instagram:
        params["platform"] = "instagram"
    url = f"https://graph.facebook.com/{getattr(settings, 'FB_GRAPH_VERSION', 'v26.0')}/me/conversations"
    try:
        async with httpx.AsyncClient(timeout=6.0, transport=_transport) as c:
            r = await c.get(url, params=params)
        data = r.json()
    except Exception as e:
        logger.warning(f"[Khách cũ] Không tra được {psid}: {type(e).__name__}")
        return None
    if r.status_code != 200 or "error" in data:
        if not _warned_token:
            err = (data.get("error") or {}) if isinstance(data, dict) else {}
            logger.warning(f"[Khách cũ] Facebook từ chối tra chat cũ (HTTP {r.status_code}, code {err.get('code')}). "
                           f"Cần token Trang có quyền đọc tin nhắn (FB_CONVERSATIONS_TOKEN).")
            _warned_token = True
        return None
    convs = data.get("data") or []
    if not convs:
        return {"count": 0, "oldest": None}
    conv = convs[0]
    times = [t for t in (_parse(m.get("created_time")) for m in ((conv.get("messages") or {}).get("data") or [])) if t]
    return {"count": int(conv.get("message_count") or len(times)), "oldest": min(times) if times else None}


def is_old(info: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> bool:
    if not info or not info.get("oldest"):
        return False
    now = now or datetime.now(timezone.utc)
    days = float(getattr(settings, "RETURNING_MIN_DAYS", 7))
    return info["oldest"] < now - timedelta(days=days)


async def check(psid: str, has_history: bool) -> tuple:
    """Gọi khi khách nhắn. Trả về (việc, mới_phát_hiện): việc "normal" = bot trả lời như thường,
    "hold" = giữ tin chờ chủ shop; mới_phát_hiện = True ở tin đầu tiên của khách cũ (để báo Telegram 1 lần)."""
    if mode() == "off" or not psid:
        return "normal", False
    st = _state.get(psid)
    if st:
        return ("hold" if st["status"] in ("waiting", "silent") else "normal"), False
    if has_history:
        _state[psid] = {"status": "no"}
        return "normal", False
    try:
        from app.services.facebook_service import is_instagram
        ig = is_instagram(psid)
    except Exception:
        ig = False
    info = await lookup(psid, ig)
    if not is_old(info):
        _state[psid] = {"status": "no"}
        return "normal", False
    oldest = info["oldest"].astimezone(timezone(timedelta(hours=7))).strftime("%d/%m/%y")
    m = mode()
    status = {"wait": "waiting", "silent": "silent"}.get(m, "released")
    _state[psid] = {"status": status, "since": time.time(), "texts": [], "images": [],
                    "count": info.get("count", 0), "oldest": oldest}
    try:
        from app.services.customer_service import save_customer_profile
        save_customer_profile(psid, khach_cu=f"{info.get('count', 0)} tin, từ {oldest}")
    except Exception:
        pass
    return ("hold" if status in ("waiting", "silent") else "normal"), True


def add_pending(psid: str, text: Optional[str], images: Optional[List[str]] = None) -> int:
    st = _state.get(psid)
    if not st:
        return 0
    if text:
        st["texts"].append(text)
    st["images"].extend(images or [])
    return len(st["texts"]) + len(st["images"])


def info_line(psid: str) -> str:
    st = _state.get(psid) or {}
    return f"{st.get('count', 0)} tin nhắn, từ {st.get('oldest', '?')}" if st.get("oldest") else ""


async def alert(psid: str, name: str, text: str, image_url: Optional[str] = None) -> None:
    """Báo Telegram 1 lần cho mỗi lần khách cũ quay lại."""
    from app.services.telegram_service import send_telegram_message, _chat_button
    st = _state.get(psid) or {}
    m = mode()
    wait = int(float(getattr(settings, "RETURNING_WAIT_MINUTES", 15)))
    tail = {"waiting": f"Em chờ anh {wait} phút, anh chưa nhắn khách thì em trả lời.",
            "silent": "Em không trả lời khách cũ, anh vào nhắn giúp em nha."}.get(st.get("status"), "Em đang trả lời khách.")
    msg = (f"👤 <b>KHÁCH CŨ NHẮN LẠI</b>: {html.escape(name or 'Khách')}\n"
           f"📜 Chat với shop {html.escape(info_line(psid))}\n"
           f"💬 \"{html.escape((text or '[ảnh]')[:300])}\"\n\n{tail}")
    rows = [[_chat_button(psid)]]
    if st.get("status") in ("waiting", "silent"):
        rows.append([{"text": "🤖 Để bot trả lời luôn", "callback_data": f"kc_bot_{psid}"}])
    if m != "off":
        rows.append([{"text": "⏸️ Tắt bot khách này", "callback_data": f"pause_user_{psid}"}])
    try:
        await send_telegram_message(msg, reply_markup={"inline_keyboard": rows})
    except Exception as e:
        logger.warning(f"[Khách cũ] Không báo được Telegram: {type(e).__name__}")


async def release(psid: str, force: bool = False) -> bool:
    """Hết giờ chờ (hoặc chủ shop bấm "để bot trả lời"): bot trả lời các tin khách gửi lúc chờ.
    Chủ shop đã nhắn khách / tắt bot thì bỏ, không trả lời thay."""
    st = _state.get(psid)
    if not st or st["status"] not in ("waiting", "silent"):
        return False
    if st["status"] == "silent" and not force:
        return False
    from app.services.handover_service import is_bot_paused
    texts, images = list(st.get("texts") or []), list(st.get("images") or [])
    st.update(status="released", texts=[], images=[])
    if is_bot_paused(psid)[0]:
        logger.info(f"[Khách cũ] {psid}: chủ shop đã vào chat, bot không trả lời thay.")
        return False
    if not texts and not images:
        return False
    from app.routers import webhook as wh
    msg: Dict[str, Any] = {"mid": f"kc_{psid}_{int(time.time())}"}
    if texts:
        msg["text"] = wh.merge_gathered(texts)
    if images:
        msg["attachments"] = [{"type": "image", "payload": {"url": u}} for u in images]
    try:
        from app.services.facebook_service import is_instagram
        obj = "instagram" if is_instagram(psid) else "page"
    except Exception:
        obj = "page"
    event = {"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": int(time.time() * 1000), "message": msg}
    logger.info(f"[Khách cũ] {psid}: hết giờ chờ, bot trả lời {len(texts)} tin.")
    await wh.process_webhook_data({"object": obj, "entry": [{"id": "page", "messaging": [event]}]})
    return True


async def release_due() -> int:
    """Gọi mỗi phút: khách cũ chờ quá RETURNING_WAIT_MINUTES phút thì bot trả lời."""
    wait_s = float(getattr(settings, "RETURNING_WAIT_MINUTES", 15)) * 60
    n = 0
    for psid, st in list(_state.items()):
        if st.get("status") == "waiting" and time.time() - st.get("since", 0) >= wait_s:
            if await release(psid):
                n += 1
    return n
