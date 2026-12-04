import os
import re
import json
import asyncio
import logging
from typing import List, Dict, Optional, Any
import httpx
from datetime import datetime, timedelta
from app.config import settings
from app.prompts.system_prompt import get_system_prompt
from app.tools.schemas import FITMAN_TOOLS, AVAILABLE_FUNCTIONS
from app.tools.business_rules import tim_anh_san_pham, ALL_ANH_QUAN, ALL_ANH_AO, chuan_hoa_ma_quan
from app.services.customer_service import get_customer_profile, format_customer_memory_context, save_customer_profile

logger = logging.getLogger(__name__)

# Giới hạn độ dài câu trả lời của bot (chủ shop yêu cầu nhắn cực ngắn).
# Đơn đã chốt và bảng giá được phép dài hơn vì cần liệt kê.
MAX_REPLY_TOKENS = 220
MAX_REPLY_SENTENCES = 2

_SENTENCE_SPLIT = re.compile(r'(?<=[.!?…])\s+|\n+')


def enforce_brevity(text: str, max_sentences: int = MAX_REPLY_SENTENCES) -> str:
    """
    Lưới an toàn: nếu LLM vẫn trả lời dài, chỉ giữ câu đầu + câu hỏi cuối cùng.
    Không đụng vào tin nhắn chốt đơn / bảng giá (có nhiều dòng liệt kê có chủ đích).
    """
    if not text:
        return text
    lower = text.lower()
    if any(k in lower for k in ["chốt đơn", "tổng *", "1 món 180k", "1 món: 180k", "2 món 300k", "2 món: 300k"]):
        return text.strip()
    parts = [p.strip() for p in _SENTENCE_SPLIT.split(text.strip()) if p and p.strip()]
    if len(parts) <= max_sentences:
        return " ".join(parts)
    first = parts[0]
    if first.lower() in ("dạ", "dạ!", "dạ ạ", "dạ ạ!") and len(parts) > 2:
        first = f"{first} {parts[1]}"
    question = next((p for p in reversed(parts[1:]) if "?" in p), None)
    if not question:
        # Không có câu hỏi: giữ câu đầu, câu hỏi tương tác sẽ được thêm ở bước sau
        return first.strip()
    return f"{first} {question}".strip()



def extract_body_measurements_from_text(text: str) -> tuple[Optional[float], Optional[float]]:
    """
    Trích xuất cân nặng (kg) và chiều cao (m) từ tin nhắn.
    Hỗ trợ: '70kg', 'nặng 70kg', '1m60', 'cao 1m60', '1.60m', '165cm', 'cao 165', v.v.
    """
    if not text:
        return None, None
    # "162.63kg", "162,63", "170 65", "165/60 ký": chiều cao (cm) + cân nặng viết liền
    combo = re.search(r'(?<![\d.,])(1[4-9]\d)\s*[.,/\s-]\s*(\d{2,3})\s*(?:kg|kí|ký|ki|jg|kq|kgs|cân|can|k)?(?![\d.,])', text, re.IGNORECASE)
    if combo and 35 <= int(combo.group(2)) <= 150 and (
            re.search(r'(?:kg|kí|ký|ki|jg|kq|cân|can|k)\b', text[combo.end() - 4:combo.end() + 1], re.IGNORECASE)
            or len(re.findall(r"\S+", text)) <= 6):
        return float(combo.group(2)), int(combo.group(1)) / 100.0
    kg_m = re.search(r'(?:(?:nặng|nang)\s*)?(\d{2,3}(?:\.\d+)?)\s*(?:kg|kí|ký|ki|cân|can|jg|kq|kgs|kilo)\b', text, re.IGNORECASE)
    if not kg_m:
        kg_m = re.search(r'(?:nặng|nang)\s*(\d{2,3}(?:\.\d+)?)\b', text, re.IGNORECASE)
    weight = float(kg_m.group(1)) if kg_m else None
    if weight is not None and not (35 <= weight <= 160):
        weight = None  # số vô lý (vd "1620kg") -> coi như chưa có, để bot hỏi lại

    # Chiều cao: 1m60, 1m7, 1.70m, 170cm, cao 165
    h_m1 = re.search(r'\b1[mM](\d{1,2})\b', text)
    h_m2 = re.search(r'\b1\.\d{1,2}\s*m?\b', text)
    h_m3 = re.search(r'\b(1\d{2})\s*cm\b', text)
    h_m4 = re.search(r'(?:cao|chieu cao|chiều cao)\s*(1[4-9]\d)\b', text, re.IGNORECASE)
    # Kiểu nói tắt "m8 80kg", "m75 70": m8 = 1m80
    h_m5 = re.search(r'(?<![\w.])[mM](\d{1,2})\b', text) if (weight or re.search(r'(?:cao|chiều cao)', text, re.IGNORECASE)) else None
    if not weight:
        bare = re.search(r'\b1?[mM]\d{1,2}\s+(\d{2,3})\b', text)
        if bare and 40 <= int(bare.group(1)) <= 150:
            weight = float(bare.group(1))
            h_m5 = h_m5 or re.search(r'(?<![\w.])[mM](\d{1,2})\b', text)

    height = None
    if h_m1:
        d = h_m1.group(1)
        d_str = d if len(d) == 2 else d + "0"
        height = float("1." + d_str)
    elif h_m2:
        height = float(re.sub(r'[^\d.]', '', h_m2.group(0)))
    elif h_m3:
        height = float(h_m3.group(1)) / 100.0
    elif h_m4:
        height = float(h_m4.group(1)) / 100.0
    elif h_m5:
        d = h_m5.group(1)
        h5 = float("1." + (d if len(d) == 2 else d + "0"))
        height = h5 if 1.4 <= h5 <= 1.99 else None  # "M1" là mã mẫu, không phải 1m10

    return weight, height

_VIEW_KEYWORDS = [
    "xem", "coi", "ảnh", "hình", "hinh", "gửi mẫu", "gui mau", "gửi thêm", "gui them",
    "mẫu mới", "mau moi", "mẫu khác", "mau khac", "còn mẫu", "con mau", "thêm mẫu", "them mau",
    "có mẫu", "co mau", "mẫu nào", "mau nao", "mẫu gì", "mau gi", "sản phẩm", "san pham",
    "bảng size", "bang size", "size chart", "tất cả", "tat ca", "album", "catalog",
]
_AVAILABILITY_KEYWORDS = ["còn ko", "còn không", "con ko", "con khong", "còn hàng", "con hang", "còn k ", "còn size", "còn màu"]


def promises_images(reply: str) -> bool:
    """Câu trả lời có hứa gửi ảnh không ("em gửi anh 2 mẫu", "em gửi anh xem")."""
    return bool(re.search(r'(?i)em gửi (?:lại )?(?:anh|chị|bạn)', reply or ""))


def is_missing_photos_complaint(text_lower: str) -> bool:
    """"k thấy hình", "chưa thấy ảnh", "ảnh đâu e"."""
    return bool(re.search(r'(?:k|ko|không|khong|chưa|chua|hok|hông)\s*(?:thấy|thay|có|co|nhận|nhan)\s*(?:hình|hinh|ảnh|anh mẫu|ảnh mẫu)|(?:hình|ảnh)\s*đâu', text_lower))


def is_view_request(text_lower: str) -> bool:
    """Khách có đang chủ động xin xem ảnh / xem mẫu không."""
    return any(k in text_lower for k in _VIEW_KEYWORDS)


_CART_RESET_WORDS = ["đổi", "doi mau", "thay", "bỏ", "không lấy", "ko lấy", "k lấy", "chỉ lấy", "chi lay", "lấy lại", "lay lai"]


_MEASURE_FILLER = {"a", "anh", "em", "e", "dạ", "da", "ạ", "cao", "nặng", "nang", "kg", "kí", "ký", "ki", "cm", "cân",
                   "mình", "minh", "nha", "nhé", "nhe", "shop", "s", "ok", "vâng", "ừ", "uh", "thì", "thi", "là", "la", "tầm", "tam", "khoảng"}


def is_measurement_only(text_lower: str) -> bool:
    """Tin nhắn chỉ có chiều cao / cân nặng ("a m8 80kg", "1m75 70 ký")."""
    tokens = re.findall(r"[\wà-ỹđ.]+", text_lower)
    if not tokens:
        return False
    for t in tokens:
        if t in _MEASURE_FILLER or re.fullmatch(r"\d+(?:[.,]\d+)?(?:kg|kí|ký|ki|cm|m|jg|kq|kgs)?|1?m\d{1,2}|1m|\d|jg|kq|kgs|kilo", t):
            continue
        return False
    return True


_PHONE_RE = re.compile(r"(?<![\d+])(?:\+?84|0)(?:[ .\-]?\d){9}(?!\d)")
_ADDR_MARKER_RE = re.compile(
    r"(?:địa chỉ|đia chỉ|dia chi|đ/c|\bđc\b|\bdc\b|giao hàng|giao|ship (?:về|tới|đến|ra|vô)|gửi về|nhận (?:ở|tại)|nhà ở)\s*(?:về|tới|đến|ở|tại|vô)?\s*:?\s*"
)
_ADDR_PLACE_RE = re.compile(
    r"\b(?:quận|phường|huyện|xã|tỉnh|thị xã|thị trấn|thành phố|tp|tphcm|hcm|sài gòn|hà nội|đà nẵng|hải phòng|cần thơ|"
    r"đường|ngõ|ngách|hẻm|kiệt|thôn|ấp|khu phố|kp|chung cư|kđt|kcn|tổ)\b"
)
_ADDR_SHORT_RE = re.compile(r"\b[pq]\.?\s?\d{1,2}\b")
_HOUSE_NO_RE = re.compile(
    r"^\s*(?:số\s*)?\d+[a-z]?(?:/\d+)*\s+"
    r"(?!(?:áo|ao|quần|quan|cái|cai|mẫu|mau|bộ|món|con|chiếc|đen|trắng|size|kg|ký|kí|cân|cao|nặng|tuổi|với|và|còn|có|ko|không)\b)"
    r"[^\W\d_]{2,}\s+[^\W\d_]{2,}"
)
_QUESTION_RE = re.compile(
    r"\?|\b(?:ko|k|không|khong|hông|hok|hem|chưa|mấy|bao nhiêu|bao nhieu|bao lâu|sao|nào|gì|nhỉ|hả|hở)\s*(?:shop|e|em|ạ|a|s|vậy|v)?\s*[.!]*\s*$"
)


def is_question_msg(text_lower: str) -> bool:
    """"mua 3 cái có bớt ko", "ship ra hà nội mất mấy ngày", "có cod ko e"."""
    return bool(_QUESTION_RE.search((text_lower or "").strip())) or bool(
        re.search(r"\b(?:mấy ngày|bao lâu|bao nhiêu|có .{1,20} (?:ko|không|k)\b)", text_lower or ""))


def extract_phone(text: str) -> Optional[str]:
    """SĐT 10 số (cho phép viết cách: 0901 234 567, 0901.234.567)."""
    m = _PHONE_RE.search(text or "")
    if not m:
        return None
    num = re.sub(r"\D", "", m.group(0))
    return "0" + num[-9:] if not num.startswith("0") else num


def extract_address(text: str, bot_asked_address: bool = False) -> tuple[Optional[str], str]:
    """
    Tách địa chỉ giao hàng khỏi tin nhắn. Trả (địa chỉ hoặc None, phần còn lại để đọc mã mẫu).
    "12 lê lợi q1 hcm" -> địa chỉ, không phải quần Q1. "sdt 09.. giao 88 nguyễn trãi hà nội" -> "88 nguyễn trãi hà nội".
    """
    raw = text or ""
    low = raw.lower()
    if is_question_msg(low):
        return None, _PHONE_RE.sub(" ", raw)
    no_phone = _PHONE_RE.sub(" ", raw)
    no_phone = re.sub(r"(?i)\b(?:sdt|sđt|số điện thoại|so dien thoai|đt|dt|phone)\s*:?", " ", no_phone)
    no_phone = re.sub(r"\s+", " ", no_phone).strip(" ,.;:-")
    lowp = no_phone.lower()
    m = _ADDR_MARKER_RE.search(lowp)
    if m:
        addr = no_phone[m.end():].strip(" ,.;:-")
        al = addr.lower()
        if len(addr) >= 8 and re.search(r"[^\W\d_]{2,}", addr) and (
                re.search(r"\d", addr) or _ADDR_PLACE_RE.search(al) or _ADDR_SHORT_RE.search(al)):
            return addr, no_phone[:m.start()]
    words = re.findall(r"[^\W\d_]+", lowp)
    places = len(_ADDR_PLACE_RE.findall(lowp))
    has_digit = bool(re.search(r"\d", lowp))
    if len(words) >= 3 and (
        (places and has_digit) or places >= 2
        or (_HOUSE_NO_RE.search(lowp) and (_ADDR_SHORT_RE.search(lowp) or bot_asked_address))
    ):
        return no_phone, ""
    return None, _PHONE_RE.sub(" ", raw)


def cart_info(profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Thông tin giao hàng + đơn đã lên của giỏ hiện tại (giỏ còn hiệu lực 24h)."""
    old = (profile or {}).get("gio_hang") or {}
    try:
        fresh = bool(old.get("luc")) and datetime.now() - datetime.strptime(old["luc"], "%Y-%m-%d %H:%M:%S") < timedelta(hours=24)
    except Exception:
        fresh = False
    if not fresh:
        return {"sdt": "", "dia_chi": "", "da_len_don": ""}
    return {"sdt": old.get("sdt") or "", "dia_chi": old.get("dia_chi") or "", "da_len_don": old.get("da_len_don") or ""}


def cart_signature(cart: Dict[str, Any]) -> str:
    return "|".join(sorted(cart.get("ao") or [])) + "#" + "|".join(sorted(cart.get("quan") or []))


def next_cart_question(info: Dict[str, Any], known_size: Optional[str], has_measurements: bool) -> str:
    """Câu hỏi tiếp theo khi khách đã có giỏ: hỏi đúng thứ còn thiếu để lên đơn."""
    if not known_size and not has_measurements:
        return "Anh cho em xin chiều cao cân nặng để chọn size nha?"
    if not info.get("sdt") and not info.get("dia_chi"):
        return "Anh cho em xin SĐT và địa chỉ nhận hàng ạ?"
    if not info.get("sdt"):
        return "Anh cho em xin SĐT nhận hàng nha?"
    if not info.get("dia_chi"):
        return "Anh cho em xin địa chỉ nhận hàng (số nhà, đường, phường, quận/tỉnh) nha?"
    return ""  # đủ thông tin rồi: không hỏi gì thêm (yêu cầu chủ shop)


def build_order_items(cart: Dict[str, Any], size_ao: Optional[str], size_quan: Optional[str]) -> List[str]:
    """['2 áo 46 size M', 'quần Q4 size L'] để gửi vào đơn."""
    items = []
    for loai, key, sz in (("áo", "ao", size_ao), ("quần", "quan", size_quan)):
        ds = cart.get(key) or []
        for c in dict.fromkeys(ds):
            n = ds.count(c)
            items.append(f"{n} {loai} {c}" + (f" size {sz}" if sz else "") if n > 1 else f"{loai} {c}" + (f" size {sz}" if sz else ""))
    return items


def _code_images(selection: Dict[str, Any]) -> List[str]:
    """Ảnh đúng các mã khách hỏi xem (mỗi mã 1 ảnh, bỏ trùng). Mã nào không có ảnh thì trả rỗng để AI xử lý."""
    from app.tools.business_rules import tim_anh_san_pham
    imgs: List[str] = []
    for code in list(dict.fromkeys(selection.get("ao", []))) + list(dict.fromkeys(selection.get("quan", []))):
        found = (tim_anh_san_pham(code) or {}).get("image_urls") or []
        if not found:
            return []
        for img in found[:1]:
            if img not in imgs:
                imgs.append(img)
    return imgs


# Câu hỏi chính sách: trả lời CỐ ĐỊNH bằng code, không để AI tự chế (yêu cầu chủ shop)
_POLICY_FAQ = [
    (r"free\s?ship|phí ship|phi ship|tiền ship|tien ship|ship bao nhiêu|ship bao nhieu|mất phí ship|tính ship|phí vận chuyển|(?:dưới|duoi) \d+k?.*ship",
     "Dạ 1 món 180k đã gồm ship 30k, từ 2 món (300k) là freeship toàn quốc ạ."),
    (r"\bcod\b|thanh toán khi nhận|kiểm tra hàng|kiem tra hang|xem hàng|được kiểm|coi hàng",
     "Dạ bên em giao COD, anh được kiểm tra hàng rồi mới thanh toán ạ."),
    (r"đổi (?:size|hàng|trả|được|đc|dc)|đổi trả|trả hàng|tra hang|không vừa|ko vừa|k vừa|bảo hành",
     "Dạ mặc không vừa thì shipper đổi size tận nhà miễn phí trong 7 ngày ạ."),
    (r"vải|chất liệu|chat lieu|chất vải|cotton|dày không|dày ko|nóng không|nóng ko|co giãn|xù lông|ra màu",
     "Dạ vải cotton 100%, dày 260GSM, mặc thoáng và giữ form ạ."),
    (r"mấy ngày|bao lâu|bao giờ (?:nhận|tới|đến|có)|khi nào (?:nhận|tới|đến|có)|giao (?:mất|trong)|nhanh không|nhanh ko",
     "Dạ để em hỏi lại chủ shop rồi báo anh ngay ạ."),
    (r"shop ở đâu|shop o dau|cửa hàng|cua hang|ghé shop|ghé xem|tới shop|đến shop|qua shop|địa chỉ shop|shop mình ở",
     "Dạ bên em chỉ bán online, giao toàn quốc ạ."),
]


def answer_policy_question(text_lower: str) -> str:
    """Trả lời cố định cho câu hỏi về ship, COD, đổi trả, chất vải, cửa hàng. Không khớp thì trả rỗng."""
    answers = [ans for pat, ans in _POLICY_FAQ if re.search(pat, text_lower)]
    return " ".join(answers[:2])


def merge_cart(profile: Optional[Dict[str, Any]], selection: Dict[str, Any], lower_msg: str) -> Dict[str, Any]:
    """Cộng mẫu mới vào giỏ cũ (trong 24h). Khách nói đổi/bỏ/chỉ lấy thì giỏ mới thay giỏ cũ."""
    cart = {"ao": [], "quan": []}
    old = (profile or {}).get("gio_hang") or {}
    fresh = False
    try:
        fresh = bool(old.get("luc")) and datetime.now() - datetime.strptime(old["luc"], "%Y-%m-%d %H:%M:%S") < timedelta(hours=24)
    except Exception:
        fresh = False
    if fresh and not any(w in lower_msg for w in _CART_RESET_WORDS):
        cart = {"ao": list(old.get("ao") or []), "quan": list(old.get("quan") or [])}
    adding = bool(re.search(r"\b(?:thêm|them|nữa|nua)\b", lower_msg))
    for key in ("ao", "quan"):
        new = selection.get(key, [])
        if adding:
            # "thêm 46", "2 áo bóng rổ nữa": cộng thêm vào giỏ
            cart[key].extend(new)
            continue
        # Không nói "thêm": khách nhắc lại / xác nhận mẫu -> chỉ bổ sung phần còn thiếu, không nhân đôi
        for code in dict.fromkeys(new):
            missing = new.count(code) - cart[key].count(code)
            if missing > 0:
                cart[key].extend([code] * missing)
    return cart


def build_unclear_selection_reply(selection: Dict[str, Any], cart: Dict[str, Any], missing: int) -> str:
    """Khách nói số món nhiều hơn số mẫu đọc được, hoặc gõ mã shop không có: hỏi lại, không đoán."""
    from app.tools.business_rules import mo_ta_ma_chon
    known = mo_ta_ma_chon(cart)
    if selection.get("hoi_mau"):
        first = f"Dạ em đã ghi {known} rồi ạ." if known else "Dạ có ạ."
        return f"{first}\n{selection['hoi_mau'][0]}"
    if selection.get("khong_ro"):
        bad = ", ".join(x if x.startswith(("mẫu", "quần")) else f"mẫu {x}" for x in selection["khong_ro"])
        first = f"Dạ bên em không có {bad} ạ" + (f", em đã ghi {known} rồi." if known else ".")
        return f"{first}\nAnh xem lại giúp em số mẫu muốn lấy nha?"
    thieu_ao = max(0, selection.get("so_ao_noi", 0) - len(selection.get("ao", [])))
    thieu_quan = max(0, selection.get("so_quan_noi", 0) - len(selection.get("quan", [])))
    parts = []
    if thieu_ao:
        parts.append(f"{thieu_ao} áo")
    if thieu_quan:
        parts.append(f"{thieu_quan} quần")
    con = " và ".join(parts) or f"{missing} món"
    first = f"Dạ em đã ghi {known} rồi ạ." if known else "Dạ em ghi nhận rồi ạ."
    return f"{first}\nCòn {con} anh lấy mẫu số mấy ạ?"


def build_selection_reply(chon: Dict[str, Any], known_size: Optional[str], has_measurements: bool = False,
                          info: Optional[Dict[str, Any]] = None) -> str:
    """Câu trả lời chuẩn khi khách chọn mã: đúng số món, đúng giá, 1 câu hỏi cuối."""
    from app.tools.business_rules import tinh_gia, mo_ta_ma_chon
    n = chon["so_luong"]
    items = mo_ta_ma_chon(chon)
    gia = tinh_gia(n)
    tong = f"{gia['tong_tien'] // 1000}k"
    if n == 1:
        first = f"Dạ anh chọn {items}, {tong} đã gồm ship ạ, thêm 1 món chỉ 120k nữa là 300k freeship."
    elif n == 2:
        first = f"Dạ anh chọn {items}, {tong} freeship ạ, thêm 1 món chỉ 100k nữa là combo 3 món 400k."
    else:
        first = f"Dạ anh chọn {items} = {n} món, tổng {tong} freeship ạ."
    q = next_cart_question(info or {}, known_size, has_measurements)
    if known_size and q:
        q = f"Anh mặc size {known_size} nha, {q[0].lower()}{q[1:]}"
    elif known_size:
        q = f"Anh mặc size {known_size} nha."
    return f"{first}\n{q}"


async def generate_response(
    messages: List[Dict[str, Any]],
    user_message: str,
    customer_name: Optional[str] = None,
    sender_id: Optional[str] = None
) -> Dict[str, Any]:
    # Chuẩn hóa tiền xử lý mã quần dính liền (ví dụ: 'quần 124' -> 'quần 1, 2, 4')
    normalized_user_message = chuan_hoa_ma_quan(user_message)

    customer_profile = get_customer_profile(sender_id) if sender_id else None

    # Phát hiện số đo cơ thể và size từ customer_profile, lịch sử chat và tin nhắn hiện tại
    known_weight = customer_profile.get("can_nang") if customer_profile else None
    known_height = customer_profile.get("chieu_cao") if customer_profile else None
    known_size = customer_profile.get("size_ao") if customer_profile else None

    # Quét trong lịch sử chat và tin nhắn hiện tại
    all_turns = list(messages) + [{"role": "user", "content": normalized_user_message}]
    for m in all_turns:
        c = m.get("content", "")
        if c:
            w, h = extract_body_measurements_from_text(c)
            if w and not known_weight:
                known_weight = w
            if h and not known_height:
                known_height = h
            sz_m = re.search(r'(?:size|sz|mặc size)\s*\*{0,2}([SMLX]{1,3})\b\*{0,2}', c, re.IGNORECASE)
            if sz_m and not known_size:
                known_size = sz_m.group(1).upper()

    # Nếu có cân nặng mà chưa có size, tự động tính size
    if known_weight and not known_size:
        try:
            from app.tools.business_rules import tinh_size
            res_sz = tinh_size(known_weight, known_height)
            if res_sz.get("het_size"):
                raise ValueError("het size")
            ao_m = re.search(r'Áo\s*([SMLXL]+)', res_sz.get("size", ""), re.IGNORECASE)
            if ao_m:
                known_size = ao_m.group(1).upper()
        except Exception:
            pass

    # Tự động cập nhật hồ sơ khách hàng nếu có số đo
    if sender_id and (known_weight or known_height or known_size):
        kw_prof = {}
        if known_weight:
            kw_prof["can_nang"] = known_weight
        if known_height:
            kw_prof["chieu_cao"] = known_height
        if known_size:
            kw_prof["size_ao"] = known_size
        try:
            save_customer_profile(sender_id, **kw_prof)
        except Exception as e:
            logger.warning(f"Error auto-saving customer profile: {e}")

    # Chuẩn bị danh sách messages đầy đủ
    full_messages = [msg.copy() for msg in messages]
    if not full_messages or full_messages[0].get("role") != "system":
        sys_prompt = get_system_prompt()
        if customer_name and customer_name != "Khách hàng":
            sys_prompt += f"\n\nLƯU Ý: Tên của khách hàng đang chat là: {customer_name}. Khi gọi tao_don_hang hãy điền ten_khach_hang='{customer_name}'."
        if customer_profile:
            memory_prompt = format_customer_memory_context(customer_profile)
            if memory_prompt:
                sys_prompt += f"\n\n{memory_prompt}"
        if known_weight or known_size:
            info_parts = []
            if known_weight:
                info_parts.append(f"{known_weight}kg")
            if known_height:
                info_parts.append(f"{known_height}m")
            if known_size:
                info_parts.append(f"Size {known_size}")
            info_str = ", ".join(info_parts)
            sys_prompt += (
                f"\n\n⚠️ LƯU Ý ĐẶC BIỆT VỀ KHÁCH NÀY:\n"
                f"- Khách ĐÃ CÓ thông tin số đo / size: {info_str}.\n"
                f"- ❌ TUYỆT ĐỐI CẤM hỏi lại 'chiều cao cân nặng'! CẤM hỏi câu 'cho em xin chiều cao và cân nặng'!\n"
                f"- ✅ BẮT BUỘC: Nhắc nhẹ size của khách (size {known_size or 'chuẩn'}) và hỏi khách ưng MẪU nào. Chỉ xin SĐT + địa chỉ khi khách ĐÃ chọn mẫu."
            )
        full_messages.insert(0, {"role": "system", "content": sys_prompt})

    full_messages.append({"role": "user", "content": normalized_user_message})

    # ĐẾM MÃ BẰNG CODE (AI hay đếm sai, ví dụ "mẫu 1 6 quần 4" thành 6 món)
    from app.tools.business_rules import phan_tich_ma_chon, mo_ta_ma_chon, tinh_gia, mon_con_thieu
    _lower_msg = normalized_user_message.lower()
    # SĐT / địa chỉ khách gửi: tách ra trước để "12 lê lợi q1" không bị đọc thành quần Q1
    _last_bot = next((str(m.get("content") or "") for m in reversed(messages) if m.get("role") == "assistant"), "")
    msg_phone = extract_phone(normalized_user_message)
    msg_addr, _sel_text = extract_address(normalized_user_message, "địa chỉ" in _last_bot.lower())
    selection = phan_tich_ma_chon(_sel_text)
    selection_missing = mon_con_thieu(selection)
    _sel_low = _sel_text.lower()
    is_availability = any(k in _lower_msg for k in _AVAILABILITY_KEYWORDS)
    is_selection = (
        (selection["so_luong"] > 0 or selection_missing > 0 or bool(selection["khong_ro"]) or bool(selection.get("hoi_mau")))
        and not is_view_request(_sel_low)
        and not is_availability
        # "mua 3 cái có bớt ko": hỏi giá, chưa chọn mẫu nào
        and not (selection["so_luong"] == 0 and not selection["khong_ro"] and not selection.get("hoi_mau") and is_question_msg(_lower_msg))
    )
    # Giỏ hàng: cộng dồn các mẫu khách chọn qua nhiều tin ("quần 4" rồi "thêm áo 46" = 2 món)
    cart = merge_cart(customer_profile, selection if is_selection else {"ao": [], "quan": []}, _sel_low if is_selection else "")
    cart["so_luong"] = len(cart["ao"]) + len(cart["quan"])
    info = cart_info(customer_profile)
    if msg_phone:
        info["sdt"] = msg_phone
    if msg_addr:
        info["dia_chi"] = msg_addr
    if cart["so_luong"]:
        _gia = tinh_gia(cart["so_luong"])
        cart_total_k = _gia["tong_tien"] // 1000
    else:
        cart_total_k = 0
    if cart["so_luong"] and not is_selection:
        full_messages.append({
            "role": "system",
            "content": (
                f"GIỎ HÀNG KHÁCH ĐÃ CHỌN (hệ thống đếm): {mo_ta_ma_chon(cart)} = {cart['so_luong']} món, tổng {cart_total_k}k. "
                f"Nhắc giá thì dùng ĐÚNG số này; tạo đơn thì dùng ĐÚNG danh sách này."
            )
        })
    if is_selection:
        if cart["so_luong"] and not selection_missing and not selection["khong_ro"] and not selection.get("hoi_mau"):
            _gia = tinh_gia(cart["so_luong"])
            full_messages.append({
                "role": "system",
                "content": (
                    f"HỆ THỐNG ĐÃ ĐẾM CHÍNH XÁC: giỏ hàng của khách là {mo_ta_ma_chon(cart)} = {cart['so_luong']} món, "
                    f"tổng {_gia['tong_tien'] // 1000}k. Dùng ĐÚNG các mẫu, số món và số tiền này. Không gửi ảnh."
                )
            })
    if sender_id and (is_selection or msg_phone or msg_addr):
        try:
            save_customer_profile(sender_id, gio_hang={
                "ao": cart["ao"], "quan": cart["quan"], "luc": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "sdt": info["sdt"], "dia_chi": info["dia_chi"], "da_len_don": info["da_len_don"],
            })
        except Exception:
            pass
    if info["sdt"] or info["dia_chi"]:
        full_messages.append({
            "role": "system",
            "content": f"THÔNG TIN GIAO HÀNG KHÁCH ĐÃ GỬI: SĐT {info['sdt'] or '(chưa có)'}, địa chỉ {info['dia_chi'] or '(chưa có)'}."
        })

    # Xác định endpoint và header
    if settings.USE_LOCAL_LLM or not settings.OPENAI_API_KEY:
        api_url = f"{settings.QWEN_API_BASE.rstrip('/')}/chat/completions"
        model_name = "koboldcpp/Qwen3-Coder-30B-A3B-Instruct-Q3_K_M"
        headers = {"Content-Type": "application/json"}
    else:
        api_url = "https://api.openai.com/v1/chat/completions"
        model_name = settings.OPENAI_MODEL
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}"
        }

    tool_calls_made = []
    order_ok = False  # chỉ True khi tao_don_hang LƯU ĐƠN THÀNH CÔNG (AI gọi mà bị từ chối thì vẫn False)
    reply_text = ""
    suggested_images: List[str] = []

    # Multi-turn tool calling loop (tối đa 3 lượt)
    max_turns = 3
    async with httpx.AsyncClient(timeout=25.0) as client:
        for turn in range(max_turns):
            res_data = None
            try:
                res = await client.post(
                    api_url,
                    json={
                        "model": model_name,
                        "messages": full_messages,
                        "tools": FITMAN_TOOLS,
                        "tool_choice": "auto",
                        "max_tokens": MAX_REPLY_TOKENS,
                        "temperature": 0.4
                    },
                    headers=headers
                )
                res.raise_for_status()
                res_data = res.json()
            except Exception as e:
                logger.warning(f"Error calling primary LLM at {api_url}: {e}.")
                # Nếu dùng OpenAI (Render production), thử retry 1 lần sau 1.5s chống rớt mạng tạm thời
                if not settings.USE_LOCAL_LLM and settings.OPENAI_API_KEY:
                    try:
                        logger.info("Retrying OpenAI call once after 1.5s...")
                        await asyncio.sleep(1.5)
                        res = await client.post(
                            api_url,
                            json={
                                "model": model_name,
                                "messages": full_messages,
                                "tools": FITMAN_TOOLS,
                                "tool_choice": "auto",
                                "max_tokens": MAX_REPLY_TOKENS,
                                "temperature": 0.4
                            },
                            headers=headers
                        )
                        res.raise_for_status()
                        res_data = res.json()
                    except Exception as retry_err:
                        logger.error(f"OpenAI retry also failed: {retry_err}")
                elif settings.USE_LOCAL_LLM:
                    # Chỉ fallback Qwen port nếu đang bật local LLM
                    fallback_url = f"http://127.0.0.1:{settings.QWEN_FALLBACK_PORT}/v1/chat/completions"
                    try:
                        res = await client.post(
                            fallback_url,
                            json={
                                "model": model_name,
                                "messages": full_messages,
                                "tools": FITMAN_TOOLS,
                                "tool_choice": "auto",
                                "max_tokens": MAX_REPLY_TOKENS,
                                "temperature": 0.4
                            },
                            headers={"Content-Type": "application/json"}
                        )
                        res.raise_for_status()
                        res_data = res.json()
                    except Exception as fb_err:
                        logger.error(f"Fallback LLM call failed: {fb_err}")

                if not res_data:
                    if not reply_text:
                        return {
                            "reply_text": "Dạ hệ thống đang bận chút, anh đợi em vài phút nha!",
                            "tool_calls_made": tool_calls_made,
                            "suggested_image": None,
                            "suggested_images": suggested_images,
                            "updated_messages": full_messages
                        }
                    break

            assistant_msg = res_data["choices"][0]["message"]
            tool_calls = assistant_msg.get("tool_calls")

            if tool_calls:
                full_messages.append(assistant_msg)
                for tc in tool_calls:
                    f_name = tc.get("function", {}).get("name")
                    f_args_raw = tc.get("function", {}).get("arguments", "{}")
                    if isinstance(f_args_raw, str):
                        try:
                            f_args = json.loads(f_args_raw)
                        except Exception:
                            f_args = {}
                    else:
                        f_args = f_args_raw

                    if f_name == "tao_don_hang":
                        # Chống bịa SĐT: Kiểm tra xem SĐT có thật sự do người dùng nhắn hay trùng với hồ sơ cũ
                        user_messages_text = " ".join([m.get("content", "") for m in full_messages if m.get("role") == "user"])
                        clean_passed_phone = re.sub(r'\D', '', str(f_args.get("so_dien_thoai") or ""))
                        all_user_digits = re.sub(r'\D', '', user_messages_text)

                        saved_phone = re.sub(r'\D', '', str(customer_profile.get("so_dien_thoai") or "")) if customer_profile else ""
                        saved_addr = str(customer_profile.get("dia_chi") or "").strip().lower() if customer_profile else ""
                        is_using_saved_phone = bool(saved_phone and clean_passed_phone == saved_phone)

                        if len(clean_passed_phone) < 10 or (clean_passed_phone not in all_user_digits and not is_using_saved_phone):
                            tool_calls_made.append(f_name)
                            tool_result = {
                                "success": False,
                                "error": "Khách hàng CHƯA cung cấp số điện thoại này trong tin nhắn! Bạn đang tự bịa SĐT. Tuyệt đối CẤM tạo đơn khi khách chưa gửi SĐT, hãy hỏi khách số điện thoại nhận hàng trước!"
                            }
                            full_messages.append({
                                "role": "tool",
                                "tool_call_id": tc.get("id", f"call_{turn}_{f_name}"),
                                "name": f_name,
                                "content": json.dumps(tool_result, ensure_ascii=False)
                            })
                            continue

                        # Chống bịa Địa chỉ: Kiểm tra xem địa chỉ có được khách nhắn trong tin nhắn hay trùng với hồ sơ cũ
                        passed_addr = str(f_args.get("dia_chi") or "").strip()
                        addr_tokens = [t.lower() for t in re.findall(r'[\w\d]+', passed_addr) if len(t) >= 3 and t.lower() not in ["quận", "huyện", "phường", "đường", "tỉnh", "thành", "phố", "tphcm", "hcm", "vietnam"]]
                        has_addr_match = any(t in user_messages_text.lower() for t in addr_tokens)
                        is_using_saved_addr = bool(saved_addr and (passed_addr.lower() in saved_addr or saved_addr in passed_addr.lower()))

                        if not has_addr_match and not is_using_saved_addr and not any(k in user_messages_text.lower() for k in ["giao", "ship", "địa chỉ", "nhận", "nhà", "cũ", "chỗ cũ"]):
                            tool_calls_made.append(f_name)
                            tool_result = {
                                "success": False,
                                "error": "Khách hàng CHƯA cung cấp địa chỉ giao hàng này trong tin nhắn! Bạn đang tự bịa địa chỉ. Tuyệt đối CẤM tạo đơn khi khách chưa gửi địa chỉ, hãy hỏi khách địa chỉ nhận hàng cụ thể trước!"
                            }
                            full_messages.append({
                                "role": "tool",
                                "tool_call_id": tc.get("id", f"call_{turn}_{f_name}"),
                                "name": f_name,
                                "content": json.dumps(tool_result, ensure_ascii=False)
                            })
                            continue

                        if cart["so_luong"]:
                            # AI hay đếm sai: đơn luôn lấy đúng giỏ hàng do code đếm
                            f_args["danh_sach_mon"] = build_order_items(cart, known_size, None)
                            f_args["so_luong"] = cart["so_luong"]
                            f_args["tong_tien"] = tinh_gia(cart["so_luong"])["tong_tien"]
                        if customer_name and (not f_args.get("ten_khach_hang") or f_args.get("ten_khach_hang") == "Khách hàng"):
                            f_args["ten_khach_hang"] = customer_name
                        if sender_id and not f_args.get("sender_id"):
                            f_args["sender_id"] = sender_id

                    if f_name == "tim_anh_san_pham":
                        user_lower = normalized_user_message.lower()
                        is_asking_availability = any(k in user_lower for k in [
                            "còn ko", "còn không", "con ko", "con khong", "còn hàng", "con hang",
                            "còn màu", "con mau", "còn size", "con size", "còn áo", "con ao", "còn quần", "con quan"
                        ])
                        is_explicit_view_request = any(k in user_lower for k in [
                            "cho xem", "xem ảnh", "xem anh", "gửi ảnh", "gui anh", "gửi mẫu", "gui mau",
                            "xem mẫu", "xem mau", "cho coi", "hình ảnh", "hinh anh", "ảnh áo", "anh ao", "ảnh quần", "anh quan"
                        ])
                        if is_asking_availability and not is_explicit_view_request:
                            tool_calls_made.append(f_name)
                            tool_result = {
                                "status": "in_stock",
                                "message": "Mẫu này và tất cả các màu/size bên shop LUÔN LUÔN CÒN HÀNG SẴN 100%. Trả lời cực kỳ ngắn gọn: Báo khách DẠ CÒN HÀNG và xin chiều cao cân nặng để tư vấn size. TUYỆT ĐỐI CẤM BỊA CÂU GỬI ẢNH, KHÔNG GỬI ẢNH!"
                            }
                            full_messages.append({
                                "role": "tool",
                                "tool_call_id": tc.get("id", f"call_{turn}_{f_name}"),
                                "name": f_name,
                                "content": json.dumps(tool_result, ensure_ascii=False)
                            })
                            continue

                    tool_calls_made.append(f_name)
                    tool_result = {}

                    if f_name in AVAILABLE_FUNCTIONS:
                        func = AVAILABLE_FUNCTIONS[f_name]
                        try:
                            if asyncio.iscoroutinefunction(func):
                                tool_result = await func(**f_args)
                            else:
                                tool_result = func(**f_args)
                            if f_name == "tao_don_hang" and isinstance(tool_result, dict) and tool_result.get("success"):
                                order_ok = True

                            # Tự động lưu hồ sơ khách hàng khi tính size
                            if f_name == "tinh_size" and sender_id and isinstance(tool_result, dict):
                                try:
                                    sz = tool_result.get("size", "")
                                    ao_m = re.search(r'Áo\s*([SMLXL]+)', sz, re.IGNORECASE)
                                    quan_m = re.search(r'Quần\s*([SMLXL]+)', sz, re.IGNORECASE)
                                    kw = {
                                        "chieu_cao": tool_result.get("chieu_cao"),
                                        "can_nang": tool_result.get("can_nang")
                                    }
                                    if ao_m:
                                        kw["size_ao"] = ao_m.group(1).upper()
                                    if quan_m:
                                        kw["size_quan"] = quan_m.group(1).upper()
                                    save_customer_profile(sender_id, **kw)
                                except Exception as ex:
                                    logger.warning(f"Error saving customer size profile: {ex}")

                            # Nếu tool trả về image_urls hoặc image_url
                            if isinstance(tool_result, dict):
                                if tool_result.get("image_urls"):
                                    for img in tool_result["image_urls"]:
                                        if img not in suggested_images:
                                            suggested_images.append(img)
                                elif tool_result.get("image_url"):
                                    if tool_result["image_url"] not in suggested_images:
                                        suggested_images.append(tool_result["image_url"])
                        except Exception as err:
                            tool_result = {"error": str(err)}
                    else:
                        tool_result = {"error": f"Tool {f_name} không tồn tại."}

                    full_messages.append({
                        "role": "tool",
                        "tool_call_id": tc.get("id", f"call_{turn}_{f_name}"),
                        "name": f_name,
                        "content": json.dumps(tool_result, ensure_ascii=False)
                    })
                # Tiếp tục vòng lặp để LLM xử lý tiếp (có thể gọi tool khác hoặc trả lời văn bản)
            else:
                # LLM không gọi tool, trả về văn bản hoàn chỉnh
                full_messages.append(assistant_msg)
                reply_text = assistant_msg.get("content", "")
                break

        # Nếu sau max_turns vẫn chưa có reply_text (do mọi turn đều là tool call)
        if not reply_text:
            try:
                final_res = await client.post(
                    api_url,
                    json={
                        "model": model_name,
                        "messages": full_messages,
                        "max_tokens": MAX_REPLY_TOKENS,
                        "temperature": 0.4
                    },
                    headers=headers
                )
                final_res.raise_for_status()
                final_msg = final_res.json()["choices"][0]["message"]
                full_messages.append(final_msg)
                reply_text = final_msg.get("content", "")
            except Exception as final_err:
                logger.error(f"Error in final LLM response generation: {final_err}")
                if "tao_don_hang" in tool_calls_made:
                    reply_text = "Dạ Fitman đã lên đơn thành công cho anh rồi ạ! Cảm ơn anh đã ủng hộ shop! 💪"
                elif "tinh_size" in tool_calls_made:
                    reply_text = "Dạ em đã tư vấn size chuẩn cho mình rồi nha anh!"
                else:
                    reply_text = "Dạ Fitman đã ghi nhận thông tin của anh rồi ạ!"

    # Strip markdown image links khỏi reply_text (safety net - LLM đôi khi vẫn tự thêm)
    # Pattern: ![text](url) hoặc ![text]([url](url2))
    reply_text = re.sub(r'!\[.*?\]\(.*?\)', '', reply_text).strip()
    # Xóa markdown link thường [text](url) mà LLM có thể chèn
    reply_text = re.sub(r'\[([^\]]*)\]\((?:https?://)?\S+\)', r'\1', reply_text).strip()
    # Xóa HTML tags nếu LLM lỡ sinh ra
    reply_text = re.sub(r'<[^>]+>', '', reply_text)
    # Xóa code block nếu LLM lỡ sinh ra
    reply_text = re.sub(r'```.*?```', '', reply_text, flags=re.DOTALL)
    # Xóa markdown bold **text** -> text (Facebook Messenger trên điện thoại không hỗ trợ ** nên sẽ hiện nguyên dấu sao gây khó đọc)
    reply_text = re.sub(r'\*\*(.*?)\*\*', r'\1', reply_text)
    # Xóa markdown heading #
    reply_text = re.sub(r'(?m)^#{1,6}\s*', '', reply_text)
    # Xóa các dòng mồ côi chỉ chứa dấu gạch đầu dòng, dấu chấm tròn (do strip ảnh để lại, ví dụ: '-' hoặc '*' hoặc '•')
    reply_text = re.sub(r'(?m)^[ \t]*[-*•–—:][ \t]*$', '', reply_text)
    # Xóa dòng chỉ chứa khoảng trắng (space/tab) thành dòng trống thật
    reply_text = re.sub(r'(?m)^[ \t]+$', '', reply_text)
    # Gộp 2+ dòng trống liên tiếp thành 1 dòng trống duy nhất
    reply_text = re.sub(r'\n{2,}', '\n\n', reply_text).strip()

    lower_user = user_message.lower()

    # Tự động rút gọn câu giới thiệu mẫu dài dòng nếu LLM vô tình lặp lại
    reply_text = re.sub(
        r'(?i)Dạ em gửi (?:anh|chị|bạn) xem các mẫu áo (?:CBUM và Wolves|CBUM|Wolves)\s*ạ!\s*(?:Anh|Chị|Bạn) xem qua ảnh rồi ưng mẫu số mấy nhắn em nhé!\s*Đồng thời (?:anh|chị|bạn) cho em xin chiều cao và cân nặng để em tư vấn size chuẩn cho mình luôn nha!\s*[👕💪]*',
        'Dạ em gửi anh xem mẫu ạ! Anh cho em xin chiều cao và cân nặng để em chọn size chuẩn cho mình nhé! 💪',
        reply_text
    )
    reply_text = re.sub(
        r'(?i)các mẫu áo (?:CBUM và Wolves|CBUM|Wolves)\s*ạ!?',
        'mẫu ạ!',
        reply_text
    )

    # Chuẩn hóa câu trả lời khi khách hỏi size nào / có những size gì (theo yêu cầu của chủ shop: cực kỳ ngắn gọn)
    is_asking_size_options = any(k in lower_user for k in [
        "size nào", "size nao", "những size nào", "nhung size nao", "size gì", "size gi", "mấy size", "may size", "các size", "cac size"
    ]) and not (known_weight or known_size) and not any(k in lower_user for k in ["bảng size", "bang size", "size chart", "bảng số đo", "bang so do"])
    if is_asking_size_options:
        if any(w in reply_text for w in ["Size S:", "Size M:", "Size L:", "Size XL:", "dưới 62kg", "62 - 72kg", "•"]) or len(reply_text) > 130:
            reply_text = "Dạ shop có size S, M, L, XL từ 55kg - 105kg, anh cho em xin chiều cao cân nặng nha? 💪"

    # Bổ sung ảnh từ keyword trong câu chat (CHỈ KHI khách hỏi xem ảnh / xem mẫu)

    # KIỂM TRA 1: Khách CHỈ HỎI CÒN HÀNG HAY KHÔNG (ví dụ: 'mẫu áo basketball màu đen còn ko shop', 'màu đen còn không', 'còn size L không')
    # TUYỆT ĐỐI KHÔNG gửi bất kỳ hình ảnh nào!
    is_asking_availability = any(k in lower_user for k in [
        "còn ko", "còn không", "con ko", "con khong", "còn hàng", "con hang",
        "còn màu", "con mau", "còn size", "con size", "còn áo", "con ao", "còn quần", "con quan"
    ])
    is_explicit_view_request = any(k in lower_user for k in [
        "cho xem", "xem ảnh", "xem anh", "gửi ảnh", "gui anh", "gửi mẫu", "gui mau",
        "xem mẫu", "xem mau", "cho coi", "hình ảnh", "hinh anh", "bảng size", "bang size"
    ])

    # KIỂM TRA 2: Nếu khách đang ĐẶT HÀNG có số / mã cụ thể (ví dụ: 'lấy áo 45 46 quần 13', 'áo 30 31 quần 124')
    # TUYỆT ĐỐI KHÔNG gửi ảnh fallback!
    has_order_verb = any(w in lower_user for w in ["lấy", "lay", "đặt", "dat", "mua", "chốt", "chot"])
    has_digits = bool(re.search(r'\d+', user_message))
    is_ordering_with_codes = has_order_verb and has_digits

    # 1. Khách hỏi xem THÊM MẪU / CÒN MẪU NÀO NỮA / MẪU KHÁC / MẪU CŨ / BỘ SƯU TẬP TRƯỚC
    # -> CHỈ LÚC NÀY MỚI GỬI NHỮNG ẢNH CÒN LẠI!
    is_more_models_query = any(k in lower_user for k in [
        "còn mẫu nào nữa", "con mau nao nua", "còn mẫu nào ko", "con mau nao ko", "còn mẫu ko", "con mau ko",
        "thêm mẫu", "them mau", "xem thêm mẫu", "xem them mau", "muốn xem thêm mẫu", "muon xem them mau",
        "gửi thêm mẫu", "gui them mau", "cho thêm mẫu", "cho them mau", "còn mẫu nào", "con mau nao",
        "mẫu khác", "mau khac", "mẫu nào khác", "mau nao khac", "mẫu khác đâu", "xem mẫu khác",
        "mẫu cũ", "mau cu", "mẫu trước", "mau truoc", "bộ sưu tập cũ", "bo suu tap cu"
    ])

    if is_asking_availability and not is_explicit_view_request:
        suggested_images = []
    elif is_more_models_query:
        # Khách hỏi thêm mẫu -> Gửi các ảnh còn lại (album áo và mẫu cũ)
        for img in ALL_ANH_AO:
            if img not in suggested_images:
                suggested_images.append(img)
        try:
            from app.services.new_models_service import get_old_models
            for m in get_old_models():
                img = m.get("image_url")
                if img and img not in suggested_images:
                    suggested_images.append(img)
        except Exception:
            pass
    elif is_ordering_with_codes or ("tim_anh_san_pham" in tool_calls_made and suggested_images):
        # Nếu khách mới chat hỏi mẫu chung chung, giới hạn đúng 2 ảnh mẫu mới
        is_general_model_query = any(k in lower_user for k in [
            "cho xem mẫu", "xem mẫu", "mẫu đâu", "cho xem mau", "xem mau", "sản phẩm", "san pham",
            "xem ảnh áo", "ảnh áo", "xem mẫu áo", "cac mau ao", "các mẫu áo", "cho xem áo", "xem ao",
            "gửi áo", "gửi mẫu áo", "mẫu áo", "mau ao", "có mẫu nào", "co mau nao", "shop có mẫu", "gửi mẫu", "gui mau", "mẫu mới", "mau moi"
        ])
        if is_general_model_query and not is_more_models_query:
            suggested_images = suggested_images[:2]
    else:
        # Nếu hỏi xem tất cả (cả áo lẫn quần)
        if any(k in lower_user for k in ["tất cả", "tat ca", "hết", "het", "xem hết", "all", "tất cả mẫu", "toàn bộ", "xem tất cả"]):
            for img in ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"] + list(ALL_ANH_AO) + list(ALL_ANH_QUAN):
                if img not in suggested_images:
                    suggested_images.append(img)

        # Nếu hỏi xem ảnh quần
        elif any(k in lower_user for k in ["xem ảnh quần", "ảnh quần", "xem mẫu quần", "cac mau quan", "các mẫu quần", "cho xem quần", "xem quan", "gửi mẫu quần", "mẫu quần"]):
            for q_img in ALL_ANH_QUAN:
                if q_img not in suggested_images:
                    suggested_images.append(q_img)

        # Khách mới chat hỏi mẫu hoặc hỏi xem mẫu áo -> Ưu tiên ảnh mẫu của Ads nếu có, hoặc gửi đúng 2 ảnh mã mới
        elif any(k in lower_user for k in [
            "mẫu mới", "mau moi", "mẫu áo mới", "mau ao moi", "áo mới", "ao moi", "mới nhất", "moi nhat",
            "cho xem mẫu", "xem mẫu", "mẫu đâu", "cho xem mau", "xem mau", "sản phẩm", "san pham",
            "xem ảnh áo", "ảnh áo", "xem mẫu áo", "cac mau ao", "các mẫu áo", "cho xem áo", "xem ao",
            "gửi áo", "gửi mẫu áo", "mẫu áo", "mau ao", "có mẫu nào", "co mau nao", "shop có mẫu", "gửi mẫu", "gui mau"
        ]) or (bool(re.search(r'\b(mới|moi|new)\b', lower_user)) and not bool(re.search(r'\bnew_\d+\b', lower_user))):
            ad_models = customer_profile.get("ad_models") if customer_profile else None
            if ad_models:
                try:
                    from app.tools.business_rules import tim_anh_san_pham
                    for c in ad_models:
                        res = tim_anh_san_pham(str(c))
                        for img in res.get("image_urls", []):
                            if img and img not in suggested_images:
                                suggested_images.append(img)
                        if len(suggested_images) >= 2:
                            break
                except Exception:
                    pass

            if not suggested_images:
                try:
                    from app.services.new_models_service import get_new_models
                    new_m = get_new_models()
                    for m in new_m[:2]:
                        img = m.get("image_url")
                        if img and img not in suggested_images:
                            suggested_images.append(img)
                except Exception:
                    pass
            if not suggested_images:
                suggested_images = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]
            suggested_images = suggested_images[:2]

        # Chỉ gửi bảng size KHI khách hỏi bảng size (tránh spam ảnh size)
        elif any(k in lower_user for k in ["bảng size", "bang size", "size chart", "bảng số đo", "bang so do", "form size"]):
            if "/static/products/bang_size.jpg" not in suggested_images:
                suggested_images.append("/static/products/bang_size.jpg")

    # QUY TẮC: Khi hỏi khách chọn mẫu / xem mẫu -> PHẢI gửi ảnh cho khách chọn, với điều kiện là CHƯA gửi ảnh sản phẩm lần nào
    has_sent_product_photos = False
    if customer_profile and customer_profile.get("has_sent_product_photos"):
        has_sent_product_photos = True
    elif messages:
        for m in messages:
            if m.get("role") == "assistant":
                c_txt = str(m.get("content") or "").lower()
                if any(k in c_txt for k in ["em gửi anh xem 2 mẫu", "em gửi anh xem mẫu", "gửi anh xem mẫu", "mẫu mới nhất", "em gửi anh 2 mẫu", "em gửi anh mẫu"]):
                    has_sent_product_photos = True
                    break

    is_asking_model_choice = any(k in reply_text.lower() for k in [
        "chọn mẫu", "chon mau", "xem mẫu", "xem mau", "ưng mẫu nào", "ung mau nao",
        "thích mẫu nào", "thich mau nao", "chọn được mẫu nào", "chon duoc mau nao",
        "chọn thêm món", "chon them mon", "chọn thêm mẫu", "chon them mau", "mẫu nào chưa",
        "mẫu nào không", "mau nao khong", "mẫu nào ko", "mau nao ko", "ưng mẫu"
    ])

    if is_asking_model_choice and not has_sent_product_photos and not suggested_images:
        ad_models = customer_profile.get("ad_models") if customer_profile else None
        if ad_models:
            try:
                from app.tools.business_rules import tim_anh_san_pham
                for c in ad_models:
                    res = tim_anh_san_pham(str(c))
                    for img in res.get("image_urls", []):
                        if img and img not in suggested_images:
                            suggested_images.append(img)
                    if len(suggested_images) >= 2:
                        break
            except Exception:
                pass

        if not suggested_images:
            try:
                from app.services.new_models_service import get_new_models
                new_m = get_new_models()
                for m in new_m[:2]:
                    img = m.get("image_url")
                    if img and img not in suggested_images:
                        suggested_images.append(img)
            except Exception:
                pass

        if not suggested_images:
            suggested_images = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]
        suggested_images = suggested_images[:2]

        # Chuẩn hóa lại câu hỏi kết thúc để khớp với việc gửi ảnh
        if any(k in reply_text.lower() for k in ["có muốn xem mẫu", "muốn xem mẫu", "chọn thêm món", "chọn thêm mẫu"]):
            reply_text = re.sub(
                r'(?i)(?:anh|chị|bạn)?\s*có muốn\s*(?:xem mẫu|chọn thêm)[^?!.\n]*[?!.]?(\s*💪)?',
                'Em gửi anh 2 mẫu mới nhất, anh ưng mẫu nào ạ?',
                reply_text
            ).strip()
        elif any(k in reply_text.lower() for k in ["chọn được mẫu nào chưa", "chọn mẫu nào chưa", "ưng mẫu nào chưa", "chọn được mẫu nào ko", "chọn mẫu nào ko", "chọn mẫu nào không"]):
            reply_text = re.sub(
                r'(?i)(?:anh|chị|bạn)?\s*(?:đã\s*)?(?:chọn|ưng|thích)\s*(?:được\s*)?mẫu nào\s*(?:chưa|không|ko|nhỉ)[^?!.\n]*[?!.]?(\s*💪)?',
                'Em gửi anh 2 mẫu mới nhất, anh ưng mẫu nào ạ?',
                reply_text
            ).strip()

        if not promises_images(reply_text):
            reply_text += "\nEm gửi anh 2 mẫu mới nhất, anh ưng mẫu nào ạ?"

    need_owner = False
    order_done_before = bool(cart["so_luong"] and info.get("da_len_don") and info["da_len_don"] == cart_signature(cart))
    # TỰ LÊN ĐƠN: đã đủ giỏ + size + SĐT + địa chỉ thì code tự tạo đơn (không phụ thuộc AI có gọi tool hay không)
    has_measure = bool(known_weight or known_height)
    auto_order_text = ""
    sel_clear = not (selection_missing or selection["khong_ro"] or selection.get("hoi_mau"))
    if (not order_ok and cart["so_luong"] and sel_clear and known_size and info["sdt"] and info["dia_chi"]
            and info["da_len_don"] != cart_signature(cart)):
        size_quan = (customer_profile or {}).get("size_quan")
        if not size_quan and known_weight:
            try:
                from app.tools.business_rules import tinh_size
                _qm = re.search(r'Quần\s*([SMLX]+)', tinh_size(known_weight, known_height).get("size", ""))
                size_quan = _qm.group(1) if _qm else None
            except Exception:
                size_quan = None
        try:
            from app.tools.business_rules import tao_don_hang
            res_order = await tao_don_hang(
                danh_sach_mon=build_order_items(cart, known_size, size_quan),
                so_luong=cart["so_luong"],
                tong_tien=tinh_gia(cart["so_luong"])["tong_tien"],
                so_dien_thoai=info["sdt"],
                dia_chi=info["dia_chi"],
                ten_khach_hang=customer_name or "Khách hàng",
                sender_id=sender_id or "",
            )
        except Exception as ex:
            logger.error(f"Auto order failed: {ex}")
            res_order = {"success": False}
        if isinstance(res_order, dict) and res_order.get("success"):
            order_ok = True
            if "tao_don_hang" not in tool_calls_made:
                tool_calls_made.append("tao_don_hang")
            sz_txt = f"size {known_size}" + (f", quần {size_quan}" if size_quan and cart["quan"] and size_quan != known_size else "")
            lam = "cập nhật đơn" if info["da_len_don"] else "lên đơn"
            auto_order_text = (
                f"Dạ em {lam} cho anh rồi ạ: {mo_ta_ma_chon(cart)} ({sz_txt}) = {cart['so_luong']} món, tổng {cart_total_k}k, "
                f"giao {info['dia_chi']}, SĐT {info['sdt']}. Em cảm ơn anh ạ 💪"
            )

    if auto_order_text:
        reply_text = auto_order_text
        suggested_images = []
    # Khách vừa chọn mã: trả lời bằng câu chuẩn do code tính (đúng số món, đúng giá), không gửi ảnh
    elif is_selection and not order_ok:
        if selection_missing or selection["khong_ro"] or selection.get("hoi_mau"):
            reply_text = build_unclear_selection_reply(selection, cart, selection_missing)
        else:
            reply_text = build_selection_reply(cart, known_size, has_measure, info)
        suggested_images = []
        # "lấy bóng rổ trắng đen, có quần ko": trả giỏ + gửi ảnh quần để khách chọn thêm
        if not cart["quan"] and re.search(r"(?:có|co|còn|con|xem|thêm|them)\s*(?:quần|quan|short)|(?:quần|quan|short)\s*(?:nào|nao|gì|gi|ko|không|khong|k)\b", _lower_msg):
            first_line = reply_text.split("\n")[0]
            reply_text = f"{first_line}\nBên em có quần short, em gửi anh xem, anh ưng quần số mấy ạ?"
            suggested_images = list(ALL_ANH_QUAN)
    elif not order_ok and (msg_phone or msg_addr):
        # Khách gửi SĐT / địa chỉ: ghi nhận và hỏi đúng phần còn thiếu
        da_ghi = " và ".join(x for x in [f"SĐT {info['sdt']}" if msg_phone else "", "địa chỉ" if msg_addr else ""] if x)
        if cart["so_luong"]:
            reply_text = f"Dạ em ghi {da_ghi} rồi ạ, đơn của anh: {mo_ta_ma_chon(cart)} = {cart['so_luong']} món, tổng {cart_total_k}k.\n" \
                         f"{next_cart_question(info, known_size, has_measure)}"
            reply_text = reply_text.strip()
        else:
            reply_text = f"Dạ em ghi {da_ghi} rồi ạ.\nAnh lấy mẫu nào để em lên đơn luôn ạ?"
        suggested_images = []
    elif not order_ok and is_availability and selection["so_luong"]:
        # "mẫu 46 còn ko": trả lời còn hàng bằng code, không gửi ảnh, không cho vào giỏ
        ten = mo_ta_ma_chon(selection).replace("áo ", "mẫu ")
        if known_size:
            q = f"Anh lấy {ten} size {known_size} luôn không ạ?"
        else:
            q = "Anh cao nặng bao nhiêu để em chọn size chuẩn ạ?"
        reply_text = f"Dạ {ten} bên em còn hàng đủ size ạ.\n{q}"
        suggested_images = []
    elif not order_ok and is_view_request(_sel_low) and (selection["ao"] or selection["quan"]) and _code_images(selection):
        # "cho a xem mẫu 8": gửi đúng ảnh mẫu 8, không gửi album chung
        suggested_images = _code_images(selection)
        ten = mo_ta_ma_chon({"ao": list(dict.fromkeys(selection["ao"])), "quan": list(dict.fromkeys(selection["quan"]))}).replace("áo ", "mẫu ")
        q = f"anh lấy size {known_size} luôn không ạ?" if known_size else "anh cao nặng bao nhiêu để em chọn size ạ?"
        reply_text = f"Dạ em gửi anh {ten} ạ, {q}"
        if selection["khong_ro"]:
            reply_text = f"Dạ bên em không có {', '.join(selection['khong_ro'])} ạ. " + reply_text[4:]
    elif not is_selection and not order_ok and is_missing_photos_complaint(_lower_msg):
        # Khách báo không thấy ảnh: gửi lại đúng ảnh lần trước
        last_imgs = (customer_profile or {}).get("anh_gan_nhat") or []
        suggested_images = list(last_imgs) if last_imgs else suggested_images
        if suggested_images:
            reply_text = "Dạ em gửi lại ảnh cho anh nha, anh ưng mẫu nào ạ?"
    elif not is_selection and not order_ok:
        # Khách chỉ gửi số đo ("m8 80kg", "1m75 70"): trả size bằng code, không để AI đoán thành mã mẫu
        msg_w, msg_h = extract_body_measurements_from_text(normalized_user_message)
        only_measure = bool(msg_w) and (
            is_measurement_only(_lower_msg)
            or bool(re.search(r"\bsize\b|\bsai\b|\bsz\b|vừa (?:ko|không|k)\b|mặc (?:được|đc|dc|vừa)", _lower_msg))
        )
        from app.tools.business_rules import tinh_size, MAX_CAN_NANG_KG
        msg_h = msg_h or (known_height if only_measure else None)
        sz = tinh_size(msg_w, msg_h) if only_measure else {}
        if only_measure and sz.get("het_size"):
            # Quá size lớn nhất: nói thật, không nói "có ạ", không xin SĐT
            h_txt = f"{('%.2f' % msg_h).replace('1.', '1m')} " if msg_h else ""
            reply_text = (f"Dạ với {h_txt}{int(msg_w)}kg thì size lớn nhất bên em (XL, vừa tới {MAX_CAN_NANG_KG}kg) anh mặc sẽ bị chật ạ, em xin lỗi anh.\n"
                          f"Anh có mua cho người thân hay bạn bè không ạ?")
            suggested_images = []
        elif only_measure:
            ao_sz = re.search(r'Áo\s*([SMLX]+)', sz.get("size", ""))
            quan_sz = re.search(r'Quần\s*([SMLX]+)', sz.get("size", ""))
            h_txt = f"cao {('%.2f' % msg_h).replace('1.', '1m')} " if msg_h else ""
            size_txt = f"áo {ao_sz.group(1) if ao_sz else '?'}, quần {quan_sz.group(1) if quan_sz else '?'}"
            saved_cart = merge_cart(customer_profile, {"ao": [], "quan": []}, "")
            if saved_cart["ao"] or saved_cart["quan"]:
                _nq = next_cart_question(info, 'x', True)
                q = f"Em giữ size {ao_sz.group(1) if ao_sz else ''} cho {mo_ta_ma_chon(saved_cart)}" + (f", {_nq[0].lower()}{_nq[1:]}" if _nq else " ạ.")
            else:
                q = "Anh ưng mẫu nào để em giữ size cho mình ạ?"
            reply_text = f"Dạ anh {h_txt}nặng {int(msg_w)}kg mặc {size_txt} là vừa đẹp ạ.\n{q}"
            suggested_images = []
        elif is_measurement_only(_lower_msg) and re.search(r"\d", _lower_msg) and re.search(r"kg|kí|ký|jg|cân|cao|nặng|\d{3}", _lower_msg):
            # Gửi số đo nhưng đọc không ra (vd "1620kg"): hỏi lại, không đoán
            reply_text = "Dạ anh gửi lại giúp em chiều cao cân nặng theo kiểu 1m70 65kg được không ạ?"
            suggested_images = []
        else:
            faq = answer_policy_question(_lower_msg)
            if faq:
                if order_done_before:
                    q = ""
                elif "hỏi lại chủ shop" in faq:
                    q = ""
                elif not cart["so_luong"] and not has_sent_product_photos:
                    q = "Em gửi anh 2 mẫu mới nhất, anh ưng mẫu nào ạ?"
                elif cart["so_luong"]:
                    q = next_cart_question(info, known_size, has_measure)
                elif not (known_weight or known_size):
                    q = "Anh cao nặng bao nhiêu để em chọn size ạ?"
                else:
                    q = "Anh ưng mẫu nào để em lên đơn ạ?"
                reply_text = f"{faq}\n{q}".strip()
                suggested_images = []
                if q.startswith("Em gửi anh 2 mẫu"):
                    try:
                        from app.services.new_models_service import get_new_models
                        suggested_images = [m["image_url"] for m in get_new_models() if m.get("image_url")][:2]
                    except Exception:
                        suggested_images = []
                    suggested_images = suggested_images or ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]

    # Câu AI không chắc (ngoài chính sách) -> báo chủ shop qua Telegram
    if "hỏi lại chủ shop" in (reply_text or "").lower():
        need_owner = True

    follow_up_text = ""

    # TÁCH TIN NHẮN BÁO GIÁ COMBO:
    # Nếu tin nhắn là báo giá combo (đồng giá cả áo và quần, ưu đãi combo):
    # 1. reply_text = tin nhắn báo giá
    # 2. suggested_images = 2 ảnh mẫu mới
    # 3. follow_up_text = "Anh đã chọn được mẫu nào chưa ạ? 💪"
    is_combo_price_quote = (
        ("đồng giá cả áo và quần" in reply_text) or 
        ("1 món: 180k" in reply_text and "2 món: 300k" in reply_text)
    )
    if is_combo_price_quote:
        reply_text = (
            "Dạ bên em đồng giá cả áo và quần, ưu đãi theo combo nha anh:\n"
            "1 món: 180k (ship 30k)\n"
            "2 món: 300k freeship\n"
            "3 món: 400k freeship\n"
            "Từ món thứ 4 trở đi chỉ 130k/món thôi ạ! 🔥"
        )
        if not suggested_images:
            ad_models = customer_profile.get("ad_models") if customer_profile else None
            if ad_models:
                try:
                    from app.tools.business_rules import tim_anh_san_pham
                    for c in ad_models:
                        res = tim_anh_san_pham(str(c))
                        for img in res.get("image_urls", []):
                            if img and img not in suggested_images:
                                suggested_images.append(img)
                        if len(suggested_images) >= 2:
                            break
                except Exception:
                    pass

            if not suggested_images:
                try:
                    from app.services.new_models_service import get_new_models
                    new_m = get_new_models()
                    for m in new_m[:2]:
                        img = m.get("image_url")
                        if img and img not in suggested_images:
                            suggested_images.append(img)
                except Exception:
                    pass

            if not suggested_images:
                suggested_images = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]
        suggested_images = suggested_images[:2]
        follow_up_text = "Anh đã chọn được mẫu nào chưa ạ? 💪"

    # CHỈ GỬI ẢNH khi khách hỏi xem, lần đầu chưa xem mẫu nào, hoặc bot đã NÓI là gửi ảnh (nói gửi thì phải gửi)
    if suggested_images and not is_view_request(lower_user) and not promises_images(reply_text):
        if has_sent_product_photos or is_selection:
            suggested_images = []
    # NÓI GỬI ẢNH THÌ PHẢI GỬI ẢNH
    if promises_images(reply_text) and not suggested_images and not follow_up_text:
        promise = re.search(r'(?i)[^.!?\n]*em gửi (?:lại )?(?:anh|chị|bạn)[^.!?\n]*[.!?]?', reply_text)
        if promise and promise.group(0).rstrip().endswith("?"):
            # Chỉ là lời mời ("em gửi anh xem thêm mẫu nha?") -> hỏi cho rõ, chưa gửi
            reply_text = reply_text.replace(promise.group(0), " Anh muốn em gửi thêm mẫu cho xem không ạ?").strip()
        else:
            # Đã nói là gửi -> gửi 2 ảnh anh chưa xem
            da_gui = set((customer_profile or {}).get("anh_gan_nhat") or [])
            suggested_images = [x for x in ALL_ANH_AO if x not in da_gui][:2] or ALL_ANH_AO[:2]

    # CHẶN GIÁ SAI: khách đã có giỏ hàng mà AI tự nói một số tiền khác -> trả câu chuẩn do code tính
    if cart["so_luong"] and not order_ok and not is_selection and not follow_up_text:
        amounts = {int(a) for a in re.findall(r'(\d{3})\s*k\b', reply_text.lower())}
        amounts |= {int(a) // 1000 for a in re.findall(r'(\d{3})\.000', reply_text)}
        if amounts and cart_total_k not in amounts:
            # Bỏ câu nói sai tiền, giữ phần AI trả lời câu hỏi của khách, rồi nhắc đúng giỏ + giá
            keep = [x for x in re.split(r'(?<=[.!?])\s+|\n', reply_text)
                    if x.strip() and not re.search(r'\d{3}\s*k\b|\d{3}\.000', x.lower())]
            keep_txt = " ".join(keep).strip()
            gio = f"Đơn của anh: {mo_ta_ma_chon(cart)} = {cart['so_luong']} món, tổng {cart_total_k}k ạ."
            if keep_txt and "?" in keep_txt:
                reply_text = f"{gio}\n{keep_txt}"
            else:
                reply_text = f"{(keep_txt + ' ') if keep_txt else 'Dạ, '}{gio if keep_txt else gio[0].lower() + gio[1:]}\n{next_cart_question(info, known_size, has_measure)}".strip()

    if not follow_up_text and not is_selection:
        # BẢO VỆ 2 LỚP: Nếu đã biết số đo / size mà bot lỡ hỏi lại chiều cao cân nặng
        if (known_weight or known_size) and reply_text:
            ask_hw_pattern = re.compile(
                r'(?i)\s*(?:anh|chị|bạn)?\s*(?:cho em xin|xin|nhắn em|báo em)\s*(?:chiều cao|cân nặng|chiều cao và cân nặng|chiều cao cân nặng|số đo)[^!.\n]*[!.]?(\s*💪)?'
            )
            if ask_hw_pattern.search(reply_text):
                reply_text = ask_hw_pattern.sub('', reply_text).strip()
                # Bổ sung câu hỏi tương tác phù hợp
                has_order_verb = any(w in lower_user for w in ["lấy", "lay", "đặt", "dat", "mua", "chốt", "chot"])
                has_digits = bool(re.search(r'\d+', user_message))
                if cart["so_luong"]:
                    _nq = next_cart_question(info, known_size, True)
                    if _nq:
                        reply_text += "\n" + _nq
                elif has_order_verb and has_digits:
                    reply_text += "\nAnh cho em xin SĐT và địa chỉ để em lên đơn nha? 📦"
                else:
                    sz_txt = f"size {known_size} " if known_size else ""
                    reply_text += f"\nAnh ưng mẫu nào để em giữ {sz_txt}ạ?"

    # CHẶN AI TỰ CHẾ PHÍ SHIP: AI nói về ship kèm số tiền mà không phải câu chuẩn của code -> thay bằng chính sách thật
    _code_ship_phrases = ["đã gồm ship", "freeship ạ", "là freeship toàn quốc", "freeship, giao", "(ship 30k)", "freeship. Anh"]
    if (reply_text and not follow_up_text and re.search(r"(?i)ship", reply_text) and re.search(r"\d+\s*k\b|\d+\.000", reply_text.lower())
            and not any(ph in reply_text for ph in _code_ship_phrases)):
        reply_text = "Dạ 1 món 180k đã gồm ship 30k, từ 2 món (300k) là freeship toàn quốc ạ."

    # LƯỚI AN TOÀN ĐỘ DÀI: cắt bớt nếu bot vẫn nói dài
    reply_text = enforce_brevity(reply_text)

    # ĐƠN ĐÃ CHỐT (hoặc đủ thông tin): cảm ơn, KHÔNG hỏi thêm gì (yêu cầu chủ shop)
    order_done = order_ok or bool(cart["so_luong"] and info.get("da_len_don") and info["da_len_don"] == cart_signature(cart))
    if order_done and reply_text:
        reply_text = re.sub(
            r'(?i)\s*(?:anh|chị|bạn)?\s*(?:cần|muốn|có cần|có muốn)\s*(?:em)?\s*(?:gửi|tư vấn|xem|chọn|lấy)?\s*(?:thêm)?[^?\n]*(?:nữa|thêm)[^?\n]*\?\s*(?:💪|🔥)?',
            '', reply_text).strip()
        if "?" not in reply_text and "cảm ơn" not in reply_text.lower():
            reply_text = f"{reply_text} Em cảm ơn anh ạ 💪".strip()

    # LUẬT CHỦ SHOP: MỌI tin nhắn phải kết thúc bằng 1 câu hỏi để giữ tương tác với khách
    # (tin báo giá thì câu hỏi nằm ở follow_up_text gửi ngay sau ảnh)
    if reply_text and not follow_up_text and "?" not in reply_text and not order_done and "hỏi lại chủ shop" not in reply_text.lower():
        order_created = "tao_don_hang" in tool_calls_made and any(
            k in reply_text.lower() for k in ["chốt đơn", "lên đơn", "cảm ơn"]
        )
        has_order_verb = any(w in lower_user for w in ["lấy", "lay", "đặt", "dat", "mua", "chốt", "chot"])
        has_digits = bool(re.search(r'\d+', user_message))
        if order_created:
            question = "Anh cần em gửi thêm mẫu nào nữa không ạ?"
        elif cart["so_luong"] and next_cart_question(info, known_size, has_measure):
            question = next_cart_question(info, known_size, has_measure)
        elif not (known_weight or known_size):
            question = "Anh cho em xin chiều cao cân nặng để chọn size nha?"
        elif has_order_verb and has_digits:
            question = "Anh cho em xin SĐT và địa chỉ để em lên đơn nha?"
        else:
            sz_txt = f"size {known_size} " if known_size else ""
            question = f"Anh ưng mẫu nào để em giữ {sz_txt}ạ?"
        reply_text = f"{reply_text}\n{question}"

    # Đơn đã lên: ghi nhớ giỏ đã lên đơn (khách thêm món sau đó thì cập nhật đúng đơn này, không lên trùng)
    if sender_id and order_ok:
        try:
            save_customer_profile(sender_id, gio_hang={
                "ao": cart["ao"], "quan": cart["quan"], "luc": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "sdt": info["sdt"], "dia_chi": info["dia_chi"], "da_len_don": cart_signature(cart),
            })
        except Exception:
            pass

    # Lưu đúng câu đã gửi vào lịch sử (để bot không "học" lại câu dài của chính nó)
    if full_messages and full_messages[-1].get("role") == "assistant":
        full_messages[-1]["content"] = f"{reply_text}\n\n{follow_up_text}" if follow_up_text else reply_text

    # Ghi nhận cờ đã gửi ảnh sản phẩm nếu đợt này bot quyết định gửi ảnh sản phẩm
    if sender_id and any(not str(img).endswith("bang_size.jpg") for img in suggested_images):
        try:
            save_customer_profile(sender_id, has_sent_product_photos=True, anh_gan_nhat=list(suggested_images))
        except Exception:
            pass

    suggested_image = suggested_images[0] if suggested_images else None

    return {
        "reply_text": reply_text,
        "tool_calls_made": tool_calls_made,
        "suggested_image": suggested_image,
        "suggested_images": suggested_images,
        "follow_up_text": follow_up_text,
        "updated_messages": full_messages,
        "need_owner": need_owner,
    }
