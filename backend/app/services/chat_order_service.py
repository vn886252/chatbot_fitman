"""
Lên đơn từ chat Messenger bằng 1 tin Telegram (kyle 22/12: "a muốn nhắn nó qua telegram ko thông qua e").

Chủ shop nhắn bot Telegram:
    lên đơn Nghiệp
    lên đơn Nghiệp mẫu 14, 13 size S
    lên đơn Nghiệp mẫu 14, 13 size S sđt 0901234567 đc 12 Lê Lợi, phường Thông Tây Hội, hcm
hoặc trả lời (reply) tin báo khách của bot bằng "lên đơn", hoặc bấm nút "📦 Tạo đơn khách này".

Bot tìm khách theo tên, đọc chat Messenger của khách (Graph API, 3 ngày gần nhất), lấy SĐT, địa chỉ, mẫu, size,
ghi chú giao hàng. Chủ shop ghi thêm gì thì lấy theo chủ shop. Đủ thông tin thì lưu đơn + gửi bản xem trước Pancake
kèm nút "📦 Lên đơn Pancake" (bấm mới tạo đơn trên POS). Thiếu gì thì báo đúng phần thiếu, không tự điền
(khách gửi mẫu / địa chỉ bằng ảnh thì bot không đọc được, chat thật 22/12).
"""
import html
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

PENDING_SECONDS = 30 * 60
CHAT_WINDOW_HOURS = 72
_pending: Dict[str, Dict[str, Any]] = {}   # chat Telegram -> {psid, name, extra, at} khi còn thiếu thông tin
_choices: Dict[str, Dict[str, Any]] = {}   # chat Telegram -> {extra, at} khi tên khớp nhiều khách

CMD_RE = re.compile(r"^\s*(?:/lendon|/len_don|lên\s+đơn|len\s+don)(?:\s+cho)?\b", re.I)
_SOFT_CMD_RE = re.compile(r"^\s*(?:tạo\s+đơn|tao\s+don|chốt\s+đơn|chot\s+don)(?:\s+cho)?\b", re.I)
_EXTRA_START_RE = re.compile(
    r"(?<!\w)(?:mẫu|mau|mã|áo|ao|quần|quan|size|sz|sđt|sdt|đt|số đt|địa chỉ|dia chi|đc|dc|ghi chú|ghi chu|note)(?!\w)|\d",
    re.I)
_NAME_PREFIX_RE = re.compile(r"^(?:cho\s+)?(?:khách|khach|kh|anh|chị|chi|bạn|ban|a|c)\s+", re.I)
_ADDR_MARK_RE = re.compile(r"(?<!\w)(?:địa chỉ|dia chi|đc|dc)\s*:?\s*", re.I)
_NOTE_MARK_RE = re.compile(r"(?<!\w)(?:ghi chú|ghi chu|note)\s*:?\s*", re.I)
_CODES_ONLY_RE = re.compile(r"^\s*(?:(?:b|yl|r|w|q)?\d{1,2}\s*(?:,|;|\+|và|va|với|voi)?\s*)+(?:size\s*(?:xl|s|m|l))?\s*$", re.I)
_ADDR_END_RE = re.compile(r"(?<!\w)(?:size|sz|mẫu|mau|mã|ghi chú|ghi chu|note)(?!\w)", re.I)
_SIZE_RE = re.compile(r"(?<!\w)(?:size|sz|sai)\s*:?\s*(xl|s|m|l)(?!\w)", re.I)
_INFO_START_RE = re.compile(r"^\s*(?:mẫu|mau|mã|size|sz|sđt|sdt|đt|địa chỉ|dia chi|đc|dc|ghi chú|note|áo|quần)\b", re.I)


def _fold(s: str) -> str:
    from app.tools.business_rules import bo_dau
    return re.sub(r"\s+", " ", bo_dau(str(s or "")).lower()).strip()


def is_command(text: str) -> bool:
    return bool(CMD_RE.match(text or ""))


def soft_command_rest(text: str) -> Optional[str]:
    """"tạo đơn Nghiệp", "chốt đơn khách Nghiệp" (không có SĐT): cũng là lên đơn từ chat. None = không phải."""
    m = _SOFT_CMD_RE.match(text or "")
    if not m:
        return None
    from app.services.llm_service import extract_phone
    rest = (text or "")[m.end():].strip()
    if not rest or extract_phone(rest) or re.match(r"^\s*thủ công|thu cong", rest, re.I):
        return None
    return rest


def psid_from_reply(msg: Dict[str, Any]) -> str:
    """Tin chủ shop trả lời (reply) tin báo khách của bot: lấy ID khách trong tin đó."""
    rep = (msg or {}).get("reply_to_message") or {}
    txt = str(rep.get("text") or rep.get("caption") or "")
    m = re.search(r"(?<!Ad )\bID:?\s*(\d{6,})", txt)
    return m.group(1) if m else ""


def split_command(text: str) -> Tuple[str, str]:
    """"lên đơn Nghiệp mẫu 14, 13 size S" -> ("Nghiệp", "mẫu 14, 13 size S")."""
    t = CMD_RE.sub("", text or "", count=1)
    t = _SOFT_CMD_RE.sub("", t, count=1)
    lines = [x.strip() for x in t.strip().split("\n")]
    first, more = (lines[0] if lines else ""), "\n".join(lines[1:])
    m = _EXTRA_START_RE.search(first)
    name = (first[:m.start()] if m else first).strip(" ,:-.")
    extra = ((first[m.start():] if m else "") + ("\n" + more if more else "")).strip()
    name = _NAME_PREFIX_RE.sub("", name).strip(" ,:-.")
    if re.fullmatch(r"(?i)(?:này|nay|đó|do|kia|khách|khach)?", name):
        name = ""  # "lên đơn khách này" mà không trả lời tin báo khách: không biết khách nào
    return name, extra


def parse_extra(extra: str) -> Dict[str, Any]:
    """Thông tin chủ shop ghi thêm: mẫu, size, SĐT, địa chỉ, ghi chú."""
    from app.services.llm_service import extract_phone, extract_address
    from app.tools.business_rules import phan_tich_ma_chon
    out: Dict[str, Any] = {}
    t = (extra or "").strip()
    if not t:
        return out
    m = _NOTE_MARK_RE.search(t)
    if m:
        out["note"] = t[m.end():].split("\n")[0].strip(" ,.")
        t = (t[:m.start()] + "\n" + "\n".join(t[m.end():].split("\n")[1:])).strip()
    phone = extract_phone(t)
    if phone:
        out["phone"] = phone
        from app.services.llm_service import _PHONE_RE
        t = _PHONE_RE.sub(" ", t)
        t = re.sub(r"(?i)(?<!\w)(?:sđt|sdt|số đt|đt)\s*:?", " ", t)
    m = _ADDR_MARK_RE.search(t)
    if m:
        line = t[m.end():].split("\n")[0]
        cut = _ADDR_END_RE.search(line)  # "đc 12 Lê Lợi, hcm size S": phần sau địa chỉ
        out["address"] = (line[:cut.start()] if cut else line).strip(" ,.")
        t = (t[:m.start()] + " " + (line[cut.start():] if cut else "") + "\n"
             + "\n".join(t[m.end():].split("\n")[1:])).strip()
    else:
        addr, rest = extract_address(t, True)
        if addr and re.search(r"\d", addr) and not re.match(r"^\s*(?:mẫu|mau|áo|size)", addr, re.I):
            out["address"] = addr
            t = rest
    m = _SIZE_RE.search(t)
    if m:
        out["size"] = m.group(1).upper()
    src = _SIZE_RE.sub(" ", t)
    if _CODES_ONLY_RE.match(src) and re.search(r"\d", src):
        src = "mẫu " + src  # anh gõ "6, 14" khi bot hỏi mẫu
    sel = phan_tich_ma_chon(src)
    codes = list(sel.get("ao") or []) + list(sel.get("quan") or [])
    unknown = []
    for k in sel.get("khong_ro") or []:
        mk = re.search(r"\d+", str(k))
        # trên POS áo bóng rổ ghi mẫu 48 (đen = B1), 49 (trắng = B2): anh gõ số POS thì hiểu là B1 / B2
        alias = {"48": "B1", "49": "B2"}.get(mk.group(0)) if mk else None
        if alias:
            codes.append(alias)
        else:
            unknown.append(str(k))
    if codes and "size" not in out and len(t) < 40:
        mb = re.search(r"(?<!\w)(xl|m|l|s)\s*$", t, re.I)  # "b2 xl"
        if mb:
            out["size"] = mb.group(1).upper()
    if codes:
        out["codes"] = codes
    if unknown:
        out["unknown"] = unknown
    return out


def _vn(ts: str) -> str:
    try:
        d = datetime.strptime(str(ts)[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
        return d.astimezone(timezone(timedelta(hours=7))).strftime("%H:%M %d/%m")
    except Exception:
        return ""


def _token() -> str:
    return str(getattr(settings, "FB_CONVERSATIONS_TOKEN", "") or getattr(settings, "FB_PAGE_ACCESS_TOKEN", "") or "")


def _graph_url(path: str) -> str:
    return f"https://graph.facebook.com/{getattr(settings, 'FB_GRAPH_VERSION', 'v26.0')}/{path}"


async def _graph_get(path: str, params: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    token = _token()
    if not token:
        return None, "chưa có token Trang"
    try:
        async with httpx.AsyncClient(timeout=10.0) as c:
            r = await c.get(_graph_url(path), params=dict(params, access_token=token))
        data = r.json()
    except Exception as e:
        return None, f"lỗi mạng ({type(e).__name__})"
    if r.status_code != 200 or not isinstance(data, dict) or "error" in data:
        err = (data.get("error") or {}) if isinstance(data, dict) else {}
        return None, f"Facebook từ chối (HTTP {r.status_code}, code {err.get('code')})"
    return data, ""


async def find_customers(name: str) -> List[Tuple[str, str]]:
    """Khách có tên khớp (không dấu, đủ các chữ chủ shop gõ). Ưu tiên khách nhắn gần nhất."""
    q = _fold(name).split()
    if not q:
        return []

    def hit(full: str) -> bool:
        words = _fold(full).split()
        return all(w in words for w in q)

    found: Dict[str, Tuple[str, str]] = {}
    try:
        from app.services.customer_service import _load_customers
        profs = _load_customers()
        rows = sorted(profs.items(), key=lambda kv: str(kv[1].get("last_msg_at") or ""), reverse=True)
        for sid, p in rows:
            nm = str(p.get("ten_khach_hang") or "")
            if nm and hit(nm):
                found.setdefault(sid, (sid, nm))
    except Exception as e:
        logger.warning(f"[Lên đơn chat] Không đọc được hồ sơ khách: {type(e).__name__}")
    data, err = await _graph_get("me/conversations", {"fields": "participants,updated_time", "limit": 50})
    if data:
        convs = [c for c in data.get("data") or [] if isinstance(c, dict)]
        seen: Dict[str, int] = {}
        for conv in convs:
            for p in (conv.get("participants") or {}).get("data") or []:
                seen[str(p.get("id") or "")] = seen.get(str(p.get("id") or ""), 0) + 1
        # Trang có mặt trong mọi hội thoại, khách thì chỉ 1
        page_ids = {pid for pid, n in seen.items() if len(convs) > 1 and n == len(convs)}
        page_ids.add(str(getattr(settings, "PANCAKE_PAGE_ID", "") or ""))
        for conv in convs:
            for p in (conv.get("participants") or {}).get("data") or []:
                pid, nm = str(p.get("id") or ""), str(p.get("name") or "")
                if pid and pid not in page_ids and nm and hit(nm):
                    found.setdefault(pid, (pid, nm))
    elif err:
        logger.info(f"[Lên đơn chat] Không tìm được hội thoại theo tên: {err}")
    return list(found.values())[:6]


async def read_chat(psid: str) -> Dict[str, Any]:
    """Tin nhắn trong CHAT_WINDOW_HOURS giờ gần nhất, cũ trước mới sau: [{"khach": bool, "text": str, "luc": str}]."""
    params: Dict[str, Any] = {"user_id": psid, "fields": "participants,messages.limit(80){message,from,created_time}"}
    try:
        from app.services.facebook_service import is_instagram
        if is_instagram(psid):
            params["platform"] = "instagram"
    except Exception:
        pass
    data, err = await _graph_get("me/conversations", params)
    out: Dict[str, Any] = {"name": "", "messages": [], "older": [], "source": "facebook", "error": err}
    if data and data.get("data"):
        conv = data["data"][0]
        for p in (conv.get("participants") or {}).get("data") or []:
            if str(p.get("id")) == str(psid):
                out["name"] = str(p.get("name") or "")
        msgs = list(((conv.get("messages") or {}).get("data") or []))
        times = []
        for m in msgs:
            try:
                times.append(datetime.strptime(str(m.get("created_time"))[:19], "%Y-%m-%dT%H:%M:%S"))
            except Exception:
                times.append(None)
        newest = max([t for t in times if t] or [datetime.utcnow()])
        for m, t in zip(reversed(msgs), reversed(times)):
            row = {"khach": str((m.get("from") or {}).get("id")) == str(psid),
                   "text": str(m.get("message") or "").strip(), "luc": _vn(m.get("created_time")),
                   "ngay": t.strftime("%d/%m/%y") if t else ""}
            old_msg = bool(t and newest - t > timedelta(hours=CHAT_WINDOW_HOURS))
            out["older" if old_msg else "messages"].append(row)
        return out
    # Không đọc được Facebook: dùng lịch sử chat bot đang giữ (mất khi Render khởi động lại)
    try:
        from app.routers.webhook import _conversation_history
        hist = list(_conversation_history.get(psid) or [])
    except Exception:
        hist = []
    if hist:
        out["source"] = "bot"
        for m in hist:
            c = str(m.get("content") or "")
            khach = m.get("role") == "user"
            if khach and c.startswith("[Khách gửi ảnh"):
                c = c.split(":", 1)[1].strip() if ":" in c else ""
            out["messages"].append({"khach": khach, "text": c, "luc": ""})
    return out


def extract_from_chat(messages: List[Dict[str, Any]], profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """SĐT, địa chỉ, mẫu, size, ghi chú khách nhắn (chỉ tin của khách)."""
    from app.services import human_reply as hr
    from app.services.llm_service import (extract_phone, extract_address, extract_body_measurements_from_text,
                                          _PHONE_RE, cart_info, is_question_msg)
    from app.tools.business_rules import phan_tich_ma_chon, tinh_size
    phone, addr, size = "", "", ""
    codes: List[str] = []
    notes: List[str] = []
    weight = height = None
    photos = 0
    want_n = 0
    asked_addr = False
    for m in messages:
        text = m.get("text") or ""
        if not m.get("khach"):
            low = text.lower()
            asked_addr = bool(re.search(r"địa chỉ|dia chi|phường|tỉnh|sđt|sdt", low))
            continue
        if not text:
            photos += 1
            continue
        low = text.lower()
        src, note = hr.split_delivery_note(text)
        if note:
            notes.append(note)
        p = extract_phone(src)
        if p:
            phone = p
        a, rest = extract_address(src, asked_addr)
        if a:
            addr = hr.merge_address(addr, a, hr.addr_is_edit(src.lower())) if addr else a
        else:
            frag = re.sub(r"\s+", " ", _PHONE_RE.sub(" ", src)).strip(" ,.;:-")
            if frag and hr.addr_fragment(frag) and (addr or asked_addr):
                addr = hr.merge_address(addr, frag, hr.addr_is_edit(low))
            rest = src
        sel = phan_tich_ma_chon(_PHONE_RE.sub(" ", rest))
        found = list(sel.get("ao") or []) + list(sel.get("quan") or [])
        if found:
            if re.search(r"(?<!\w)(?:đổi|doi|thay|thôi|thoi)(?!\w)", low) or not codes:
                codes = found
            elif re.search(r"(?<!\w)(?:thêm|them|với|voi|nữa|nua|và)(?!\w)", low):
                codes = codes + [c for c in found if c not in codes]
            else:
                codes = found
        mn = hr._PHOTO_COUNT_RE.search(low)
        if mn:
            want_n = {"hai": 2, "ba": 3}.get(mn.group(1)) or int(mn.group(1))
        s = hr.size_from_message(low, is_question_msg(low), True)
        if s and s != "XXL":
            size = s
        w, h = extract_body_measurements_from_text(text)
        weight, height = w or weight, h or height
        asked_addr = False
    prof = profile or {}
    cart = (prof.get("gio_hang") or {})
    info = cart_info(prof)
    bot_codes = list(cart.get("ao") or []) + list(cart.get("quan") or []) if (info["sdt"] or info["dia_chi"] or cart.get("luc")) else []
    if not codes and bot_codes:
        codes = bot_codes
    phone = phone or info["sdt"]
    addr = addr or info["dia_chi"]
    if info.get("ghi_chu") and info["ghi_chu"] not in notes:
        notes.append(info["ghi_chu"])
    if not size:
        size = str(prof.get("size_ao") or "")
    if not size and (weight or prof.get("can_nang")):
        try:
            r = tinh_size(float(weight or prof.get("can_nang")), height or prof.get("chieu_cao"))
            mm = re.search(r"Áo\s*([SMLX]+)", r.get("size", "")) if not r.get("het_size") else None
            size = mm.group(1) if mm else ""
        except Exception:
            pass
    if weight and not prof.get("can_nang"):
        notes.insert(0, (f"{('1m' + str(int(round((height - 1) * 100))).zfill(2)) if height and height < 3 else ''} "
                         f"{int(weight)}kg").strip())
    return {"phone": phone, "address": addr, "codes": codes, "size": size, "notes": notes, "photos": photos,
            "want_n": want_n}


def old_phone_in_chat(older: List[Dict[str, Any]]) -> Tuple[str, str]:
    """SĐT khách tự gõ trong chat cũ hơn 3 ngày (khách cũ mua lại): (sđt, ngày) hoặc ("", "")."""
    from app.services.llm_service import extract_phone
    for m in reversed(older or []):
        if m.get("khach") and m.get("text"):
            p = extract_phone(m["text"])
            if p:
                return p, str(m.get("ngay") or "")
    return "", ""


def _has_house(addr: str) -> bool:
    from app.services import human_reply as hr
    try:
        return bool(hr.addr_parts(addr).get("so_nha"))
    except Exception:
        return bool(re.search(r"\d", addr or ""))


NO_HOUSE_NOTE = "Thiếu số nhà, đường (chủ shop điền)"


def _missing(d: Dict[str, Any]) -> List[str]:
    from app.services import human_reply as hr
    miss = []
    if not d.get("codes"):
        miss.append("mã mẫu")
    elif d.get("want_n") and len(d["codes"]) < int(d["want_n"]):
        miss.append(f"mã mẫu (khách nói lấy {d['want_n']} mẫu, chat mới ghi {', '.join(d['codes'])}; "
                    f"mẫu còn lại khách gửi bằng ảnh)")
    if not d.get("size"):
        miss.append("size")
    if not d.get("phone"):
        miss.append("SĐT")
    if not d.get("address"):
        miss.append("địa chỉ")
    elif not hr.addr_complete(d["address"]):
        miss.append("địa chỉ đủ (số nhà, đường, phường, tỉnh)")
    return miss


def _summary(name: str, d: Dict[str, Any], chat: Dict[str, Any], from_owner: Dict[str, Any]) -> str:
    def src(k: str) -> str:
        return " <i>(anh ghi)</i>" if k in from_owner else ""
    lines = [f"📋 <b>ĐỌC CHAT KHÁCH {html.escape(name or '')}</b>"]
    if chat.get("source") == "bot":
        lines.append("<i>(không đọc được Facebook, dùng lịch sử chat bot đang giữ)</i>")
    elif chat.get("error") and not chat.get("messages"):
        lines.append(f"⚠️ <i>Không đọc được chat Facebook ({html.escape(chat['error'])}), em chỉ có thông tin bot đang giữ.</i>")
    lines.append(f"• Mẫu: {html.escape(', '.join(d['codes'])) if d.get('codes') else '❓ chưa có'}{src('codes')}")
    lines.append(f"• Size: {html.escape(d.get('size') or '❓ chưa có')}{src('size')}")
    psrc = f" <i>(lấy từ {html.escape(d['phone_src'])}, anh kiểm lại)</i>" if d.get("phone_src") and "phone" not in from_owner else ""
    lines.append(f"• SĐT: {html.escape(d.get('phone') or '❓ chưa có')}{src('phone')}{psrc}")
    lines.append(f"• Địa chỉ: {html.escape(d.get('address') or '❓ chưa có')}{src('address')}")
    if d.get("address") and not _has_house(d["address"]):
        lines.append("   ⚠️ Địa chỉ chưa có số nhà / tên đường: anh điền thêm trên POS (em đã ghi vào ghi chú đơn).")
    if d.get("notes"):
        lines.append(f"• Ghi chú: {html.escape('; '.join(d['notes']))}")
    if d.get("photos"):
        lines.append(f"🖼️ Khách có gửi {d['photos']} ảnh (bot không đọc được chữ trong ảnh: mẫu hay địa chỉ trong ảnh anh xem chat).")
    last = [m for m in chat.get("messages") or [] if m.get("khach") and m.get("text")][-4:]
    if last:
        lines.append("💬 Tin khách gần nhất:")
        lines += [f"   {html.escape(m['luc'] + ' ' if m.get('luc') else '')}{html.escape(m['text'][:120])}" for m in last]
    return "\n".join(lines)


async def handle(user_chat_id: str, text: str = "", psid: str = "", extra_text: Optional[str] = None) -> bool:
    """Lệnh "lên đơn ..." / nút "Tạo đơn khách này" / tin trả lời tin báo khách."""
    from app.services.telegram_service import send_telegram_message
    name_q, extra = split_command(text) if extra_text is None else ("", extra_text)
    if not psid:
        if not name_q:
            return await send_telegram_message(
                "📦 <b>LÊN ĐƠN TỪ CHAT KHÁCH</b>\n\nAnh nhắn: <code>lên đơn [tên khách]</code>, ghi thêm mẫu / size / SĐT / "
                "địa chỉ nếu chat chưa có.\n\n💡 Ví dụ:\n<code>lên đơn Nghiệp</code>\n"
                "<code>lên đơn Nghiệp mẫu 14, 13 size S</code>\n"
                "<code>lên đơn Nghiệp mẫu 14, 13 size S sđt 0901234567 đc 12 Lê Lợi, phường Thông Tây Hội, hcm</code>\n\n"
                "Hoặc trả lời (reply) tin báo khách của bot bằng chữ <code>lên đơn</code>.", chat_id=user_chat_id)
        found = await find_customers(name_q)
        if not found:
            return await send_telegram_message(
                f"❓ Không tìm thấy khách tên <b>{html.escape(name_q)}</b> trong 50 chat gần nhất. Anh gõ đúng tên Facebook "
                f"của khách, hoặc trả lời (reply) tin báo khách của bot bằng <code>lên đơn</code> nha.", chat_id=user_chat_id)
        if len(found) > 1:
            _choices[user_chat_id] = {"extra": extra, "at": time.time()}
            rows = [[{"text": nm[:40], "callback_data": f"lendon_{sid}"}] for sid, nm in found]
            return await send_telegram_message(f"Có {len(found)} khách tên <b>{html.escape(name_q)}</b>, anh chọn đúng khách nha:",
                                               reply_markup={"inline_keyboard": rows}, chat_id=user_chat_id)
        psid = found[0][0]
    return await _build(user_chat_id, psid, parse_extra(extra))


async def handle_choice(user_chat_id: str, psid: str) -> bool:
    ch = _choices.pop(user_chat_id, None) or {}
    extra = ch.get("extra", "") if time.time() - float(ch.get("at") or 0) < PENDING_SECONDS else ""
    return await _build(user_chat_id, psid, parse_extra(extra))


def pending_for(user_chat_id: str, text: str) -> bool:
    """Tin bổ sung cho lần lên đơn còn thiếu ("mẫu 14, 13", "sđt 09..", "đc 12 Lê Lợi...")."""
    p = _pending.get(user_chat_id)
    if not p or time.time() - float(p.get("at") or 0) > PENDING_SECONDS:
        return False
    if re.match(r"^\s*(?:mẫu mới|mau moi)\b", text or "", re.I):
        return False
    from app.services.llm_service import extract_phone
    from app.services import human_reply as hr
    t = text or ""
    return bool(_INFO_START_RE.match(t) or extract_phone(t) or _CODES_ONLY_RE.match(t) or hr.addr_complete(t))


def is_reply_order(text: str) -> bool:
    """Trả lời tin báo khách bằng "đơn", "tạo đơn", "chốt đơn", "lên đơn"."""
    from app.services.llm_service import extract_phone
    return bool(re.match(r"^\s*(?:(?:tạo|tao|chốt|chot|lên|len)\s+)?(?:đơn|don)\b", text or "", re.I)) \
        and not extract_phone(text or "") and not re.search(r"thủ công|thu cong", text or "", re.I)


async def handle_pending(user_chat_id: str, text: str) -> bool:
    p = _pending.get(user_chat_id) or {}
    owner = dict(p.get("owner") or {})
    owner.update(parse_extra(text))
    return await _build(user_chat_id, p["psid"], owner)


async def _build(user_chat_id: str, psid: str, owner: Dict[str, Any]) -> bool:
    from app.services.telegram_service import send_telegram_message
    from app.services.customer_service import get_customer_profile
    from app.services.llm_service import build_order_items
    from app.tools.business_rules import tinh_gia
    chat = await read_chat(psid)
    prof = get_customer_profile(psid) or {}
    name = chat.get("name") or str(prof.get("ten_khach_hang") or "") or "Khách hàng"
    if not chat["messages"] and not prof and not owner:
        _pending[user_chat_id] = {"psid": psid, "owner": owner, "at": time.time()}
        return await send_telegram_message(
            f"⚠️ Không đọc được chat của khách <code>{html.escape(psid)}</code> ({html.escape(chat.get('error') or 'không có tin')}). "
            f"Anh nhắn đủ: <code>mẫu .. size .. sđt .. đc ..</code> em lên đơn theo anh ghi.", chat_id=user_chat_id)
    d = extract_from_chat(chat["messages"], prof)
    for k in ("codes", "size", "phone", "address"):
        if owner.get(k):
            d[k] = owner[k]
    if owner.get("codes"):
        d["want_n"] = 0  # anh ghi mẫu thì theo anh
    if not d.get("phone"):
        # Khách cũ mua lại không gõ SĐT: lấy SĐT khách gõ trong chat cũ, hoặc ở đơn cũ trên POS của đúng khách này
        p, day = old_phone_in_chat(chat.get("older") or [])
        if p:
            d["phone"], d["phone_src"] = p, f"khách gõ trong chat cũ {day}".strip()
        else:
            try:
                from app.services import pancake_pos_service as pos
                if pos.enabled():
                    old = await pos.old_phone_for_customer(name, psid)
                    if old.get("phone"):
                        d["phone"], d["phone_src"] = old["phone"], f"đơn cũ trên POS #{old['order_id']} {old['date']}".strip()
            except Exception as e:
                logger.info(f"[Lên đơn chat] Không tra được đơn cũ trên POS: {type(e).__name__}")
    if owner.get("note"):
        d["notes"] = list(d.get("notes") or []) + [owner["note"]]
    head = _summary(name, d, chat, owner)
    if owner.get("unknown"):
        _pending[user_chat_id] = {"psid": psid, "owner": {k: v for k, v in owner.items() if k != "unknown"}, "at": time.time()}
        return await send_telegram_message(
            f"{head}\n\n⚠️ <b>Em không thấy {html.escape(', '.join(owner['unknown']))} trong danh sách mẫu.</b> "
            f"Anh gõ lại mã mẫu giúp em (ví dụ <code>mẫu 6, 14</code>, <code>b1</code>).", chat_id=user_chat_id)
    miss = _missing(d)
    if miss:
        _pending[user_chat_id] = {"psid": psid, "owner": owner, "at": time.time()}
        ex = " ".join(x for x, need in (
            ("mẫu 6, 14", any(m.startswith("mã mẫu") for m in miss)), ("size S", "size" in miss),
            ("sđt 0901234567", "SĐT" in miss), ("đc 12 Lê Lợi, phường Bến Thành, hcm", any(m.startswith("địa chỉ") for m in miss)),
        ) if need)
        return await send_telegram_message(
            f"{head}\n\n⚠️ <b>Còn thiếu: {html.escape(', '.join(miss))}.</b>\nAnh nhắn tiếp phần thiếu (trong 30 phút), ví dụ "
            f"<code>{html.escape(ex)}</code>. Em không tự điền phần chat không có.", chat_id=user_chat_id)
    _pending.pop(user_chat_id, None)
    if not _has_house(d["address"]) and NO_HOUSE_NOTE not in (d.get("notes") or []):
        d["notes"] = list(d.get("notes") or []) + [NO_HOUSE_NOTE]
    cart = {"ao": [c for c in d["codes"] if not str(c).upper().startswith("Q")],
            "quan": [c for c in d["codes"] if str(c).upper().startswith("Q")]}
    n = len(d["codes"])
    from app.services.order_service import save_order
    order = save_order({
        "ten_khach_hang": name, "so_dien_thoai": d["phone"], "dia_chi": d["address"], "so_luong": n,
        "tong_tien": tinh_gia(n)["tong_tien"], "danh_sach_mon": build_order_items(cart, d["size"], d["size"]),
        "sender_id": psid, "ghi_chu": "; ".join(d.get("notes") or []),
    })
    if not order:
        return await send_telegram_message(f"{head}\n\n❌ Lưu đơn không được (SĐT / địa chỉ / tiền chưa hợp lệ).",
                                           chat_id=user_chat_id)
    from app.services import pancake_pos_service as pos
    if not pos.enabled():
        return await send_telegram_message(f"{head}\n\n✅ Đã lưu đơn <code>{html.escape(order['id'])}</code>. "
                                           f"(Chưa bật Pancake trên Render nên chưa có nút lên POS.)", chat_id=user_chat_id)
    if order.get("pancake_order_id"):
        return await send_telegram_message(
            f"{head}\n\nℹ️ Đơn <code>{html.escape(order['id'])}</code> đã lên Pancake #{html.escape(str(order['pancake_order_id']))} "
            f"rồi. Anh sửa trên POS nếu cần nha.", chat_id=user_chat_id)
    try:
        pv = await pos.build_preview(order)
    except pos.PancakeError as e:
        return await send_telegram_message(f"{head}\n\n⚠️ Đã lưu đơn <code>{html.escape(order['id'])}</code> nhưng chưa đọc được "
                                           f"Pancake: {html.escape(e.vi())}", chat_id=user_chat_id)
    try:
        dups = await pos.recent_pos_orders_by_phone(order.get("so_dien_thoai"))
    except pos.PancakeError:
        dups = []
    if dups:
        # POS đã có đơn cùng SĐT 2 ngày gần đây (anh lên tay, hoặc đã lên từ máy khác): không đưa nút để khỏi trùng
        d0 = dups[0]
        ins = str(d0.get("inserted_at") or "")
        when = _vn(ins) if ins else ""
        return await send_telegram_message(
            f"{head}\n\n{pos.format_preview(order, pv)}\n\n⚠️ <b>POS đã có đơn #{html.escape(str(d0.get('id') or ''))} cùng SĐT</b>"
            f"{' (tạo ' + html.escape(when) + ')' if when else ''}. Em không đưa nút lên đơn để khỏi trùng, "
            f"cần sửa thì anh sửa trên POS nha.", chat_id=user_chat_id)
    return await send_telegram_message(f"{head}\n\n{pos.format_preview(order, pv)}",
                                       reply_markup=pos.preview_keyboard(order["id"], pv["ok"]), chat_id=user_chat_id)
