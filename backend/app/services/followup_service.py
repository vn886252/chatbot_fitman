"""
Báo chủ shop qua Telegram khi khách đã chọn mẫu mà im lặng, chưa lên được đơn (thiếu SĐT / địa chỉ / size).

Chat thật 04/12: 3 khách gần mua (đã chọn áo đen, đã cho size) nhưng bot không chốt được, mấy tiếng sau
nhân viên mới vào hỏi địa chỉ thì khách đã nguội. Giờ khách im quá ABANDONED_CART_MINUTES phút (mặc định 10)
là chủ shop nhận tin để vào nhắn chốt ngay. Mỗi giỏ hàng chỉ báo 1 lần.
"""
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.config import settings

logger = logging.getLogger(__name__)

MAX_AGE_MINUTES = 24 * 60  # giỏ cũ hơn 1 ngày thì thôi, không báo nữa


def _parse_time(value: Any) -> Optional[datetime]:
    try:
        return datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _cart_items(profile: Dict[str, Any]) -> List[str]:
    gio = profile.get("gio_hang") or {}
    return [f"áo {c}" for c in gio.get("ao") or []] + [f"quần {c}" for c in gio.get("quan") or []]


def _signature(profile: Dict[str, Any]) -> str:
    gio = profile.get("gio_hang") or {}
    return "|".join([",".join(_cart_items(profile)), str(gio.get("sdt") or ""), str(gio.get("dia_chi") or ""),
                     str(profile.get("size_ao") or "")])


def find_stale_carts(customers: Dict[str, Dict[str, Any]], now: Optional[datetime] = None,
                     minutes: Optional[int] = None) -> List[Dict[str, Any]]:
    """Khách đã chọn mẫu, chưa lên đơn, im lặng >= `minutes` phút và chưa báo cho giỏ này."""
    now = now or datetime.now()
    minutes = int(minutes if minutes is not None else getattr(settings, "ABANDONED_CART_MINUTES", 10))
    out = []
    for sid, prof in (customers or {}).items():
        gio = prof.get("gio_hang") or {}
        items = _cart_items(prof)
        if not items or gio.get("da_len_don"):
            continue
        # Đủ SĐT + địa chỉ mà chưa lên đơn = đang kẹt (thường là chưa có size, vd khách nặng quá 105kg): vẫn báo
        last = _parse_time(prof.get("last_msg_at"))
        if not last:
            continue
        silent = (now - last).total_seconds() / 60.0
        if silent < minutes or silent > MAX_AGE_MINUTES:
            continue
        sig = _signature(prof)
        if prof.get("cart_alert_sig") == sig:
            continue
        from app.services.human_reply import addr_complete
        _dc = str(gio.get("dia_chi") or "")
        missing = [x for x, ok in (("size (cao nặng người mặc)", prof.get("size_ao")), ("SĐT", gio.get("sdt")),
                                   ("địa chỉ" if not _dc else "địa chỉ đầy đủ (phường, quận, tỉnh)",
                                    _dc and addr_complete(_dc))) if not ok]
        out.append({"sender_id": sid, "profile": prof, "items": items, "missing": missing,
                    "minutes": int(silent), "signature": sig})
    return out


async def check_stale_carts() -> int:
    """Gửi Telegram cho từng khách bỏ dở giỏ hàng. Trả về số tin đã báo."""
    from app.services.customer_service import _load_customers, save_customer_profile
    from app.services.handover_service import is_bot_paused
    from app.services.telegram_service import send_stale_cart_alert

    sent = 0
    for c in find_stale_carts(_load_customers()):
        sid = c["sender_id"]
        paused, _ = is_bot_paused(sid)
        if not paused:  # người thật đang chat với khách này thì không cần báo
            try:
                from app.services.facebook_service import get_customer_name
                name = await get_customer_name(sid)
            except Exception:
                name = ""
            try:
                if await send_stale_cart_alert(sid, name, c["profile"], c["items"], c["missing"], c["minutes"]):
                    sent += 1
            except Exception as e:
                logger.warning(f"[Giỏ bỏ dở] Không gửi được Telegram cho {sid}: {e}")
        save_customer_profile(sid, cart_alert_sig=c["signature"])
    return sent
