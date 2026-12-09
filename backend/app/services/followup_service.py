"""
Báo chủ shop qua Telegram khi khách đã chọn mẫu mà im lặng, chưa lên được đơn (thiếu SĐT / địa chỉ / size).

Chat thật 04/12: 3 khách gần mua (đã chọn áo đen, đã cho size) nhưng bot không chốt được, mấy tiếng sau
nhân viên mới vào hỏi địa chỉ thì khách đã nguội. Giờ khách im quá ABANDONED_CART_MINUTES phút (mặc định 10)
là chủ shop nhận tin để vào nhắn chốt ngay. Mỗi giỏ hàng chỉ báo 1 lần.
"""
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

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


# ---------------------------------------------------------------------------
# Nhắc khách 1 lần khi khách im (kyle 09/12 chọn "Sửa bot rồi bật lại QC": "nhắc khách 1 lần sau 1-2 tiếng nếu im").
# Phòng Marketing đọc 10 chat QC 06-07/12: khách bấm nút, nhận bảng giá + ảnh + câu hỏi cao nặng rồi im, bot không
# nhắc lần nào. Giờ: khách im NUDGE_AFTER_MINUTES phút (mặc định 90) sau câu hỏi của bot thì nhắc ĐÚNG 1 lần, trong
# 24 giờ Meta cho phép nhắn (chỉ tới 23 giờ cho chắc), 8h-21h giờ VN. Không nhắc khi: đã lên đơn, người thật đã vào
# chat (hoặc khách xin gặp người), khách nói không / để suy nghĩ / chê mời mua thêm, bot đang chờ chủ shop trả lời.
# ---------------------------------------------------------------------------
NUDGE_MAX_MINUTES = 23 * 60
_VN = timezone(timedelta(hours=7))


def _goi(profile: Dict[str, Any]) -> str:
    return "chị" if profile.get("xung_ho") == "chị" else "anh"


def nudge_message(profile: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Câu nhắc theo chỗ khách đang dừng. buttons=True: kèm nút chọn cân nặng."""
    from app.services.human_reply import addr_complete
    goi = _goi(profile)
    gio = profile.get("gio_hang") or {}
    items = _cart_items(profile)
    size = profile.get("size_ao")
    if items:
        mo_ta = ", ".join(items)
        if not size:
            return {"text": f"Dạ {goi} ơi, em vẫn giữ {mo_ta} cho {goi} nha, {goi} nặng khoảng bao nhiêu ký "
                            f"để em chọn size ạ?", "buttons": True}
        if not gio.get("sdt") or not gio.get("dia_chi"):
            return {"text": f"Dạ {goi} ơi, em vẫn giữ {mo_ta} size {size} cho {goi} nha, {goi} gửi em sđt với "
                            f"địa chỉ để em lên đơn ạ?", "buttons": False}
        if not addr_complete(str(gio.get("dia_chi") or "")):
            return {"text": f"Dạ {goi} ơi, {goi} gửi em thêm phường, quận, tỉnh để em lên đơn {mo_ta} cho {goi} nha?",
                    "buttons": False}
        return None
    if not profile.get("has_sent_product_photos"):
        return {"text": f"Dạ {goi} ơi, {goi} cần em gửi mẫu áo với tư vấn size không ạ?", "buttons": False}
    if size:
        return {"text": f"Dạ {goi} ơi, {goi} ưng mẫu nào chưa ạ, nhắn em số mẫu hoặc màu áo để em giữ size {size} "
                        f"cho {goi} nha?", "buttons": False}
    return {"text": f"Dạ {goi} ơi, {goi} ưng mẫu nào chưa ạ, {goi} nặng khoảng bao nhiêu ký để em chọn size luôn nha?",
            "buttons": True}


def find_nudges(customers: Dict[str, Dict[str, Any]], histories: Dict[str, List[Dict[str, Any]]],
                now: Optional[datetime] = None, vn_hour: Optional[int] = None,
                paused: Optional[Callable[[str], bool]] = None,
                handed_over: Optional[Callable[[str], bool]] = None) -> List[Dict[str, Any]]:
    """Khách cần nhắc lúc này: [{sender_id, text, buttons}]."""
    from app.services import human_reply as hr
    if not getattr(settings, "NUDGE_ENABLED", True):
        return []
    now = now or datetime.now()
    vn_hour = datetime.now(_VN).hour if vn_hour is None else vn_hour
    if not 8 <= vn_hour < 21:
        return []  # đêm thì chờ sáng (vẫn trong 23 giờ thì sáng mai nhắc)
    after = float(getattr(settings, "NUDGE_AFTER_MINUTES", 90))
    out = []
    for sid, prof in (customers or {}).items():
        if prof.get("nudged_at") or (prof.get("gio_hang") or {}).get("da_len_don"):
            continue
        last = _parse_time(prof.get("last_msg_at"))
        if not last:
            continue
        silent = (now - last).total_seconds() / 60.0
        if silent < after or silent > NUDGE_MAX_MINUTES:
            continue
        hist = histories.get(sid) or []
        users = [str(m.get("content") or "") for m in hist if m.get("role") == "user"]
        if not users or not hist or hist[-1].get("role") != "assistant":
            continue  # khách nhắn sau cùng (bot chưa trả lời) thì không nhắc
        last_bot = str(hist[-1].get("content") or "")
        if "?" not in last_bot or hr.needs_owner(last_bot) or "cảm ơn" in last_bot.lower():
            continue
        lu = users[-1].lower()
        if hr.is_no(lu) or hr.is_thinking(lu) or hr.is_upsell_complaint(lu) or re.search(
                r"không (?:mua|lấy|cần)|ko (?:mua|lấy|cần)|\bthôi\b|đừng nhắn|khỏi nhắn|spam", lu):
            continue
        if (paused and paused(sid)) or (handed_over and handed_over(sid)):
            continue
        msg = nudge_message(prof)
        if msg:
            out.append(dict(msg, sender_id=sid))
    return out


async def send_nudges() -> int:
    """Gửi câu nhắc cho khách im lâu. Mỗi khách chỉ 1 lần (ghi nudged_at TRƯỚC khi gửi). Trả về số tin đã gửi."""
    if not getattr(settings, "NUDGE_ENABLED", True):
        return 0
    from app.services import human_reply as hr
    from app.services.customer_service import _load_customers, save_customer_profile
    from app.services.facebook_service import send_text_message
    from app.services.handover_service import ever_handed_over, is_bot_paused
    from app.routers import webhook as wh

    todo = find_nudges(_load_customers(), wh._conversation_history,
                       paused=lambda sid: is_bot_paused(sid)[0], handed_over=ever_handed_over)
    sent = 0
    for n in todo:
        sid = n["sender_id"]
        save_customer_profile(sid, nudged_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        try:
            ok = await send_text_message(sid, n["text"], quick_replies=hr.size_quick_replies() if n["buttons"] else None)
        except Exception as e:
            logger.warning(f"[Nhắc khách] Không gửi được cho {sid}: {e}")
            ok = False
        if ok:
            sent += 1
            wh._conversation_history[sid].append({"role": "assistant", "content": n["text"]})
            logger.info(f"[Nhắc khách] {sid}: {n['text'][:60]}")
    if todo:
        wh._persist_history()
    return sent
