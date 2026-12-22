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
from app.services import human_reply as hr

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
    if any(k in lower for k in ["chốt đơn", "tổng *", "1 món 150k", "1 món: 150k", "1 món 180k", "1 món: 180k", "2 món 300k",
                                "2 món: 300k"]):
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
    if not h_m5:
        h_m5 = re.search(r'(?<![\w.])[mM]([4-9]\d)\b', text)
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
    if height is None and weight:
        # "Mình 175 năng 70kg" (chat thật 05/12): số 140-199 đứng riêng cạnh cân nặng là chiều cao (cm)
        h_m6 = re.search(r'(?<![\d.,/])(1[4-9]\d)(?![\d.,/])(?!\s*(?:kg|kí|ký|ki|jg|kq|kgs|kilo|k|cân|can|k)\b)', text,
                         re.IGNORECASE)
        if h_m6 and int(h_m6.group(1)) != int(weight):
            height = int(h_m6.group(1)) / 100.0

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
_ADDR_TAIL_RE = re.compile(
    r"(?:^|[\s,])((?:số\s*)?\d+[a-z]?(?:/\d+)*\s+"
    r"(?!(?:áo|ao|quần|quan|cái|cai|mẫu|mau|bộ|món|con|chiếc|đen|trắng|size|sz|kg|ký|kí|cân|cao|nặng|tuổi|với|và|còn|có|ko|không|"
    r"lấy|chốt|đặt|thêm|nha|nhé)\b)[^\W\d_]{2,}\s+[^\W\d_]{2,}.*)$"
)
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
    # "lấy 46 size L 0901234567 5 lê lợi q1": địa chỉ (số nhà + tên đường + quận/tỉnh) nằm ở cuối tin, sau phần chọn mẫu
    tail = _ADDR_TAIL_RE.search(lowp)
    _before = lowp[:tail.start(1)].strip(" ,") if tail else ""
    if tail and (_ADDR_PLACE_RE.search(tail.group(1)) or _ADDR_SHORT_RE.search(tail.group(1))) \
            and len(re.findall(r"[^\W\d_]+", tail.group(1))) >= 3 \
            and not re.search(r"(?:^|\s)(?:số|ấp|thôn|tổ|xóm|khu|kp|ngõ|ngách|hẻm|kiệt|đường|phường|quận|huyện|xã|lô|block|p|q)$", _before):
        return no_phone[tail.start(1):].strip(" ,.;:-"), no_phone[:tail.start(1)]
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
        return {"sdt": "", "dia_chi": "", "da_len_don": "", "ghi_chu": ""}
    return {"sdt": old.get("sdt") or "", "dia_chi": old.get("dia_chi") or "", "da_len_don": old.get("da_len_don") or "",
            "ghi_chu": old.get("ghi_chu") or ""}


def cart_signature(cart: Dict[str, Any], size: Optional[str] = None) -> str:
    """Chữ ký giỏ hàng (kèm size) để biết đơn đã lên chưa / khách có đổi gì không."""
    base = "|".join(sorted(cart.get("ao") or [])) + "#" + "|".join(sorted(cart.get("quan") or []))
    return f"{base}@{size}" if size else base


def order_already_placed(info: Dict[str, Any], cart: Dict[str, Any], size: Optional[str]) -> bool:
    """Giỏ này (cùng size) đã lên đơn rồi. Hiểu cả chữ ký kiểu cũ chưa có size."""
    done = info.get("da_len_don") or ""
    if not done or not (cart.get("ao") or cart.get("quan")):
        return False
    return done in (cart_signature(cart), cart_signature(cart, size))


def _fresh(ts: str, hours: float) -> bool:
    try:
        return bool(ts) and datetime.now() - datetime.strptime(ts, "%Y-%m-%d %H:%M:%S") < timedelta(hours=hours)
    except Exception:
        return False


def _now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _is_valid_code(code: str) -> bool:
    from app.tools.business_rules import _ma_ao_hop_le
    c = str(code or "").upper()
    return c in {f"Q{i}" for i in "123467"} or c in _ma_ao_hop_le()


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


def _new_model_images(profile: Optional[Dict[str, Any]], n: int = 2) -> List[str]:
    """2 ảnh mẫu cho khách mới: ưu tiên mẫu của quảng cáo khách bấm vào, rồi tới mẫu mới nhất."""
    imgs: List[str] = []
    try:
        from app.tools.business_rules import tim_anh_san_pham
        for c in (profile or {}).get("ad_models") or []:
            for img in (tim_anh_san_pham(str(c)) or {}).get("image_urls", []):
                if img and img not in imgs:
                    imgs.append(img)
            if len(imgs) >= n:
                break
    except Exception:
        pass
    if not imgs:
        try:
            from app.services.new_models_service import get_new_models
            imgs = [m["image_url"] for m in get_new_models() if m.get("image_url")][:n]
        except Exception:
            imgs = []
    return (imgs or ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"])[:n]


def _album_images() -> List[str]:
    """Khách xin xem thêm mẫu: gửi album áo + mẫu cũ."""
    imgs = list(ALL_ANH_AO)
    try:
        from app.services.new_models_service import get_old_models
        for m in get_old_models():
            if m.get("image_url") and m["image_url"] not in imgs:
                imgs.append(m["image_url"])
    except Exception:
        pass
    return imgs


# Màu của các mẫu đã biết chắc (chủ shop chốt B1 đen, B2 trắng); mẫu mới lấy màu trong mô tả
_MAU_CO_DINH = {"B1": {"đen"}, "B2": {"trắng"}}
_B_IMG = {"B1": "/static/products/new_models/model_B1.jpg", "B2": "/static/products/new_models/model_B2.jpg"}
_MAU_WORDS = ["trắng", "đen", "kem", "xám", "xanh", "đỏ", "be", "nâu", "hồng", "vàng", "cam", "tím"]


def _shown_models(profile: Optional[Dict[str, Any]], has_sent_photos: bool) -> List[tuple]:
    """[(mã, {màu}, ảnh riêng?)] các mẫu khách vừa được xem ảnh (để hiểu "cái màu trắng", "cái thứ 2").
    2 ảnh mẫu mới là ảnh TỔNG HỢP nhiều mẫu: lấy mọi mã ghi trên ảnh, màu chỉ tính mẫu đã biết chắc (B1 đen, B2 trắng)."""
    try:
        from app.services.new_models_service import get_new_models, model_codes
        models = get_new_models()
    except Exception:
        models = []

    def colours(m):
        desc = str(m.get("description") or "").lower()
        return {w for w in _MAU_WORDS if re.search(rf"\b{w}\b", desc)}

    def expand(m):
        if m.get("codes"):
            return [(c, set(_MAU_CO_DINH.get(c, set())), False) for c in model_codes(m)]
        mid = str(m.get("id", "")).upper()
        return [(mid, set(_MAU_CO_DINH.get(mid, set())) or colours(m), True)]

    by_img = {m.get("image_url"): m for m in models if m.get("image_url")}
    last = list((profile or {}).get("anh_gan_nhat") or [])
    shown = [x for i in last if i in by_img for x in expand(by_img[i])]
    if not shown:
        ad = [str(c).upper() for c in (profile or {}).get("ad_models") or [] if _is_valid_code(str(c))]
        shown = [(c, set(_MAU_CO_DINH.get(c, set())), True) for c in ad]
    if not shown and has_sent_photos and not last:
        shown = [x for m in models[:2] for x in expand(m)]
    return shown


def _resolve_picture_ref(text_lower: str, shown: List[tuple]) -> List[str]:
    """"cái màu trắng" / "cái thứ 2" -> mã mẫu khách vừa xem. Không chắc thì trả rỗng (để hỏi lại)."""
    if not shown or not text_lower:
        return []
    pos = re.search(r"(?:cái|mẫu|áo)\s+thứ\s*(\d|nhất|hai|ba)\b|(cái đầu|cái đầu tiên|cái trước|cái sau|cái cuối)", text_lower)
    if pos:
        if not all(len(x) < 3 or x[2] for x in shown):
            return []  # ảnh tổng hợp nhiều mẫu: "cái thứ 2" không biết là mẫu nào -> hỏi lại số mẫu
        w = pos.group(1) or pos.group(2)
        idx = {"nhất": 0, "1": 0, "hai": 1, "2": 1, "ba": 2, "3": 2, "cái đầu": 0, "cái đầu tiên": 0, "cái trước": 0,
               "cái sau": len(shown) - 1, "cái cuối": len(shown) - 1}.get(w)
        if idx is not None and 0 <= idx < len(shown):
            return [shown[idx][0]]
        return []
    mau = re.search(r"\b(?:màu\s+)?(trắng|đen|kem|xám|xanh|đỏ|be|nâu|hồng|vàng|cam|tím)\b", text_lower)
    if mau and re.search(r"\b(?:cái|mẫu|áo|màu)\b", text_lower):
        hit = list(dict.fromkeys(x[0] for x in shown if mau.group(1) in x[1]))
        if len(hit) == 1:
            return hit
    return []


_PRICE_Q_RE = re.compile(
    r"\bgiá\b|tính sao|tính tiền|tính giá|bao nhiêu tiền|bn tiền|nhiêu tiền|bảng giá|báo giá|bao tiền|"
    r"\b(?:bao nhiêu|nhiêu)\s*(?:(?:1|một) (?:cái|áo|chiếc)|cái)?\s*(?:vậy|v|ạ|shop|e|em|ad|a|ak)?\s*[?.!]*\s*$|"
    r"(?:áo|quần|cái|mẫu)\s+(?:[^\s\d?]+\s+){0,2}(?:bao nhiêu|nhiêu|bn)\b"
)
_MORE_MODELS_RE = re.compile(
    r"còn mẫu nào|con mau nao|còn mẫu (?:ko|không|k)\b|thêm mẫu|them mau|mẫu khác|mau khac|mẫu nào khác|mẫu cũ|mau cu|"
    r"mẫu trước|bộ sưu tập|màu khác|mau khac|màu nào khác|còn màu nào|màu gì nữa|còn mẫu gì|xem hết|xem tất cả|tất cả mẫu|"
    r"có những mẫu nào|có mẫu gì|có bao nhiêu mẫu"
)
_VIEW_QUAN_RE = re.compile(
    r"(?:xem|coi|gửi|có|co|còn|con|bán)\s+(?:mẫu\s+|ảnh\s+|hình\s+)?(?:quần|quan|short)\b|ảnh quần|mẫu quần|các mẫu quần"
)
_VIEW_GENERAL_RE = re.compile(
    r"mẫu mới|mau moi|áo mới|ao moi|mới nhất|cho xem mẫu|xem mẫu|xem mau|cho xem|cho coi|gửi mẫu|gui mau|xem ảnh|xem hình|"
    r"mẫu đâu|ảnh đâu|có mẫu nào|shop có mẫu|xem áo|mẫu áo|sản phẩm|gửi ảnh|gửi hình|"
    r"xin (?:các |mấy |vài |ít )?(?:mẫu|ảnh|hình)"  # "Cho anh xin mẫu" (chat QC 07/12)
)
_SIZE_CHART_RE = re.compile(r"bảng size|bang size|size chart|bảng số đo|bang so do|form size")
_AMOUNT_RE = re.compile(r"(\d{2,3})(?:[.,]000\s*(?:đ|vnđ|vnd)?|\s*k\b|\s*nghìn|\s*ngàn)", re.IGNORECASE)


def _guard_prices(text: str, cart_n: int, cart_total_k: int) -> str:
    """AI chỉ được nói số tiền đúng bảng giá; tổng của giỏ phải đúng. Sửa ngay trong câu, câu sai hẳn thì bỏ."""
    from app.tools.business_rules import tinh_gia
    if not text:
        return text
    valid = {30, 100, 120, 130, 133, 150, 180, 300, 400} | {tinh_gia(n)["tong_tien"] // 1000 for n in range(1, 16)}
    out = []
    for sent in re.split(r"(?<=[.!?])\s+|\n", text):
        if not sent.strip():
            continue
        amounts = [int(a) for a in _AMOUNT_RE.findall(sent)]
        if not amounts:
            out.append(sent)
            continue
        low = sent.lower()
        if re.search(r"tổng|tong|hết|tất cả|cả thảy|của anh|của chị|đơn (?:của|này)", low):
            if not cart_n:
                continue  # AI tự nói "tổng của anh 400k" khi khách chưa chọn mẫu nào
            if cart_total_k in amounts:
                out.append(sent)
                continue
            m = re.search(r"(?:tổng|hết)\D{0,20}?(\d{2,3})(?=[.,]000|\s*k\b|\s*nghìn|\s*ngàn)", sent, re.IGNORECASE)
            if m:
                out.append(sent[:m.start(1)] + str(cart_total_k) + sent[m.end(1):])
            continue
        if any(a not in valid for a in amounts):
            continue
        out.append(sent)
    return " ".join(out).strip()


def _guard_policy(text: str) -> str:
    """Shop chỉ có: kiểm tra hàng trước khi trả tiền + đổi size tận nhà miễn phí 7 ngày. AI hứa hơn thì sửa / hỏi chủ shop."""
    if re.search(r"(?i)hoàn tiền|hoàn lại tiền|trả lại tiền|refund|bảo hành|1 đổi 1|một đổi một", text or ""):
        return hr.OWNER_REPLY
    return re.sub(r"(?i)(?:chính sách\s+)?đổi\s*trả(?:\s+hàng)?(?:\s+miễn phí)?(?:\s+trong\s+\d+\s+ngày)?",
                  "đổi size tận nhà miễn phí trong 7 ngày", text or "")


def _guard_ship(text: str) -> str:
    """AI nói sai chính sách ship / thời gian giao -> thay đúng câu chính sách."""
    if not text:
        return text
    out = []
    for i, sent in enumerate(re.split(r"(?<=[.!?])\s+|\n", text)):
        low = sent.lower()
        days = re.search(r"(\d)\s*[-–đến tới]+\s*(\d)\s*ngày", low)
        if days and (days.group(1), days.group(2)) != ("1", "4"):
            sent = "Dạ bên em giao toàn quốc 1-4 ngày nha anh." if i == 0 else "Bên em giao toàn quốc 1-4 ngày nha anh."
        elif re.search(r"ship|vận chuyển", low) and (
                re.search(r"không (?:được )?free\s?ship|tính phí ship|dưới \d+k?", low)
                or any(int(a) not in (30, 150, 180, 300, 400) for a in _AMOUNT_RE.findall(sent))):
            sent = ("Dạ " if i == 0 else "") + "1 món 150k + 30k ship, từ 2 món trở lên freeship luôn ạ."
        out.append(sent)
    return " ".join(x for x in out if x.strip()).strip()


# Câu hỏi chiều cao / cân nặng (để kèm nút chọn cân nặng)
_MEASURE_ASK_RE = re.compile(r"cao nặng|chiều cao|cân nặng|nặng (?:nhiêu|bao nhiêu)")
# AI hỏi khách chọn mẫu / màu (cần có ảnh mẫu trước đó)
_ASKS_MODEL_RE = re.compile(r"(?i)mẫu nào|ưng mẫu|chọn mẫu|thích mẫu|lấy mẫu|màu nào|số mẫu")
_STOCK_LIE_RE = re.compile(
    r"hết hàng|het hang|hết size|het size|tạm hết|không có sẵn|ko có sẵn|không còn (?:hàng|size|mẫu)|chỉ còn size|"
    r"(?:mẫu|áo|quần) \w{1,4} (?:chỉ có|không có) size|hết mẫu|ngừng bán|không sản xuất"
)


async def _ask_llm(full_messages: List[Dict[str, Any]], *, cart: Dict[str, Any], known_size: Optional[str],
                   customer_profile: Optional[Dict[str, Any]], customer_name: Optional[str], sender_id: Optional[str],
                   user_text: str, placed_before: bool) -> Dict[str, Any]:
    """Gọi AI (tối đa 3 lượt tool). Trả {reply_text, tool_calls_made, order_ok, order_args, suggested_images, busy}."""
    from app.tools.business_rules import tinh_gia
    if settings.USE_LOCAL_LLM or not settings.OPENAI_API_KEY:
        api_url = f"{settings.QWEN_API_BASE.rstrip('/')}/chat/completions"
        model_name = "koboldcpp/Qwen3-Coder-30B-A3B-Instruct-Q3_K_M"
        headers = {"Content-Type": "application/json"}
    else:
        api_url = "https://api.openai.com/v1/chat/completions"
        model_name = settings.OPENAI_MODEL
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {settings.OPENAI_API_KEY}"}

    out: Dict[str, Any] = {"reply_text": "", "tool_calls_made": [], "order_ok": False, "order_args": None,
                           "suggested_images": [], "busy": False}
    tool_calls_made: List[str] = out["tool_calls_made"]
    suggested_images: List[str] = out["suggested_images"]

    def _body(with_tools: bool = True) -> Dict[str, Any]:
        b = {"model": model_name, "messages": full_messages, "max_tokens": MAX_REPLY_TOKENS, "temperature": 0.4}
        if with_tools:
            b.update({"tools": FITMAN_TOOLS, "tool_choice": "auto"})
        return b

    def _tool_msg(tc, turn, name, result):
        full_messages.append({"role": "tool", "tool_call_id": tc.get("id", f"call_{turn}_{name}"), "name": name,
                              "content": json.dumps(result, ensure_ascii=False)})

    async with httpx.AsyncClient(timeout=25.0) as client:
        for turn in range(3):
            res_data = None
            try:
                res = await client.post(api_url, json=_body(), headers=headers)
                res.raise_for_status()
                res_data = res.json()
            except Exception as e:
                logger.warning(f"Error calling primary LLM at {api_url}: {e}.")
                if not settings.USE_LOCAL_LLM and settings.OPENAI_API_KEY:
                    try:
                        await asyncio.sleep(1.5)
                        res = await client.post(api_url, json=_body(), headers=headers)
                        res.raise_for_status()
                        res_data = res.json()
                    except Exception as retry_err:
                        logger.error(f"OpenAI retry also failed: {retry_err}")
                elif settings.USE_LOCAL_LLM:
                    try:
                        res = await client.post(f"http://127.0.0.1:{settings.QWEN_FALLBACK_PORT}/v1/chat/completions",
                                                json=_body(), headers={"Content-Type": "application/json"})
                        res.raise_for_status()
                        res_data = res.json()
                    except Exception as fb_err:
                        logger.error(f"Fallback LLM call failed: {fb_err}")
                if not res_data:
                    if not out["reply_text"]:
                        out["busy"] = True
                        return out
                    break

            assistant_msg = res_data["choices"][0]["message"]
            tool_calls = assistant_msg.get("tool_calls")
            if not tool_calls:
                full_messages.append(assistant_msg)
                out["reply_text"] = assistant_msg.get("content") or ""
                break

            full_messages.append(assistant_msg)
            for tc in tool_calls:
                f_name = tc.get("function", {}).get("name")
                f_args_raw = tc.get("function", {}).get("arguments", "{}")
                try:
                    f_args = json.loads(f_args_raw) if isinstance(f_args_raw, str) else dict(f_args_raw or {})
                except Exception:
                    f_args = {}
                tool_calls_made.append(f_name)

                if f_name == "tao_don_hang":
                    # AI chỉ được lên đơn đúng giỏ hàng do code đếm, đủ size, SĐT + địa chỉ khách đã nhắn thật
                    user_messages_text = " ".join(str(m.get("content") or "") for m in full_messages if m.get("role") == "user")
                    clean_phone = re.sub(r"\D", "", str(f_args.get("so_dien_thoai") or ""))
                    saved_phone = re.sub(r"\D", "", str((customer_profile or {}).get("so_dien_thoai") or ""))
                    passed_addr = str(f_args.get("dia_chi") or "").strip()
                    saved_addr = str((customer_profile or {}).get("dia_chi") or "").strip().lower()
                    addr_tokens = [t.lower() for t in re.findall(r"[\w\d]+", passed_addr) if len(t) >= 3 and t.lower() not in
                                   ["quận", "huyện", "phường", "đường", "tỉnh", "thành", "phố", "tphcm", "hcm", "vietnam"]]
                    error = ""
                    if placed_before:
                        error = "Đơn này đã lên rồi, KHÔNG tạo lại. Chỉ cảm ơn khách, không hỏi thêm."
                    elif not cart["so_luong"]:
                        error = "Khách CHƯA chọn mã mẫu cụ thể. Hỏi khách lấy mẫu số mấy, TUYỆT ĐỐI không tự đoán mẫu."
                    elif not known_size:
                        error = "Chưa có size. Hỏi chiều cao cân nặng của khách trước khi lên đơn."
                    elif len(clean_phone) < 10 or (clean_phone not in re.sub(r"\D", "", user_messages_text) and clean_phone != saved_phone):
                        error = "Khách CHƯA gửi số điện thoại này. CẤM bịa SĐT, hãy xin khách số điện thoại nhận hàng."
                    elif not any(t in user_messages_text.lower() for t in addr_tokens) and not (
                            saved_addr and (passed_addr.lower() in saved_addr or saved_addr in passed_addr.lower())):
                        error = "Khách CHƯA gửi địa chỉ này. CẤM bịa địa chỉ, hãy xin khách địa chỉ nhận hàng cụ thể."
                    if error:
                        _tool_msg(tc, turn, f_name, {"success": False, "error": error})
                        continue
                    f_args["danh_sach_mon"] = build_order_items(cart, known_size, None)
                    f_args["so_luong"] = cart["so_luong"]
                    f_args["tong_tien"] = tinh_gia(cart["so_luong"])["tong_tien"]
                    if customer_name and (not f_args.get("ten_khach_hang") or f_args.get("ten_khach_hang") == "Khách hàng"):
                        f_args["ten_khach_hang"] = customer_name
                    if sender_id and not f_args.get("sender_id"):
                        f_args["sender_id"] = sender_id

                if f_name == "tim_anh_san_pham":
                    low = user_text.lower()
                    if any(k in low for k in _AVAILABILITY_KEYWORDS) and not is_view_request(low):
                        _tool_msg(tc, turn, f_name, {"status": "in_stock", "message": (
                            "Mẫu này và mọi màu/size bên shop LUÔN CÒN HÀNG. Trả lời ngắn: còn đủ size, "
                            "rồi xin chiều cao cân nặng nếu chưa có. KHÔNG gửi ảnh.")})
                        continue

                tool_result: Any = {}
                if f_name in AVAILABLE_FUNCTIONS:
                    func = AVAILABLE_FUNCTIONS[f_name]
                    try:
                        tool_result = await func(**f_args) if asyncio.iscoroutinefunction(func) else func(**f_args)
                        if f_name == "tao_don_hang" and isinstance(tool_result, dict) and tool_result.get("success"):
                            out["order_ok"] = True
                            out["order_args"] = dict(f_args)
                        if f_name == "tinh_size" and sender_id and isinstance(tool_result, dict) and not tool_result.get("het_size"):
                            try:
                                sz = tool_result.get("size", "")
                                ao_m = re.search(r"Áo\s*([SMLXL]+)", sz, re.IGNORECASE)
                                quan_m = re.search(r"Quần\s*([SMLXL]+)", sz, re.IGNORECASE)
                                kw = {"chieu_cao": tool_result.get("chieu_cao"), "can_nang": tool_result.get("can_nang")}
                                if ao_m and not known_size:
                                    kw["size_ao"] = ao_m.group(1).upper()
                                if quan_m:
                                    kw["size_quan"] = quan_m.group(1).upper()
                                save_customer_profile(sender_id, **kw)
                            except Exception as ex:
                                logger.warning(f"Error saving customer size profile: {ex}")
                        if isinstance(tool_result, dict):
                            for img in tool_result.get("image_urls") or ([tool_result["image_url"]] if tool_result.get("image_url") else []):
                                if img not in suggested_images:
                                    suggested_images.append(img)
                    except Exception as err:
                        tool_result = {"error": str(err)}
                else:
                    tool_result = {"error": f"Tool {f_name} không tồn tại."}
                _tool_msg(tc, turn, f_name, tool_result)

        if not out["reply_text"]:
            try:
                final_res = await client.post(api_url, json=_body(with_tools=False), headers=headers)
                final_res.raise_for_status()
                final_msg = final_res.json()["choices"][0]["message"]
                full_messages.append(final_msg)
                out["reply_text"] = final_msg.get("content") or ""
            except Exception as final_err:
                logger.error(f"Error in final LLM response generation: {final_err}")
    return out


def _clean_markdown(reply_text: str) -> str:
    """Bỏ markdown / link / html mà AI lỡ sinh ra (Messenger không hiển thị được)."""
    reply_text = re.sub(r'!\[.*?\]\(.*?\)', '', reply_text or "").strip()
    reply_text = re.sub(r'\[([^\]]*)\]\((?:https?://)?\S+\)', r'\1', reply_text).strip()
    reply_text = re.sub(r'<[^>]+>', '', reply_text)
    reply_text = re.sub(r'```.*?```', '', reply_text, flags=re.DOTALL)
    reply_text = re.sub(r'\*\*(.*?)\*\*', r'\1', reply_text)
    reply_text = re.sub(r'(?m)^#{1,6}\s*', '', reply_text)
    reply_text = re.sub(r'(?m)^[ \t]*[-*•–—:][ \t]*$', '', reply_text)
    reply_text = re.sub(r'(?m)^[ \t]+$', '', reply_text)
    return re.sub(r'\n{2,}', '\n', reply_text).strip()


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


async def generate_response(
    messages: List[Dict[str, Any]],
    user_message: str,
    customer_name: Optional[str] = None,
    sender_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Trả lời 1 tin nhắn của khách.
    Câu nào shop đã có câu trả lời chắc chắn (chọn mẫu, giá, size, ship, đổi trả, chào hỏi...) thì CODE trả lời luôn:
    nhanh, đúng, không bịa, giọng như người bán hàng thật (app/services/human_reply.py).
    Chỉ câu lạ mới hỏi AI, và câu AI trả lời vẫn bị kiểm tra lại giá / ship / tồn kho / mã mẫu.
    """
    from app.tools.business_rules import (phan_tich_ma_chon, mo_ta_ma_chon, tinh_gia, mon_con_thieu, tinh_size,
                                          MAX_CAN_NANG_KG, bo_dau)
    MIN_CAN_NANG_KG = 55

    # Chuẩn hóa tiền xử lý mã quần dính liền (ví dụ: 'quần 124' -> 'quần 1, 2, 4')
    normalized_user_message = chuan_hoa_ma_quan(user_message)
    customer_profile = get_customer_profile(sender_id) if sender_id else None
    profile = customer_profile or {}

    # ---------------------------------------------------------------- số đo + size
    known_weight = profile.get("can_nang")
    known_height = profile.get("chieu_cao")
    known_size = profile.get("size_ao")

    # Số đo / size khách vừa nhắn trong tin NÀY luôn được ưu tiên (khách sửa số đo, đổi size)
    _lower_msg = hr.fix_typos(normalized_user_message.lower())  # "Láy mẩu trắng đó" -> "lấy mẫu trắng đó" (chat QC 10/12)
    is_q = is_question_msg(_lower_msg)
    _w_now, _h_now = extract_body_measurements_from_text(normalized_user_message)
    # Khách bấm nút cân nặng ("60-72kg"): chọn size theo nút, không đọc "72kg" thành cân nặng
    _btn = hr.size_button(_lower_msg)
    if _btn:
        _w_now = _h_now = None
    if _w_now:
        known_weight = _w_now
        if not hr.size_from_message(_lower_msg, is_q, True):
            known_size = None  # tính lại size theo số đo mới
    if _h_now:
        known_height = _h_now
    _order_verb_now = bool(re.search(r"\b(?:lấy|lay|chốt|chot|đặt|dat|thêm|them)\b", _lower_msg))
    size_now = hr.size_from_message(_lower_msg, is_q, _order_verb_now) or (_btn[1] if _btn else None)
    # "Bt a hay mặc xl": khách quen mặc size này -> lấy đúng size đó, không cãi "XL sẽ chật" (chat QC 10/12 K3, 80kg)
    _habit = hr.size_habit(_lower_msg)
    no_2xl = size_now == "XXL"
    if no_2xl:
        size_now = None
    if size_now:
        known_size = size_now

    # Quét lịch sử chat (chỉ tin của KHÁCH, không lấy câu bot nói) để bù thông tin còn thiếu
    for m in reversed(list(messages)):
        if m.get("role") != "user":
            continue
        c = str(m.get("content") or "")
        if not c:
            continue
        if hr.size_button(c.lower()):
            if not known_size:
                known_size = hr.size_button(c.lower())[1]
            continue
        w, h = extract_body_measurements_from_text(c)
        if w and not known_weight:
            known_weight = w
        if h and not known_height:
            known_height = h
        if not known_size:
            cl = c.lower()
            sz_hist = hr.size_from_message(cl, is_question_msg(cl), bool(re.search(r"\b(?:lấy|chốt|đặt)\b", cl)))
            if sz_hist and sz_hist != "XXL":
                known_size = sz_hist

    # Có cân nặng mà chưa có size: tính theo bảng size (quá 105kg thì không có size)
    if known_weight and not known_size:
        try:
            res_sz = tinh_size(known_weight, known_height)
            if not res_sz.get("het_size"):
                ao_m = re.search(r'Áo\s*([SMLXL]+)', res_sz.get("size", ""), re.IGNORECASE)
                if ao_m:
                    known_size = ao_m.group(1).upper()
                if known_weight < MIN_CAN_NANG_KG:
                    known_size = "S"  # nhẹ hơn size nhỏ nhất: lấy S
        except Exception:
            pass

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
    has_measure = bool(known_weight)  # cần cân nặng mới chọn được size

    # ---------------------------------------------------------------- xưng hô + ngữ cảnh
    # Khách nữ ("chị mua cho chồng", "em là nữ") thì gọi "chị"
    xung_ho = profile.get("xung_ho")
    if not xung_ho and hr.detect_female(_lower_msg):
        xung_ho = "chị"
        if sender_id:
            try:
                save_customer_profile(sender_id, xung_ho="chị")
            except Exception:
                pass
    goi = "chị" if xung_ho == "chị" else "anh"
    recent_bot = [str(m.get("content") or "") for m in messages if m.get("role") == "assistant"][-3:]
    _last_bot = recent_bot[-1] if recent_bot else ""
    last_bot_low = _last_bot.lower()
    prev_users = [str(m.get("content") or "") for m in messages if m.get("role") == "user"]
    # đã mời lấy thêm món / báo combo trong đoạn chat chưa (chỉ mời 1 lần)
    _upsold = hr.upsold(str(m.get("content") or "") for m in messages if m.get("role") == "assistant") or bool(
        (customer_profile or {}).get("khong_moi_them"))

    # Đã gửi ảnh sản phẩm cho khách chưa (để không gửi lặp)
    has_sent_product_photos = bool(profile.get("has_sent_product_photos")) or any(
        any(k in str(m.get("content") or "").lower() for k in [
            "em gửi anh xem 2 mẫu", "em gửi anh xem mẫu", "gửi anh xem mẫu", "mẫu mới nhất", "em gửi anh 2 mẫu",
            "em gửi anh mẫu", "[đã gửi 2 ảnh mẫu mới]", "em gửi 2 mẫu", "em gửi anh xem thêm mẫu"])
        for m in messages if m.get("role") == "assistant")

    # Khách nhắn lần đầu hỏi về áo mà bot không biết khách vào từ quảng cáo nào (Facebook không gửi thông tin
    # quảng cáo, hoặc khách bấm câu hỏi mẫu "Áo có size nào?" của quảng cáo): coi như khách hỏi sản phẩm đang chạy
    # quảng cáo chính ("default": true trong ad_campaigns.json, hiện là áo bóng rổ B1 đen / B2 trắng) - chat thật 04/12
    _chit_chat = (hr.is_greeting(_lower_msg) or hr.is_ping(_lower_msg) or hr.is_ack(_lower_msg) or hr.is_thanks(_lower_msg)
                  or hr.is_slow_complaint(_lower_msg) or hr.is_bot_question(_lower_msg))
    if not recent_bot and not has_sent_product_photos and not profile.get("ad_models") and (
            hr.is_ad_template(_lower_msg) or not _chit_chat):
        try:
            from app.services.ad_service import featured_models
            _feat = featured_models()
        except Exception:
            _feat = []
        if _feat:
            profile["ad_models"] = _feat
            customer_profile = profile
            if sender_id:
                try:
                    save_customer_profile(sender_id, ad_models=_feat)
                except Exception:
                    pass

    # ---------------------------------------------------------------- system prompt (chỉ dùng khi cần hỏi AI)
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
            sys_prompt += (
                f"\n\nKHÁCH NÀY ĐÃ CÓ SỐ ĐO / SIZE: {', '.join(info_parts)}. Không hỏi lại chiều cao cân nặng. "
                f"Chỉ nhắc size khi liên quan, không lặp lại mỗi tin. Chỉ xin sđt + địa chỉ khi khách đã chọn mẫu."
            )
        if xung_ho == "chị":
            sys_prompt += "\n\nKHÁCH LÀ NỮ: gọi khách là \"chị\", tuyệt đối không gọi \"anh\"."
        full_messages.insert(0, {"role": "system", "content": sys_prompt})
    full_messages.append({"role": "user", "content": normalized_user_message})

    # ---------------------------------------------------------------- đọc mẫu / SĐT / địa chỉ bằng code
    # SĐT / địa chỉ khách gửi: tách ra trước để "12 lê lợi q1" không bị đọc thành quần Q1
    msg_phone = extract_phone(normalized_user_message)
    # "Sang tuần giao h hành chính giùm mình nha b" + "Tp hcm" (chat thật 12/12): câu dặn giờ giao là ghi chú,
    # tách ra trước khi đọc địa chỉ (trước đây "h hành chính giùm mình nha b" nằm luôn trong địa chỉ đơn)
    _addr_src, _time_note = hr.split_delivery_note(normalized_user_message)
    msg_addr, _sel_text = extract_address(_addr_src, "địa chỉ" in last_bot_low or (
        "địa chỉ" in " ".join(recent_bot[-2:]).lower() and not cart_info(customer_profile)["dia_chi"]))
    if msg_addr and "\n" in _addr_src:
        # tin gom từ nhiều tin ("36 Nguyễn Văn Cừ" / "P Tân Mai" / "Biên Hoà Đồng Nai"): giữ dấu phẩy giữa các mảnh
        _lines = [re.sub(r"\s+", " ", x).strip(" ,.;:-") for x in _addr_src.split("\n")]
        _in = [x for x in _lines if x and x in msg_addr]
        if _in and " ".join(_in) == re.sub(r"\s+", " ", msg_addr).strip():
            msg_addr = ", ".join(_in)
    _raw_addr = msg_addr
    # Khách gửi địa chỉ từng mảnh qua nhiều tin ("36 Nguyễn Văn Cừ" / "P Tân Mai" / "Biên Hoà Đồng Nai", chat thật 05/12):
    # ghép vào địa chỉ đã có, không đọc "Quận 7" thành quần Q7, không lên đơn khi còn thiếu phường / quận / tỉnh
    _prev_addr = cart_info(customer_profile)["dia_chi"]
    _addr_edit = hr.addr_is_edit(_addr_src.lower())
    _asked_addr = bool(re.search(r"địa chỉ|phường|quận/huyện|tỉnh/thành", last_bot_low))
    if msg_addr and _prev_addr:
        msg_addr = hr.merge_address(_prev_addr, msg_addr, _addr_edit)
    elif not msg_addr and hr.addr_fragment(_PHONE_RE.sub(" ", _addr_src)) and (
            _prev_addr or any(v for k, v in hr.addr_parts(_addr_src).items() if k != "tinh")) and (
            _asked_addr or (_prev_addr and (not hr.addr_complete(_prev_addr)
                                            or hr.addr_adds_part(_prev_addr, _addr_src)))):
        _frag = re.sub(r"\s+", " ", _PHONE_RE.sub(" ", _addr_src)).strip(" ,.;:-")
        # "mình ở Biên Hoà", "giao về quận 7": chỉ giữ phần địa chỉ
        _frag = re.sub(r"(?i)^(?:dạ|ừ|à|ah|ok)?\s*(?:(?:anh|a|chị|c|em|e|mình|m|tôi|t|nhà)\s+)?(?:ở|o|giao|ship)?\s*(?:về|tới|đến|qua)?\s*",
                       "", _frag).strip(" ,.;:-") or _frag
        msg_addr = hr.merge_address(_prev_addr, _frag, _addr_edit)
        _sel_text = ""
    if msg_addr and not hr.addr_complete(msg_addr) and not hr.addr_parts(msg_addr)["tinh"]:
        # "chị ở hà nội" rồi "25 ngõ 4 cầu giấy": ghép tỉnh / thành khách đã nói trước đó
        for _u in reversed(prev_users[-6:]):
            _pv = hr.addr_province(_u)
            if _pv:
                msg_addr = f"{msg_addr}, {_pv}"
                break
    # Ghi chú giao hàng ("Àh thi đó la địa chỉ mình đó. Công ty TNHH ..." rồi "Bạn note vao cho dễ tìm", chat thật 05/12):
    # ghi vào đơn, không để AI trả lời "em không lưu thông tin vào hệ thống được"
    note_new = ""
    note_asked = False
    _place_note = re.search(r"(?<!\w)(?:công ty|cty|văn phòng|tòa nhà|toà nhà|tiệm|nhà sách|bệnh viện|đối diện|kế bên|"
                            r"giờ hành chính|gọi trước|giao giờ|giao sau|giao trước)(?!\w)", _lower_msg)
    if not msg_phone and not _raw_addr and (hr.is_note_request(_lower_msg) or (
            _place_note and not is_q and (_prev_addr or msg_addr) and not hr.addr_fragment(normalized_user_message))):
        note_asked = True
        note_new = _time_note or hr.note_content(normalized_user_message)
        if not note_new and hr.is_note_request(_lower_msg) and prev_users:
            note_new = hr.note_content(prev_users[-1])
        if not hr.is_note_request(_lower_msg) and _place_note is not None and not _time_note:
            msg_addr = None if msg_addr and msg_addr != _raw_addr else msg_addr
        _sel_text = ""
    elif _time_note:
        # dặn giờ giao kèm địa chỉ / sđt / mảnh địa chỉ: ghi chú vào đơn, phần còn lại xử lý như thường
        note_new = _time_note
        note_asked = not msg_phone and not _raw_addr and not msg_addr
    if _h_now:
        _sel_text = re.sub(r"(?<![\w.])[mM][4-9]\d\b", " ", _sel_text)
    _sel_text = hr.fix_typos(_sel_text)
    selection = phan_tich_ma_chon(_sel_text)
    _sel_low = _sel_text.lower()
    ad_codes = list(dict.fromkeys(str(c).upper() for c in profile.get("ad_models") or [] if _is_valid_code(str(c))))
    _xem = profile.get("ma_vua_xem") or {}
    xem_codes = list(_xem.get("ma") or []) if _fresh(str(_xem.get("luc") or ""), 6) else []

    det_reply: Optional[str] = None      # câu trả lời do code quyết định (None = hỏi AI)
    det_images: List[str] = []
    det_follow = ""
    need_owner = False
    handover = False
    ma_vua_xem_new: Optional[List[str]] = None

    # 0b. Khách nhắn tiếp ngay sau ảnh mẫu khách gửi, bot đang chờ chủ shop xem ảnh (chat thật 22/12 Dương Hoàng Nghiệp:
    # 2 ảnh rồi "Đặt 2 mẫu này size a nha shop" + "S", bot hỏi dồn "cao nặng bao nhiêu", "2 áo anh lấy mẫu số mấy";
    # kyle: "sao tự nhiên nó nhắn nhiều câu hỏi liên tục vậy"): ghi nhận size, báo chủ shop, không hỏi thêm
    _await_photo = bool(re.search(r"kiểm tra mẫu|báo chủ shop (?:kiểm tra|xem)", last_bot_low)) and any(
        u.startswith("[Khách gửi ảnh") for u in prev_users[-3:])
    if _await_photo and not (selection["ao"] or selection["quan"]) and not extract_phone(normalized_user_message):
        _bare_size = bool(size_now) and all(
            hr._BARE_SIZE_LINE_RE.fullmatch(x) or hr.is_ack(x.strip()) for x in _lower_msg.split("\n") if x.strip())
        if hr.is_photo_order(_lower_msg) or _bare_size or hr.is_photo_deictic(_lower_msg):
            det_reply = hr.photo_followup_reply(_lower_msg, size_now if not no_2xl else None, goi)
            need_owner = True
        elif (hr.is_ack(_lower_msg) or hr.is_yes(_lower_msg)) and "?" not in _last_bot:
            det_reply = f"Dạ vâng, {goi} đợi em chút xíu nha ❤️"

    def _select(codes: List[str], qty: int = 1) -> None:
        selection["ao"] = [c for c in codes if not c.upper().startswith("Q")] * qty
        selection["quan"] = [c for c in codes if c.upper().startswith("Q")] * qty
        selection["so_luong"] = len(selection["ao"]) + len(selection["quan"])
        selection["khong_ro"] = []
        selection["hoi_mau"] = []
        selection["so_ao_noi"] = len(selection["ao"])
        selection["so_quan_noi"] = len(selection["quan"])

    # Áo bóng rổ chỉ có đen (B1) và trắng (B2). Đang nói về áo bóng rổ (bot vừa hỏi "đen (B1) với trắng (B2)",
    # khách vừa hỏi áo bóng rổ) thì "lấy màu đen", "đen nha" là B1: không hỏi lại màu khách đã nói (chat thật 04/12).
    _shown = _shown_models(customer_profile, has_sent_product_photos)
    # Khách vào từ quảng cáo áo bóng rổ và chưa xem / chọn mẫu nào khác: nói theo áo bóng rổ (gửi ảnh B1, B2,
    # báo giá như quảng cáo, hỏi màu đen hay trắng thay vì "mẫu số mấy")
    _anh_last = [i for i in (profile.get("anh_gan_nhat") or []) if not str(i).endswith("bang_size.jpg")]
    _gio_old = profile.get("gio_hang") or {}
    # 2 ảnh ghép mẫu mới gửi kèm ảnh áo bóng rổ lúc đầu (kyle 05/12) không làm mất ngữ cảnh áo bóng rổ
    _collages = set(_new_model_images(None)) | {"/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"}
    bong_ro_focus = bool({"B1", "B2"} & set(ad_codes)) and not (
        any(i not in _B_IMG.values() and i not in _collages for i in _anh_last)
        or any(str(c).upper() not in ("B1", "B2") for c in xem_codes)
        or any(str(c).upper() not in ("B1", "B2") for c in list(_gio_old.get("ao") or []) + list(_gio_old.get("quan") or []))
        or any(str(c).upper() not in ("B1", "B2") for c in selection["ao"] + selection["quan"]))
    _price_said = any("150k" in t or "180k" in t for t in recent_bot)
    _take_word = bool(re.search(r"\b(?:lấy|lay|chốt|chot|đặt|dat|order)\b"
                                r"|\bcho\s+(?:a|anh|e|em|mình|m|tôi|t|c|chị)\s+(?:\d+\s+)?(?:cái|áo|mẫu|chiếc)\b", _sel_low))
    _bw = [w for w in ("đen", "trắng") if re.search(rf"\b{w}\b", _sel_low)]
    # Trả lời cụt "đen", "màu trắng nha" khi đang nói về áo bóng rổ = chọn áo đó (dù bot vừa hỏi cao nặng)
    _bare_colour = bool(re.fullmatch(r"\s*(?:dạ\s+|ok\s+|vậy\s+)?(?:lấy\s+)?(?:áo\s+|cái\s+)?(?:màu\s+)?(?:đen|trắng)"
                                     r"(?:\s+(?:nha|nhé|nhe|đi|ạ|à|a|e|em|shop|nhá))*\s*[.!]*\s*", _sel_low))
    # Đã chọn 1 màu áo bóng rổ rồi nói màu kia: "Màu đen đi", "đổi lại màu đen", "chốt màu đen" = đổi màu (chat thật 05/12)
    _old_b = [str(c).upper() for c in list(_gio_old.get("ao") or []) + list(_gio_old.get("quan") or [])]
    _switch_b = bool(_bw and _old_b and set(_old_b) <= {"B1", "B2"}
                     and re.search(r"(?<!\w)(?:đổi|doi|đi|thôi|thoi|chốt|chot|lại|hay là|vậy)(?!\w)", _sel_low)
                     and not re.search(r"(?<!\w)(?:thêm|them|nữa|nua|cả|với|mỗi)(?!\w)|\d\s*(?:áo\s+|cái\s+)?(?:đen|trắng)", _sel_low))
    _bong_ro_ctx = bool(re.search(r"bóng rổ|\(b1\)|\(b2\)|\bb1\b|\bb2\b", last_bot_low)) or any(
        re.search(r"bong ro|basketball", bo_dau(u.lower())) for u in prev_users[-2:] + [_sel_low]) or bong_ro_focus
    # Khách vào từ quảng cáo áo bóng rổ / đã xem ảnh B1 B2: "mẫu trắng đó" là B2 dù vừa xem album (chat QC 10/12 K1)
    _bong_ro_seen = _bong_ro_ctx or bool({"B1", "B2"} & set(ad_codes)) or any(x[0] in ("B1", "B2") for x in _shown)
    # Bot vừa hỏi khách lấy mẫu nào / màu nào: khách nói tên mẫu ("mẫu trắng đó shop") = chọn mẫu đó
    _asked_model = bool(re.search(r"ưng mẫu nào|lấy mẫu nào|chọn mẫu nào|mẫu số mấy|thích mẫu|mẫu nào để em|màu nào",
                                  last_bot_low))
    _asked_colour = bool(re.search(r"lấy màu nào|màu nào ạ\?|đen (?:\(b1\) )?hay trắng|mấy áo đen", last_bot_low))
    _ref_bw: List[str] = []
    # "lấy 1 đen 1 trắng", "lấy 2 đen": số ở đây là số lượng áo bóng rổ, không phải mẫu 1, mẫu 2
    if _bw and not selection.get("quan") and (_bong_ro_ctx or any(x[0] in ("B1", "B2") for x in _shown)):
        _cnt = {"đen": 0, "trắng": 0}
        _used: List[str] = []
        for _n, _w in re.findall(r"(?<!mẫu )(?<!mã )(?<!số )(?<!áo )\b(\d{1,2})\s*(?:cái\s+|áo\s+|chiếc\s+)?(?:màu\s+)?(đen|trắng)\b",
                                 _sel_low):
            _cnt[_w] += int(_n)
            _used.append(str(int(_n)))
        # chỉ khi bộ đọc mã đã hiểu nhầm các số này thành mẫu 1, 2 ("lấy áo bóng rổ 1 đen 1 trắng" đã đọc đúng rồi)
        if any(_cnt.values()) and sum(_cnt.values()) <= 10 and set(_used) <= set(selection["ao"]):
            _rest = list(selection["ao"])
            for _n in _used:
                if _n in _rest:
                    _rest.remove(_n)
            selection["ao"] = _rest + ["B1"] * _cnt["đen"] + ["B2"] * _cnt["trắng"]
            selection["so_luong"] = len(selection["ao"]) + len(selection["quan"])
            selection["so_ao_noi"] = len(selection["ao"])
            selection["hoi_mau"] = []
            _ref_bw = [c for c in ("B1", "B2") if c in selection["ao"]]

    no_codes = selection["so_luong"] == 0 and not selection["khong_ro"] and not selection.get("hoi_mau")
    sel_empty = no_codes and not mon_con_thieu(selection)

    # Khách đồng ý gặp nhân viên sau khi bot hỏi "anh cần gặp nhân viên thì em gọi liền nha?"
    if (hr.is_yes(_lower_msg) or hr.is_ack(_lower_msg)) and hr.offered_staff(last_bot_low):
        det_reply = hr.HANDOFF_REPLY
        handover = True

    # Bot vừa hiểu "lấy áo màu đen" là áo bóng rổ B1 (khách quảng cáo) mà khách nói "ko phải": bỏ áo bóng rổ khỏi giỏ,
    # gửi mẫu khác cho khách chọn
    _b_taken = bool(re.search(r"áo bóng rổ b[12] màu (?:đen|trắng) giá", last_bot_low))
    # "Ah ko cần ạh" sau câu mời lấy thêm 1 món là từ chối lấy thêm, không phải "không phải áo bóng rổ" (chat thật 05/12)
    if det_reply is None and (re.search(r"có phải (?:anh|chị) lấy áo bóng rổ", last_bot_low) or _b_taken) and (
            (hr.is_no(_lower_msg) and not _b_taken)
            or re.search(r"\b(?:không|ko|k|hông|hok)\s*(?:phải|fai|đúng)\b|\bnhầm\b|mẫu khác|cái khác",
                         _lower_msg)) and not re.search(r"\d", _lower_msg):
        det_reply = "Dạ vậy anh nhắn giúp em số mẫu ghi trên ảnh, hoặc chụp lại mẫu anh ưng gửi em nha?"
        if _b_taken:
            _gio_b = dict(profile.get("gio_hang") or {})
            _gio_b["ao"] = [c for c in _gio_b.get("ao") or [] if str(c).upper() not in ("B1", "B2")]
            profile["gio_hang"] = _gio_b
            customer_profile = profile
            if sender_id:
                try:
                    save_customer_profile(sender_id, gio_hang=_gio_b)
                except Exception:
                    pass
            if not has_sent_product_photos or all(i in _B_IMG.values() for i in _anh_last):
                det_reply = "Dạ vậy em gửi anh xem mẫu mới bên em, anh ưng mẫu nào nhắn em số mẫu ghi trên ảnh nha?"
                det_images = _new_model_images(None)  # mẫu mới nhất, không phải lại áo bóng rổ

    _yes = hr.is_yes(_lower_msg) or hr.is_ack(_lower_msg)
    if det_reply is None and _yes and hr.offered_more(last_bot_low):
        det_images = _album_images()
        det_reply = hr.view_more_reply(recent_bot)
    elif det_reply is None and _yes and "người thân hay bạn bè" in last_bot_low:
        det_reply = "Dạ người nhà anh cao nặng bao nhiêu để em chọn size cho chuẩn ạ?"

    # "lấy cái đó", "chốt luôn", hoặc "ok"/"có" sau câu "anh lấy luôn không ạ?": chốt đúng mẫu vừa xem
    vague_take = sel_empty and bool(re.search(r"\b(?:lấy|lay|chốt|chot|đặt)\b", _sel_low)) and bool(
        re.search(r"\b(?:đó|này|kia|luôn|lun|cả 2|cả hai|ca 2|hết|het)\b|(?:cái|mẫu|áo|bộ) nay\b"
                  r"|^\s*(?:ok\s+)?(?:lấy|chốt)\s*(?:nha|nhé|đi|ạ|e|em)?\s*$", _sel_low)) and "delivery" not in hr.faq_topics(_sel_low)
    yes_take = sel_empty and (hr.is_yes(_lower_msg) or hr.is_ack(_lower_msg)) and hr.offered_take(last_bot_low)
    if det_reply is None and (vague_take or yes_take):
        cand = list(dict.fromkeys(xem_codes or ad_codes))
        if cand:
            _bw_code = [{"đen": "B1", "trắng": "B2"}[w] for w in _bw]
            if len(cand) > 1 and len(_bw_code) == 1 and _bw_code[0] in cand:
                # "lấy mẫu trắng đó" sau ảnh B1, B2: khách đã nói màu, không hỏi lại "đen hay trắng" (chat QC 10/12 K1)
                _select(_bw_code)
            elif yes_take or len(cand) == 1 or re.search(r"cả 2|cả hai|ca 2|hết|het|tất cả|2 mẫu|2 cái", _sel_low):
                _select(cand)
                # "mẫu 46 có size L nha anh. Anh lấy luôn không ạ?" -> "ok": khách lấy đúng size vừa hỏi
                _sz_offer = re.search(r"\bsize (xl|s|m|l)\b", last_bot_low) if yes_take else None
                if _sz_offer and _sz_offer.group(1).upper() != known_size:
                    known_size = _sz_offer.group(1).upper()
                    if sender_id:
                        try:
                            save_customer_profile(sender_id, size_ao=known_size)
                        except Exception:
                            pass
            else:
                det_reply = hr.which_one_reply(cand)
                ma_vua_xem_new = cand

    # "cái màu trắng", "cái thứ 2": mẫu khách vừa được xem ảnh
    ref_codes = _resolve_picture_ref(_sel_low, _shown) if (det_reply is None and no_codes and _shown) else []
    if det_reply is None and no_codes and not ref_codes and _bw and (_bong_ro_ctx or (_bong_ro_seen and _asked_model)) and (
            _take_word or _asked_colour or _asked_model or _switch_b or _bare_colour
            or re.search(r"\b(?:cái|mẫu|áo|màu)\b", _sel_low)):
        ref_codes = [{"đen": "B1", "trắng": "B2"}[w] for w in _bw]
    _ref_note = ""
    if ref_codes:
        if _take_word or selection.get("so_ao_noi") or (_asked_colour and _bong_ro_ctx) or _switch_b or (
                _bare_colour and _bong_ro_ctx) or (_asked_model and len(ref_codes) == 1 and not is_q):
            _select(ref_codes, max(1, int(selection.get("so_ao_noi") or 1)) if len(ref_codes) == 1 else 1)
            _m_mau = re.search(r"\b(trắng|đen|kem|xám|xanh|đỏ|be|nâu|hồng|vàng|cam|tím)\b", _sel_low)
            _ref_note = f" màu {_m_mau.group(1)}" if _m_mau and len(ref_codes) == 1 else ""
            _ref_bw = [c for c in ref_codes if c in ("B1", "B2")]
        else:
            ma_vua_xem_new = ref_codes
            q = f"Anh lấy size {known_size} luôn không ạ?" if known_size else hr.pick("size", recent_bot)
            if len(ref_codes) == 1 and ref_codes[0] in ("B1", "B2"):
                _c = ref_codes[0]
                _sz = hr.asked_size(_lower_msg) if hr.asked_size(_lower_msg) != "XXL" else None
                if _PRICE_Q_RE.search(_lower_msg):
                    _first = (f"Dạ {hr.ten_bong_ro(_c)} cũng giá 150k + 30k ship nha anh." if hr.has_price_ladder(recent_bot[-6:])
                              else f"Dạ {hr.ten_bong_ro(_c)} giá:\n{hr.bang_gia('áo')}")
                else:
                    _first = (f"Dạ {hr.ten_bong_ro(_c)} còn {'size ' + _sz if _sz else 'đủ size'} nha anh"
                              + ("." if _price_said else ", giá 150k + 30k ship ạ."))
                if _sz:
                    q = f"Anh lấy size {_sz} luôn không ạ?"
                if _B_IMG[_c] not in _anh_last:
                    det_reply, det_images, det_follow = _first, [_B_IMG[_c]], q
                else:
                    det_reply = f"{_first}\n{q}"
            else:
                det_reply = f"Dạ {hr.ten_mau(ref_codes)} đó anh, còn đủ size nha.\n{q}"
    elif det_reply is None and no_codes and _take_word and _bw and not is_q:
        # "lấy áo màu đen" mà không biết mẫu nào
        _ctx = (has_sent_product_photos or _shown or ad_codes or xem_codes
                or (profile.get("gio_hang") or {}).get("ao") or (profile.get("gio_hang") or {}).get("quan"))
        if not _ctx and len(_bw) == 1:
            # Chưa xem ảnh nào trong đoạn chat (vd. vừa cập nhật bot mất lịch sử): áo bóng rổ là mẫu đen / trắng
            # đang chạy quảng cáo, gửi ảnh để khách xác nhận, không tự cho vào giỏ
            _code = "B1" if _bw[0] == "đen" else "B2"
            det_reply = f"Dạ có phải anh lấy {hr.ten_bong_ro(_code)} này không ạ?"
            det_images = [_B_IMG[_code]]
            ma_vua_xem_new = [_code]
        else:
            det_reply = f"Dạ màu {_bw[0]} bên em có nhiều mẫu lắm anh, anh nhắn giúp em số mẫu ghi trên ảnh nha?"

    # Áo bóng rổ chỉ có đen / trắng: khách chọn "kem", "xám"... thì nói thật, không bịa màu (chat thật 04/12)
    if det_reply is None and no_codes and not _bw and not ref_codes and _bong_ro_ctx:
        _oc = re.search(r"\b(kem|xám|xanh|đỏ|nâu|hồng|vàng|cam|tím|be)\b", _sel_low)
        if _oc and (len(_sel_low.split()) <= 4 or _take_word or "màu" in _sel_low):
            det_reply = hr.bong_ro_other_colour(_oc.group(1))

    # "lấy 1 cái màu đen" rồi "mẫu bóng rổ đó": màu khách đã nói ở tin trước
    if selection.get("hoi_mau"):
        # màu nói ngay trong tin này ("Mẩu trắng đó shop" + "Bóng rổ" gom 1 lượt, chat QC 10/12 K1) hoặc tin trước
        _prev_user = bo_dau(_sel_low)
        if bool(re.search(r"\bden\b", _prev_user)) == bool(re.search(r"\btrang\b", _prev_user)):
            _prev_user = bo_dau((prev_users[-1] if prev_users else "").lower())
        _den, _trang = bool(re.search(r"\bden\b", _prev_user)), bool(re.search(r"\btrang\b", _prev_user))
        if _den != _trang:
            selection["ao"].append("B1" if _den else "B2")
            selection["hoi_mau"] = []
            selection["so_luong"] = len(selection["ao"]) + len(selection["quan"])

    selection_missing = mon_con_thieu(selection)
    # "U1 quần 2": U1 không có nhưng Q2 có -> làm theo Q2, báo khách U1 không có
    _bad_codes = list(selection["khong_ro"]) if (selection["khong_ro"] and selection["so_luong"]
                                                  and not selection_missing and not selection.get("hoi_mau")) else []
    # Đơn đã lên rồi mà tin có cả mã sai: hỏi lại khách trước khi thêm vào đơn, không tự sửa đơn
    _hold_add = bool(_bad_codes) and bool(cart_info(customer_profile).get("da_len_don")) and det_reply is None
    if _hold_add:
        _valid = list(dict.fromkeys(selection["ao"] + selection["quan"]))
        _bad = ", ".join(x if x.startswith(("mẫu", "quần")) else f"mẫu {x}" for x in _bad_codes)
        det_reply = f"Dạ bên em không có {_bad} anh ơi.\nCòn {hr.ten_mau(_valid)} em thêm vào đơn cho mình nha?"
        ma_vua_xem_new = _valid
    # Ngay sau câu "để em kiểm tra đơn rồi báo": khách nói lại đơn cũ, không phải đặt đơn mới
    after_status = "kiểm tra đơn rồi báo" in last_bot_low
    is_availability = any(k in _lower_msg for k in _AVAILABILITY_KEYWORDS)
    _order_verb = bool(re.search(r"\b(?:lấy|lay|chốt|chot|đặt|dat|thêm|them|order)\b", _sel_low))
    # Câu HỎI có nhắc mã ("mẫu 46 có size S ko", "46 bao nhiêu") chưa phải là chốt mua
    code_question = bool(selection["so_luong"] and is_q and not _order_verb and not hr.is_size_change(_lower_msg))
    if code_question and re.search(r"\bsize\b|\bsz\b|\bcòn\b|\bcó\b", _lower_msg):
        is_availability = True
    has_sel = bool(selection["so_luong"] or selection_missing or selection["khong_ro"] or selection.get("hoi_mau"))
    is_selection = (
        has_sel
        and det_reply is None
        and not after_status
        and not is_view_request(_sel_low)
        and not is_availability
        and not code_question
        # "mua 3 cái có bớt ko": hỏi giá, chưa chọn mẫu nào
        and not (selection["so_luong"] == 0 and not selection["khong_ro"] and not selection.get("hoi_mau") and is_q)
    )

    # ---------------------------------------------------------------- giỏ hàng + thông tin giao hàng
    # Giỏ hàng: cộng dồn các mẫu khách chọn qua nhiều tin ("quần 4" rồi "thêm áo 46" = 2 món)
    _b_new = sorted(set(str(c).upper() for c in selection["ao"] + selection["quan"])) if is_selection else []
    if _switch_b and len(_b_new) == 1 and _b_new[0] in ("B1", "B2") and _b_new[0] not in _old_b:
        # đổi màu giữ nguyên số áo đã chọn ("2 áo trắng" rồi "đổi qua đen đi" = 2 áo đen)
        _select(_b_new, max(len(_old_b), selection["so_luong"]))
        cart = merge_cart(customer_profile, selection, _sel_low + " đổi")
    else:
        cart = merge_cart(customer_profile, selection if is_selection else {"ao": [], "quan": []}, _sel_low if is_selection else "")
    cart["so_luong"] = len(cart["ao"]) + len(cart["quan"])
    info_old = cart_info(customer_profile)
    info = dict(info_old)
    if msg_phone:
        info["sdt"] = msg_phone
    if msg_addr:
        info["dia_chi"] = msg_addr
    note_changed = False
    if note_new and hr._ad(note_new) not in hr._ad(info_old.get("ghi_chu") or ""):
        info["ghi_chu"] = f"{info_old['ghi_chu']}; {note_new}" if info_old.get("ghi_chu") else note_new
        note_changed = True
    contact_changed = bool((msg_phone and msg_phone != info_old["sdt"]) or (msg_addr and msg_addr != info_old["dia_chi"]))
    cart_total_k = tinh_gia(cart["so_luong"])["tong_tien"] // 1000 if cart["so_luong"] else 0
    if sender_id and (is_selection or msg_phone or msg_addr or note_changed):
        try:
            save_customer_profile(sender_id, gio_hang={
                "ao": cart["ao"], "quan": cart["quan"], "luc": _now_str(),
                "sdt": info["sdt"], "dia_chi": info["dia_chi"], "da_len_don": info["da_len_don"],
                "ghi_chu": info.get("ghi_chu") or "",
            })
        except Exception:
            pass
    placed_before = order_already_placed(info, cart, known_size)
    sel_clear = not (selection_missing or (selection["khong_ro"] and not _bad_codes) or selection.get("hoi_mau"))
    codes_now = list(dict.fromkeys(selection["ao"] + selection["quan"]))
    n_noi = int(selection.get("so_ao_noi") or 0) + int(selection.get("so_quan_noi") or 0)
    order_ok = False
    tool_calls_made: List[str] = []

    def next_q() -> str:
        """Câu hỏi bước tiếp theo hợp ngữ cảnh ("" = không hỏi gì)."""
        if placed_before or order_ok:
            return ""
        if not known_size and not known_weight and known_height:
            return "Anh nặng bao nhiêu ký để em chọn size chuẩn ạ?"
        if cart["so_luong"]:
            kind = hr.question_kind(info, known_size, has_measure)
            if kind == "address_more":
                return hr.addr_missing_question(info["dia_chi"])
            return hr.pick(kind, recent_bot) if kind else ""
        if not known_size and not has_measure:
            return hr.pick("size", recent_bot)
        return hr.pick("colour" if bong_ro_focus else "model", recent_bot)

    _B_PHOTOS = [_B_IMG["B1"], _B_IMG["B2"]]
    # Lần đầu gửi ảnh áo bóng rổ: gửi kèm 2 ảnh ghép mẫu mới để khách thấy nhiều mẫu, dễ lấy 2 món
    # (kyle 05/12: "tôi muốn gửi 2 cái mẫu mới kia để có nhiều mẫu")
    _B_FIRST = _B_PHOTOS + [i for i in _new_model_images(None) if i not in _B_PHOTOS]

    _short_first = bool(getattr(settings, "AD_FIRST_REPLY_SHORT", True))
    _ten = hr.ten_goi(customer_name)

    def _bong_ro_first(lead: str, follow: Optional[str] = None, photos: bool = False) -> None:
        """Lần đầu khách hỏi áo bóng rổ.
        AD_FIRST_REPLY_SHORT (mặc định): như chủ shop nhắn tay, chữ ngắn đúng câu khách hỏi, rồi ảnh B1 B2 + 2 ảnh mẫu mới,
        rồi câu hỏi tiếp. (Trước 06/12 bản ngắn để ảnh tới lúc báo size: sáng 06/12 5 khách không nhận ảnh nào vì chưa
        gửi cao nặng; kyle: "bot trả lời ok rồi nhưng ko có gửi hình ảnh cho khách".)
        Tắt: trả lời + bảng giá + ảnh B1 B2 + 2 ảnh mẫu mới, rồi mới hỏi."""
        nonlocal det_reply, det_images, det_follow, ma_vua_xem_new
        if _short_first:
            det_reply = lead
            det_images = list(_B_FIRST)
            det_follow = next_q() or hr.pick("colour", recent_bot) if follow is None else follow
            ma_vua_xem_new = ["B1", "B2"]
            return
        det_reply = hr.bong_ro_with_photos(lead)
        det_images = list(_B_FIRST)
        det_follow = next_q() or hr.pick("colour", recent_bot)
        ma_vua_xem_new = ["B1", "B2"]

    # ================================================================ CODE TRẢ LỜI (theo thứ tự ưu tiên)
    # 0a. Khách bấm nút cân nặng ("60-72kg") hoặc "Chưa biết size" (nút dưới câu hỏi cao nặng)
    if det_reply is None and _btn:
        det_reply = f"{hr.size_button_reply(_btn[0], _btn[1], goi)}\n" \
                    f"{next_q() or hr.pick('colour' if bong_ro_focus else 'model', recent_bot)}"
    elif det_reply is None and hr.is_size_unknown(_lower_msg):
        det_reply = f"Dạ {goi} cho em xin chiều cao cân nặng, em chọn size chuẩn cho {goi} nha?"

    # 0. Khách nhắc lại đơn cũ ngay sau khi bot nói sẽ kiểm tra đơn
    if det_reply is None and after_status and (has_sel or msg_phone or msg_addr):
        det_reply = hr.order_followup_reply()
        need_owner = True

    # 1. TỰ LÊN ĐƠN: đủ giỏ + size + SĐT + địa chỉ thì code tự tạo đơn (không phụ thuộc AI)
    if (det_reply is None and cart["so_luong"] and sel_clear and known_size and info["sdt"] and info["dia_chi"]
            and hr.addr_complete(info["dia_chi"]) and (not placed_before or contact_changed or note_changed)):
        size_quan = profile.get("size_quan")
        if known_weight:
            try:
                _qm = re.search(r'Quần\s*([SMLX]+)', tinh_size(known_weight, known_height).get("size", ""))
                size_quan = _qm.group(1) if _qm else size_quan
            except Exception:
                pass
        size_quan = size_quan or known_size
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
                ghi_chu=info.get("ghi_chu") or "",
            )
        except Exception as ex:
            logger.error(f"Auto order failed: {ex}")
            res_order = {"success": False}
        if isinstance(res_order, dict) and res_order.get("success"):
            order_ok = True
            tool_calls_made.append("tao_don_hang")
            det_reply = hr.order_reply(cart, cart_total_k, known_size, size_quan if cart["quan"] else None, info,
                                       updated=bool(info["da_len_don"]), goi=goi)
            if note_changed and placed_before and not contact_changed:
                det_reply = hr.note_reply(note_new, order_done=True, goi=goi)
            elif _switch_b and info["da_len_don"]:
                det_reply = det_reply.replace("em cập nhật đơn", "em đổi màu áo, cập nhật đơn", 1)

    # 1a. "Đừng up-sale a nữa :))": xin lỗi, không mời thêm nữa, hỏi tiếp bước đang dở (chat thật 05/12)
    if det_reply is None and hr.is_upsell_complaint(_lower_msg) and not is_selection:
        if sender_id:
            try:
                save_customer_profile(sender_id, khong_moi_them=True)
            except Exception:
                pass
        _nq = next_q()
        det_reply = f"Dạ em xin lỗi {goi} 😅 em không mời thêm nữa ạ." + (
            f"\n{_nq}" if _nq else ("" if placed_before else f"\n{hr.pick('model', recent_bot)}"))

    # 1b. Ghi chú giao hàng khi đơn chưa đủ thông tin (hoặc chưa rõ khách muốn ghi gì)
    if det_reply is None and note_asked:
        if not note_new:
            det_reply = f"Dạ {goi} muốn em ghi chú gì cho shipper ạ?"
        elif not note_changed and placed_before:
            det_reply = f"Dạ em ghi chú vào đơn rồi nha {goi}, shipper tới sẽ thấy ạ, em cảm ơn {goi} ❤️"
        else:
            _nq = next_q()
            det_reply = hr.note_reply(note_new, order_done=placed_before and not _nq, goi=goi) + (f"\n{_nq}" if _nq else "")

    # 1c. "sao k có mẫu bóng rổ nãy nhỉ", "mẫu bóng rổ đâu" (chat BMăng 05/12, kyle gửi lại ảnh "Mẫu b1 b2 á a")
    if det_reply is None and re.search(r"bóng rổ|bong ro", _lower_msg) and re.search(
            r"đâu|sao (?:k|ko|không|hông) (?:có|thấy)|(?:k|ko|không|hông|chưa) thấy|xem lại|gửi lại|cho xem", _lower_msg):
        det_reply = "Dạ mẫu bóng rổ là B1 màu đen với B2 màu trắng đây anh nha."
        det_images = [_B_IMG["B1"], _B_IMG["B2"]]
        det_follow = next_q() or hr.pick("colour", recent_bot)
        ma_vua_xem_new = ["B1", "B2"]

    # 1d. Xin ảnh thực tế / feedback / review (chat thật 12/12: bot gửi lại cả album "hơn 50 mẫu", GPT bịa
    # "em gửi anh ảnh thực tế đây ạ" mà không gửi). Áo bóng rổ: nói như kyle nhắn tay; mẫu khác / hỏi lần 2: báo chủ shop
    if det_reply is None and not msg_phone and not msg_addr and not (_take_word and is_selection) \
            and hr.is_real_photo_request(_lower_msg):
        _cart_codes = {str(c).upper() for c in cart["ao"] + cart["quan"]}
        _ask_codes = {str(c).upper() for c in codes_now}
        _about_b = bool(_ask_codes) and _ask_codes <= {"B1", "B2"} or (
            not _ask_codes and (bool(_cart_codes) and _cart_codes <= {"B1", "B2"} or (
                not _cart_codes and (_bong_ro_ctx or bong_ro_focus))))
        _said_real = any(re.search(r"chưa có feedback|ảnh khách mặc thật|ảnh thật mẫu", t.lower()) for t in recent_bot)
        if _about_b and not _said_real:
            _nq = next_q()
            det_reply = hr.real_photo_reply(goi, order_done=placed_before) + (f"\n{_nq}" if _nq else "")
        else:
            det_reply = hr.REAL_PHOTO_AGAIN_REPLY if _said_real else hr.REAL_PHOTO_OWNER_REPLY
            need_owner = True

    # 1e. "Đây b", "Ảnh b gửi đó" ngay sau khi khách gửi ảnh (chat thật 12/12, khách gửi lại ảnh áo B2 của shop,
    # GPT nói "bên em không có mẫu này"): bot không thấy ảnh, không đoán, báo chủ shop
    _recent_img = any(u.startswith("[Khách gửi ảnh") for u in prev_users[-2:])
    _recent_img_any = _recent_img or "[Khách gửi ảnh" in "\n".join(prev_users[-3:])
    if det_reply is None and not msg_phone and not msg_addr and not codes_now and hr.is_photo_deictic(_lower_msg) and (
            _recent_img or re.search(r"(?<!\w)(?:gửi|gởi|gui|đăng|dang)(?!\w)", _lower_msg)):
        det_reply = hr.PHOTO_DEICTIC_WAIT_REPLY if "báo chủ shop xem mẫu này" in last_bot_low else hr.PHOTO_DEICTIC_OWNER_REPLY
        need_owner = True

    # 2. Khách chọn mẫu: báo đúng giỏ + giá do code đếm
    if det_reply is None and is_selection:
        if (not sel_clear and bong_ro_focus and selection_missing and not selection["ao"] and not selection["quan"]
                and not selection["khong_ro"] and not selection.get("hoi_mau") and not selection.get("so_quan_noi")):
            # "Cho mình 1 áo với" từ quảng cáo áo bóng rổ: hỏi đen hay trắng, không hỏi "mẫu số mấy" (chat thật 04/12)
            det_reply = hr.bong_ro_ask_colour(selection_missing, tinh_gia(selection_missing)["tong_tien"] // 1000,
                                              with_price=not _price_said)
            ma_vua_xem_new = ["B1", "B2"]
            if not has_sent_product_photos:
                det_images = list(_B_FIRST)
        elif (not sel_clear and selection.get("hoi_mau") and not selection["ao"] and not selection["quan"]
              and not cart["so_luong"] and not has_sent_product_photos and (_PRICE_Q_RE.search(_lower_msg) or is_q)):
            # "áo bóng rổ bao nhiêu", "áo bóng rổ còn không" (khách mới): trả lời giá như quảng cáo + ảnh, rồi hỏi
            # (trước đây chỉ hỏi "lấy màu nào" mà không báo giá)
            _sz_q = hr.asked_size(_lower_msg) if hr.asked_size(_lower_msg) != "XXL" else None
            _bong_ro_first((hr.PRICE_FIRST if _short_first else hr.BONG_RO_PRICE) if _PRICE_Q_RE.search(_lower_msg)
                           else f"Dạ áo bóng rổ {'có size ' + _sz_q if _sz_q else 'còn đủ size S, M, L, XL'} nha anh.")
        elif not sel_clear:
            det_reply = hr.unclear_reply(selection, cart, selection_missing, _lower_msg)
            if selection.get("hoi_mau"):
                ma_vua_xem_new = ["B1", "B2"]
                det_images = [i for i in (_B_IMG["B1"], _B_IMG["B2"]) if i not in (profile.get("anh_gan_nhat") or [])]
                if not has_sent_product_photos:
                    det_images = list(_B_FIRST)
        elif placed_before:
            det_reply = f"Dạ {hr.mo_ta_gio(cart)} em lên đơn cho anh rồi nha, hàng tới trong 1-4 ngày ạ, em cảm ơn anh ❤️"
        else:
            det_reply = hr.selection_reply(cart, cart_total_k, known_size, has_measure, info, recent_bot,
                                           already_upsold=_upsold)
            if not cart["quan"] and re.search(r"(?:có|co|còn|con|xem|thêm|them)\s*(?:quần|quan|short)|(?:quần|quan|short)\s*(?:nào|nao|gì|gi|ko|không|khong|k)\b", _lower_msg):
                det_reply = f"{det_reply.split(chr(10))[0]}\nBên em có quần short, em gửi anh xem, anh ưng quần số mấy ạ?"
                det_images = list(ALL_ANH_QUAN)
            elif is_q:
                faq = hr.answer_policy_question(_lower_msg, recent_bot)
                if faq and faq != hr.OWNER_REPLY:
                    lines = det_reply.split("\n")
                    extra = faq[3:] if faq.startswith("Dạ ") else faq
                    det_reply = "\n".join([lines[0] + " " + hr.upper_first(extra)] + lines[1:])

    if det_reply is not None and _bad_codes and (order_ok or is_selection) and det_reply.startswith("Dạ "):
        bad = ", ".join(x if x.startswith(("mẫu", "quần")) else f"mẫu {x}" for x in _bad_codes)
        det_reply = f"Dạ bên em không có {bad} anh ơi, {hr.lower_first(det_reply[3:])}"
    if det_reply is not None and is_selection and len(codes_now) == 1 and codes_now[0] in _ref_bw:
        det_reply = det_reply.replace(f"áo {codes_now[0]}", hr.ten_bong_ro(codes_now[0]), 1)
        # Khách chọn màu mà chưa thấy ảnh áo đó trong chat (khách quảng cáo nhắn luôn "lấy áo màu đen"): gửi kèm ảnh
        # để khách thấy đúng áo mình chọn, rồi mới hỏi tiếp
        if not det_images and _B_IMG[codes_now[0]] not in _anh_last and "\n" in det_reply:
            _head, _q = det_reply.split("\n", 1)
            det_reply, det_images, det_follow = _head, [_B_IMG[codes_now[0]]], _q
    elif det_reply is not None and _ref_note and is_selection and len(codes_now) == 1:
        det_reply = det_reply.replace(f"áo {codes_now[0]}", f"áo {codes_now[0]}{_ref_note}", 1)

    # 3. Khách gửi SĐT / địa chỉ: ghi nhận, hỏi đúng phần còn thiếu
    if det_reply is None and (msg_phone or msg_addr):
        det_reply = hr.contact_reply(bool(msg_phone), bool(msg_addr), cart["so_luong"], info, known_size, has_measure, recent_bot)
        if placed_before:
            det_reply = f"Dạ em cập nhật {('sđt' if msg_phone else 'địa chỉ')} cho đơn của anh rồi nha."

    # 4a. "mẫu 46 có màu trắng ko": màu của từng mẫu shop chưa công bố -> hỏi chủ shop, không đoán
    if det_reply is None and codes_now and is_q and re.search(r"màu (?:gì|nào|khác)|mấy màu|có màu|màu (?:đen|trắng|xám|xanh|đỏ|be|kem|nâu)", _lower_msg) \
            and not set(codes_now) <= {"B1", "B2"}:
        det_reply = f"Dạ màu của {hr.ten_mau(codes_now)} em hỏi lại chủ shop rồi báo anh ngay nha."
        ma_vua_xem_new = codes_now

    # 4b. "áo bóng rổ còn không": áo bóng rổ chỉ có đen (B1), trắng (B2) -> trả lời luôn, gửi ảnh nếu khách chưa xem
    if det_reply is None and selection.get("hoi_mau") and is_availability:
        _sz = hr.asked_size(_lower_msg)
        if not has_sent_product_photos and not cart["so_luong"]:
            # khách mới: trả lời + giá như quảng cáo + ảnh đen, trắng và 2 ảnh mẫu mới, rồi hỏi tiếp
            _bong_ro_first(f"Dạ áo bóng rổ còn {'size ' + _sz if _sz else 'đủ size'} nha anh.")
        else:
            det_reply = (f"Dạ áo bóng rổ còn {'size ' + _sz if _sz else 'đủ size'} nha anh, có màu đen (B1) với trắng (B2), "
                         f"anh lấy màu nào ạ?")
            ma_vua_xem_new = ["B1", "B2"]
            det_images = [i for i in (_B_IMG["B1"], _B_IMG["B2"]) if i not in (profile.get("anh_gan_nhat") or [])]

    # 4. "mẫu 46 còn ko", "mẫu 46 có size S ko"
    if det_reply is None and is_availability and codes_now:
        det_reply = hr.availability_reply(hr.ten_mau(codes_now), hr.asked_size(_lower_msg), known_size, recent_bot)
        ma_vua_xem_new = codes_now

    # 5. "cho a xem mẫu 8": gửi đúng ảnh mẫu đó
    if det_reply is None and is_view_request(_sel_low) and codes_now and _code_images(selection):
        det_images = _code_images(selection)
        det_reply = hr.view_code_reply(hr.ten_mau(codes_now), known_size, recent_bot, order_done=placed_before)
        if selection["khong_ro"]:
            det_reply = f"Dạ bên em không có {', '.join(selection['khong_ro'])} ạ, " + hr.lower_first(det_reply[4:])
        ma_vua_xem_new = codes_now

    # 6. "46 bao nhiêu", "mẫu 46 giá sao", "46 với 47 khác nhau sao"
    if det_reply is None and code_question:
        ma_vua_xem_new = codes_now
        if _PRICE_Q_RE.search(_lower_msg):
            det_reply = hr.code_price_reply(hr.ten_mau(codes_now), known_size, recent_bot)
        elif len(codes_now) >= 2 and re.search(
                r"khác nhau|khác gì|khác sao|so sánh|cái nào (?:đẹp|hơn|ok)|mẫu nào (?:đẹp|hơn|ok)|nên (?:lấy|chọn|mua) (?:cái|mẫu) nào",
                _lower_msg) and _code_images(selection):
            det_images = _code_images(selection)
            det_reply = f"Dạ em gửi anh ảnh {hr.ten_mau(codes_now)} để anh so cho dễ nha.\nAnh ưng mẫu nào hơn ạ?"
        else:
            full_messages.append({"role": "system", "content": (
                f"Khách đang HỎI về {mo_ta_ma_chon(selection)} (mẫu có thật, còn đủ size), chưa chốt mua. "
                f"Trả lời đúng câu khách hỏi, giá 1 món 150k + 30k ship. Không tự nói màu hay chi tiết mẫu mà em không biết."
                + ("" if known_size or known_weight else " Câu hỏi cuối: xin chiều cao cân nặng (không hỏi khách chọn size nào)."))})

    # 7. "k thấy hình": gửi lại đúng ảnh lần trước
    if det_reply is None and is_missing_photos_complaint(_lower_msg):
        det_images = list(profile.get("anh_gan_nhat") or []) or _new_model_images(customer_profile)
        det_reply = hr.resend_photos_reply(recent_bot)

    # 8. Số đo / hỏi size ("m8 80kg", "a 58kg mặc L đc ko", "M6 120kg có size k")
    asked = hr.asked_size(_lower_msg)
    fit_q = bool(re.search(r"vừa|mặc|rộng|chật|hợp|size gì|size nào|size mấy|sz gì|cỡ nào|size bao nhiêu", _lower_msg)) \
        and not re.search(r"\bcòn\b|hết hàng|có sẵn", _lower_msg)
    which_size_q = bool(re.search(r"size gì|size nào|size mấy|sz gì|cỡ nào|size bao nhiêu|mặc size", _lower_msg))

    def _size_answer(w: float, h: Optional[float]) -> str:
        sz = tinh_size(w, h)
        if sz.get("het_size"):
            return hr.over_size_reply(w, h, MAX_CAN_NANG_KG)
        if w < MIN_CAN_NANG_KG:
            return hr.under_size_reply(w, h, MIN_CAN_NANG_KG)
        ao_m = re.search(r'Áo\s*([SMLX]+)', sz.get("size", ""))
        quan_m = re.search(r'Quần\s*([SMLX]+)', sz.get("size", ""))
        ao = ao_m.group(1) if ao_m else (known_size or "M")
        # khách đã chọn áo mà chưa lấy quần (RC 09/12 "mẫu 4" rồi "1m70 65kg"): chỉ báo size áo, không nhắc "quần M"
        # chỉ báo size quần khi khách có nhắc quần (chat QC 10/12 K1: xem áo mà bot báo "áo XL, quần XL")
        _quan_talk = any(re.search(r"quần|quàn|\bquan\b|short", str(u).lower()) for u in list(prev_users) + [_lower_msg])
        _show_quan = not asked and not bong_ro_focus and not (cart["so_luong"] and not cart["quan"]) \
            and (_quan_talk or bool(cart["quan"]))
        return hr.size_reply(w, h, ao, quan_m.group(1) if quan_m else None, _show_quan,
                             cart if cart["so_luong"] else {"ao": [], "quan": []}, info, recent_bot, asked=asked,
                             viewing=(ma_vua_xem_new or xem_codes) if not placed_before else None,
                             model_kind="colour" if bong_ro_focus else "model")

    if det_reply is None and _w_now and (is_measurement_only(_lower_msg) or fit_q or which_size_q
                                          or re.search(r"\bsize\b|\bsz\b|\bsai\b", _lower_msg) or not is_q):
        det_reply = _size_answer(_w_now, _h_now or known_height)
        _first = det_reply.split("\n")[0]
        if any(_first in t for t in recent_bot[-2:]) and known_size:
            # Khách gửi lại đúng số đo vừa gửi: xác nhận ngắn thay vì đọc lại y chang
            q = next_q() or hr.pick("model", recent_bot)
            det_reply = f"Dạ vâng, em ghi {hr.fmt_w(_w_now)} rồi nha anh, mình mặc size {known_size} ạ.\n{q}"
    elif det_reply is None and not _w_now and known_weight and fit_q and (asked or which_size_q) and not _habit:
        det_reply = _size_answer(known_weight, known_height)
    elif det_reply is None and _h_now and not _w_now and known_weight:
        # "a 102kg" rồi "cao m93 . số đo như này ha em?": ghép chiều cao mới với cân nặng đã có (chat thật 04/12)
        det_reply = _size_answer(known_weight, _h_now)
    elif det_reply is None and not _w_now and not known_weight and re.search(
            r"\bnên (?:mặc|lấy|chọn|mua)|mặc size (?:nào|gì|mấy)|lấy size (?:nào|gì|mấy)|chọn size|"
            r"size (?:nào|gì|mấy) (?:cho )?(?:vừa|hợp|đẹp|chuẩn)", _lower_msg):
        det_reply = hr.ask_measure_for_size(asked)
    elif det_reply is None and not _w_now and not known_weight and fit_q and asked:
        faq = hr.answer_policy_question(_lower_msg, recent_bot)
        det_reply = hr.ask_measure_for_size(asked, lead=faq if faq and faq != hr.OWNER_REPLY else "")
    elif det_reply is None and _h_now and not _w_now and not known_weight and (
            fit_q or which_size_q or re.search(r"\bsize\b|\bsz\b|\bvừa\b", _lower_msg) or is_measurement_only(_lower_msg)):
        det_reply = f"Dạ {hr.fmt_h(_h_now)} thì anh nặng bao nhiêu ký để em chọn size chuẩn cho mình ạ?"
    elif det_reply is None and is_measurement_only(_lower_msg) and re.search(r"\d", _lower_msg) \
            and re.search(r"kg|kí|ký|jg|cân|cao|nặng|\d{3}", _lower_msg):
        # Gửi số đo nhưng đọc không ra (vd "1620kg"): hỏi lại, không đoán
        det_reply = "Dạ anh gửi lại giúp em chiều cao cân nặng theo kiểu 1m70 65kg được không ạ?"

    if det_reply is not None and _w_now and bong_ro_focus and not det_images and not has_sent_product_photos \
            and not cart["so_luong"] and "\n" in det_reply and "vừa đẹp" in det_reply.split("\n")[0]:
        # "1m70 65kg" / "170 65" trả lời lời chào quảng cáo: báo size, gửi ảnh B1 B2 kèm giá, rồi hỏi màu
        _head, _, _tail = det_reply.rpartition("\n")
        if _short_first:
            # Như chủ shop: "Dạ a Măng mặc size XL bên e đẹp đó a", rồi gửi ảnh (dài áo chỉ nói khi khách hỏi)
            _sz_m = re.search(r"\báo (S|M|L|XL)\b", _head)
            det_reply = hr.size_first_reply(_head, _sz_m.group(1) if _sz_m else "", _ten)
        else:
            det_reply = hr.bong_ro_with_photos(_head)
        det_images = list(_B_FIRST)
        det_follow = _tail
        ma_vua_xem_new = ma_vua_xem_new or (["B1", "B2"] if not xem_codes else None)
    if det_reply is not None and _w_now and not det_images and not has_sent_product_photos and not cart["so_luong"] \
            and not xem_codes and not ad_codes and not ma_vua_xem_new and det_reply.endswith(tuple(hr.QUESTIONS["model"])):
        det_reply = det_reply.rsplit("\n", 1)[0] + "\nEm gửi anh 2 mẫu mới nhất nha, anh ưng mẫu nào ạ?"
        det_images = _new_model_images(customer_profile)

    # 9. Đổi size / báo size ("đổi sang M được ko", "size L nha")
    if det_reply is None and no_2xl:
        det_reply = "Dạ bên em không có 2XL anh ơi, size lớn nhất là XL, mặc vừa tới 105kg nha."
        _q = next_q() if not known_weight else ""
        det_reply += f"\n{_q}" if _q else "\nAnh lấy size XL luôn không ạ?"
    if det_reply is None and size_now and _habit == size_now:
        _rec = None
        if known_weight:
            try:
                _rm = re.search(r'Áo\s*([SMLX]+)', tinh_size(float(known_weight), known_height).get("size", ""))
                _rec = _rm.group(1) if _rm else None
            except Exception:
                _rec = None
        det_reply = f"{hr.size_habit_reply(size_now, _rec, goi)}\n" \
                    f"{next_q() or hr.pick('colour' if bong_ro_focus else 'model', recent_bot)}"
    if det_reply is None and size_now:
        if cart["so_luong"]:
            q = next_q()
            det_reply = hr.size_change_reply(size_now, _lower_msg) + (f"\n{q}" if q else "")
        else:
            det_reply = f"Dạ em ghi size {size_now} cho anh rồi nha.\n{next_q() or hr.pick('model', recent_bot)}"

    # 9b. "mình muốn mặc áo rộng chút": lên 1 size (XL là size lớn nhất), rồi hỏi tiếp bước đang dở (chat thật 04/12)
    if det_reply is None and re.search(r"(?:muốn|thích|mặc|lấy|cho)\s+(?:áo\s+|size\s+|form\s+)?rộng|rộng (?:chút|xíu|tí|hơn)",
                                       _lower_msg) and not re.search(r"rộng\s*(?:không|ko|k|hông|hok)\b|có rộng", _lower_msg):
        _up = {"S": "M", "M": "L", "L": "XL"}.get(known_size or "")
        if _up:
            known_size = _up
            if sender_id:
                try:
                    save_customer_profile(sender_id, size_ao=_up)
                except Exception:
                    pass
            _first = f"Dạ vậy em lấy lên size {_up} cho anh mặc rộng thoải mái nha."
        elif known_size == "XL":
            _first = "Dạ XL là size lớn nhất bên em rồi anh, áo form oversize nên anh mặc XL là rộng thoải mái ạ."
        else:
            _first = "Dạ áo form oversize nên mặc rộng sẵn rồi anh."
        _q = next_q()
        det_reply = f"{_first}\n{_q}" if _q else _first

    # 10. Hỏi đơn đã đặt / in theo yêu cầu: báo chủ shop
    if det_reply is None:
        sp = hr.special_reply(_lower_msg)
        if sp:
            det_reply = sp
            need_owner = True

    # 11. "bot hả": nói thật là trợ lý tự động, hỏi có cần gặp nhân viên không
    if det_reply is None and hr.is_bot_question(_lower_msg):
        det_reply = hr.bot_question_reply()

    # 12. Hỏi thứ shop không bán
    if det_reply is None and hr.asks_not_sold(_lower_msg):
        det_reply = hr.not_sold_reply(has_sent_product_photos, recent_bot)
        if not has_sent_product_photos:
            det_images = _new_model_images(customer_profile)

    # 12b. Đổi địa chỉ / sđt
    if det_reply is None and hr.change_contact_kind(_lower_msg):
        det_reply = hr.change_contact_reply(hr.change_contact_kind(_lower_msg), placed_before)
    # "Bạn đổi lại giup minh" chưa nói đổi gì (chat thật 05/12): hỏi lại, không để AI đoán
    if det_reply is None and (cart["so_luong"] or placed_before) and not is_selection and not size_now and not _bw \
            and re.search(r"(?<!\w)(?:đổi|doi|sửa|sua)(?!\w)", _lower_msg) and len(_lower_msg.split()) <= 8:
        det_reply = f"Dạ được {goi}, {goi} muốn đổi màu, size hay địa chỉ ạ?"

    # 13. Chào ("ib", "?", "ok" là tin đầu tiên cũng chào như bình thường)
    _first_contact = not recent_bot
    if det_reply is None and (hr.is_greeting(_lower_msg) or hr.is_ad_template(_lower_msg) or (_first_contact and (
            hr.is_ping(_lower_msg) or hr.is_ack(_lower_msg) or hr.is_slow_complaint(_lower_msg)))):
        if not has_sent_product_photos and not recent_bot and bong_ro_focus and _short_first:
            _bong_ro_first(hr.photo_greeting(_ten, hello=True), follow=hr.ASK_MEASURE)
        elif not has_sent_product_photos and not recent_bot and bong_ro_focus:
            _bong_ro_first(hr.BONG_RO_HELLO)
        elif not has_sent_product_photos and not recent_bot:
            first = (settings.WELCOME_TEXT or "").split("\n")[0].strip() or "Dạ em chào anh, em gửi anh 2 mẫu mới nhất nha"
            det_reply = f"{first}\n{hr.pick('model' if (known_size or has_measure) else 'size', recent_bot)}"
            det_images = _new_model_images(customer_profile)
        else:
            det_reply = hr.greeting_reply(recent_bot)

    # 14. "tư vấn cho mình với"
    if det_reply is None and hr.is_advice(_lower_msg) and bong_ro_focus and not has_sent_product_photos and _short_first:
        # "Tư vấn size cho mình" (nút quảng cáo): chào tên + ảnh mẫu + xin cao nặng. Bấm luôn nút "Giá bao nhiêu" thì báo giá
        if _PRICE_Q_RE.search(_lower_msg):
            _bong_ro_first(hr.PRICE_FIRST)
        elif has_measure or known_size:
            _bong_ro_first(hr.BONG_RO_SIZES)
        else:
            _bong_ro_first(hr.photo_greeting(_ten), follow=hr.ASK_MEASURE)
    if det_reply is None and hr.is_advice(_lower_msg) and bong_ro_focus and not has_sent_product_photos:
        _bong_ro_first(hr.BONG_RO_SIZES)
    if det_reply is None and hr.is_advice(_lower_msg):
        det_reply = hr.advice_reply(known_size, has_measure, recent_bot, not has_sent_product_photos)
        if bong_ro_focus and det_reply.endswith(tuple(hr.QUESTIONS["model"])):
            det_reply = det_reply.rsplit("\n", 1)[0] + "\n" + hr.pick("colour", recent_bot)
        if not has_sent_product_photos:
            det_images = _new_model_images(customer_profile)

    # 14b. "mình muốn mua hàng" (chưa nói mẫu, size): chưa gửi ảnh thì gửi ảnh mẫu rồi hỏi số mẫu + cao nặng.
    # Chat QC 06-07/12: tin này rơi xuống GPT, GPT hỏi "ưng mẫu nào" mà khách chưa thấy ảnh nào.
    if det_reply is None and hr.is_buy_intent(_lower_msg) and not codes_now and not size_now and not has_sel \
            and not msg_phone and not _PRICE_Q_RE.search(_lower_msg):
        _for_other = hr.buys_for_other(_lower_msg)
        _need_size = _for_other or not (known_size or has_measure)
        _yn_q = bool(re.search(r"\b(?:được|đc|dc)\s+(?:không|ko|k|hông)\b", _lower_msg))  # "mua tặng bạn được không"
        if cart["so_luong"]:
            q = next_q()
            if q:
                det_reply = f"Dạ em lên đơn cho {goi} liền nha.\n{q}"
        elif not has_sent_product_photos:
            lead = f"Dạ được {goi}, em gửi {goi} mẫu áo bên em nha." if _yn_q \
                else hr.photo_greeting(_ten, hello=True) if (not recent_bot and goi == "anh") \
                else f"Dạ vâng {goi}, em gửi {goi} mẫu áo bên em nha."
            if bong_ro_focus:
                _bong_ro_first(lead, follow=hr.buy_intent_question(goi, _need_size, bong_ro=True, for_other=_for_other))
            else:
                det_reply = lead
                det_images = _new_model_images(customer_profile)
                det_follow = hr.buy_intent_question(goi, _need_size, for_other=_for_other)
        else:
            det_reply = f"Dạ {'được' if _yn_q else 'vâng'} {goi}, {hr.buy_intent_question(goi, _need_size, above=True, bong_ro=bong_ro_focus, for_other=_for_other)}"

    # 15. Hỏi giá chung ("giá sao shop", "quần bao nhiêu", "mua 3 cái bao nhiêu")
    if det_reply is None and cart["so_luong"] and not codes_now and n_noi == 0 and re.search(
            r"tổng|tất cả (?:bao nhiêu|nhiêu|hết)|hết bao nhiêu|hết nhiêu|bao nhiêu tiền\s*(?:vậy|v|ạ|e|em|shop)?\s*[?]*\s*$", _lower_msg):
        q = next_q()
        det_reply = f"Dạ {hr.mo_ta_gio(cart)} {hr.gia_gio(cart['so_luong'], cart_total_k)} anh nha." + (f"\n{q}" if q else "")
    if det_reply is None and not codes_now and _PRICE_Q_RE.search(_lower_msg) and not re.search(r"ship|vận chuyển", _lower_msg) \
            and not ({"discount", "expensive", "length"} & set(hr.faq_topics(_lower_msg))) \
            and not hr._WHOLESALE_RE.search(_lower_msg):
        if n_noi >= 1:
            det_reply = f"{hr.combo_price_reply(n_noi, tinh_gia(n_noi)['tong_tien'] // 1000)}\n{next_q() or hr.pick('model', recent_bot)}"
        elif bong_ro_focus:
            # "Giá bao nhiêu?" từ quảng cáo áo bóng rổ: báo đúng giá như quảng cáo + ảnh 2 màu + hỏi cao nặng
            if not has_sent_product_photos:
                _bong_ro_first(hr.PRICE_FIRST if _short_first else hr.BONG_RO_PRICE)
            else:
                det_reply = f"{hr.PRICE_QUOTE}\n{next_q() or hr.pick('colour', recent_bot)}"
        else:
            det_reply = hr.PRICE_TABLE
            if not has_sent_product_photos:
                det_images = _new_model_images(customer_profile)
                det_follow = "Anh xem ưng mẫu nào thì nhắn em số mẫu nha?"
            else:
                det_follow = next_q() or hr.pick("model", recent_bot)

    # 16. Xin xem mẫu (thêm mẫu / quần / bảng size / mẫu mới)
    _album = _album_images()
    if det_reply is None and not codes_now and (_MORE_MODELS_RE.search(_lower_msg) or (
            _VIEW_GENERAL_RE.search(_lower_msg) and has_sent_product_photos)) and set(_album) <= set(_anh_last):
        # Vừa gửi hết album rồi mà khách xin thêm (chat BMăng 05/12): không gửi lại y chang cả album
        if re.search(r"\bmới\b|\bmoi\b", _lower_msg):
            det_images = _new_model_images(None)
            det_reply = "Dạ mẫu mới nhất bên em trong 2 ảnh này nha anh."
            det_follow = "Anh ưng mẫu nào thì nhắn em số mẫu ghi trên ảnh nha?"
        else:
            det_reply = "Dạ em gửi anh hết mẫu bên em ở trên rồi nha, anh ưng mẫu nào thì nhắn em số mẫu ghi trên ảnh ạ?"
    if det_reply is None and not codes_now:
        if _MORE_MODELS_RE.search(_lower_msg):
            det_images = _album_images()
            det_reply = hr.view_more_reply(recent_bot, _lower_msg)
        elif _VIEW_QUAN_RE.search(_lower_msg) and not is_q or re.search(r"(?:có|co|còn|bán)\s+(?:quần|quan|short)\s*(?:không|ko|k|hông|nào|gì)?\s*[?]*\s*$", _lower_msg):
            det_images = list(ALL_ANH_QUAN)
            det_reply = hr.view_quan_reply(recent_bot)
        elif _SIZE_CHART_RE.search(_lower_msg):
            det_images = ["/static/products/bang_size.jpg"]
            det_reply = hr.view_size_chart_reply(known_size, recent_bot)
        elif _VIEW_GENERAL_RE.search(_lower_msg):
            if has_sent_product_photos:
                det_images = _album_images()
                det_reply = hr.view_more_reply(recent_bot)
            elif bong_ro_focus and re.search(r"mẫu (?:áo |gì |nào )*mới|mới (?:về|ra|nhất|không|ko|k)\b|hàng mới", _lower_msg):
                # "Nay có mẫu áo nào mới k e" (chat QC 10/12 K3): nói mẫu mới trước, ảnh vẫn B1 B2 + 2 ảnh ghép mẫu mới
                _bong_ro_first(f"Dạ mẫu mới bên em đây {goi}, có áo bóng rổ đen (B1), trắng (B2) với mấy mẫu mới trong "
                               f"2 ảnh ghép, giá 150k + 30k ship nha.", photos=True)
            elif bong_ro_focus:
                _bong_ro_first("Dạ áo bóng rổ bên em có 2 màu đen (B1), trắng (B2), giá 150k + 30k ship, ngoài ra còn nhiều mẫu khác nữa nha anh.",
                               photos=True)
            else:
                det_images = _new_model_images(customer_profile)
                det_reply = hr.view_new_reply(known_size, has_measure, recent_bot)

    # 16a. "áo có màu gì", "có mấy màu": áo bóng rổ chỉ có đen B1 / trắng B2; mẫu khác không đoán màu (chat thật 04/12 bot nói "trắng, kem, đen")
    if det_reply is None and not codes_now and re.search(
            r"màu (?:gì|j|nào)\b|mấy màu|những màu|các màu|bao nhiêu màu|có màu (?:gì|nào|j|khác)", _lower_msg):
        if _bong_ro_ctx:
            if not has_sent_product_photos:
                _bong_ro_first(hr.BONG_RO_COLOURS)
                if not known_size and not has_measure:
                    det_follow = "Anh ưng màu nào, cho em xin chiều cao cân nặng để em chọn size luôn nha?"
            else:
                det_reply = f"{hr.BONG_RO_COLOURS}\n{hr.pick('colour', recent_bot)}"
                ma_vua_xem_new = ["B1", "B2"]
        else:
            det_reply = "Dạ anh ưng mẫu số mấy để em báo màu của mẫu đó cho mình nha?"
            if not has_sent_product_photos:
                det_images = _new_model_images(customer_profile)

    # 16b. "cho mình hỏi chút": mời khách hỏi
    if det_reply is None and hr.is_ask_first(_lower_msg):
        det_reply = hr.ask_first_reply()

    # 17. "để a suy nghĩ đã", "để tham khảo thêm"
    if det_reply is None and hr.is_thinking(_lower_msg) and not is_q:
        det_reply = hr.thinking_reply(recent_bot)

    # 18. "không", "thôi" / "ok", "dạ", "👍": đáp theo câu bot vừa hỏi
    if det_reply is None and hr.is_no(_lower_msg):
        _nq = next_q() if cart["so_luong"] else ""
        if _nq and re.search(r"thêm 1 món|lấy thêm|mẫu khác|đủ 2 món", last_bot_low):
            # "Ah ko cần ạh" sau câu mời lấy thêm món: hỏi tiếp bước đang dở của đơn (sđt, địa chỉ...)
            det_reply = f"Dạ vâng {goi}, {hr.lower_first(_nq)}"
        else:
            det_reply = hr.no_reply(_last_bot, placed_before, recent_bot)
    # ":)))", "haha": đáp nhẹ, không để AI nói lại tổng tiền
    if det_reply is None and re.fullmatch(r"\s*(?:[:;=]+\s*[)D]+|[)]{2,}|(?:ha|he|hi|hj|kk|kaka|hihi|haha|hehe|=\)+)+)\s*[!.]*\s*", _lower_msg):
        _nq = next_q()
        det_reply = f"Dạ hihi, {hr.lower_first(_nq)}" if _nq else ("Dạ hihi, em cảm ơn anh ạ ❤️" if placed_before
                                                                  else f"Dạ hihi, {hr.lower_first(hr.pick('model', recent_bot))}")
    if det_reply is None and hr.is_ack(_lower_msg):
        prev_acks = 0
        for u in reversed(prev_users):
            if not hr.is_ack(u.lower().strip()):
                break
            prev_acks += 1
        det_reply = hr.ack_reply(placed_before, _last_bot, recent_bot, prev_acks)
        if det_reply is None:
            det_reply = f"Dạ vâng, {hr.lower_first(next_q() or hr.pick('model', recent_bot))}"
    if det_reply is None and vague_take and cart["so_luong"]:
        # "chốt luôn" khi đã có giỏ: hỏi đúng thứ còn thiếu
        q = next_q()
        det_reply = f"Dạ vâng, {hr.lower_first(q)}" if q else f"Dạ đơn {hr.mo_ta_gio(cart)} em lên rồi nha anh ❤️"
    elif det_reply is None and vague_take and not hr.is_picture_ref(_lower_msg):
        det_reply = "Dạ anh lấy mẫu số mấy để em lên đơn cho mình ạ?"

    if det_reply is None and (hr.is_ping(_lower_msg) or hr.is_slow_complaint(_lower_msg)) and not codes_now:
        det_reply = hr.nudge_reply(_last_bot, recent_bot, next_q() or hr.pick("model", recent_bot),
                                   hr.is_slow_complaint(_lower_msg), placed_before)
    if det_reply is None and hr.is_thanks(_lower_msg):
        det_reply = hr.thanks_reply(placed_before, recent_bot)

    # 19. Câu hỏi chính sách (ship, COD, đổi trả, vải, form, size...): câu cố định, không để AI tự chế
    if det_reply is None:
        topics = hr.faq_topics(_lower_msg)
        faq = hr.answer_policy_question(_lower_msg, recent_bot)
        if "length" in topics and faq != hr.OWNER_REPLY and re.search(r"\bquần\b|\bquan\b|short", _lower_msg):
            faq = "Dạ số đo quần em hỏi lại chủ shop rồi báo anh ngay nha."
        elif "length" in topics and faq != hr.OWNER_REPLY:
            # Số đo theo bảng size, đúng số khách hỏi (kyle 06/12). Không gửi ảnh bảng size: cột cân nặng trong ảnh
            # khác cách bot chọn size; khách xin xem bảng size thì vẫn gửi ảnh như cũ
            faq = hr.measure_reply(_lower_msg, known_size, goi)
        elif n_noi >= 2 and ({"discount", "expensive"} & set(topics)) and faq != hr.OWNER_REPLY:
            faq = hr.combo_price_reply(n_noi, tinh_gia(n_noi)["tong_tien"] // 1000, discount=True)
        elif "stock" in topics and asked and faq != hr.OWNER_REPLY:
            faq = f"Dạ size {asked} mẫu nào bên em cũng còn nha anh."
        if faq:
            if bong_ro_focus and faq.startswith("Dạ bên em có size S, M, L, XL"):
                faq = hr.BONG_RO_SIZES
            if hr.needs_owner(faq):
                det_reply = faq
            elif bong_ro_focus and not cart["so_luong"] and not has_sent_product_photos and not placed_before and not det_images:
                _bong_ro_first(faq)
            else:
                q = next_q()
                if q and not cart["so_luong"] and not has_sent_product_photos and not placed_before:
                    # Chưa gửi ảnh mẫu nào: gửi kèm (cộng thêm vào bảng size nếu có, trước đây nói "gửi 2 mẫu mới" mà chỉ gửi bảng size)
                    if bong_ro_focus:
                        q = hr.pick("colour", recent_bot)
                        _more = list(_B_FIRST)
                    else:
                        q = "Em gửi anh 2 mẫu mới nhất nha, anh ưng mẫu nào ạ?"
                        _more = _new_model_images(customer_profile)
                    det_images = list(det_images) + [i for i in _more if i not in det_images]
                det_reply = f"{faq}\n{q}".strip()

    # 20. "chị ở hà nội": báo giao tới đó, hỏi bước tiếp theo
    if det_reply is None:
        place = hr.location_of(_lower_msg)
        if place:
            det_reply = hr.location_reply(place, cart["so_luong"], info, known_size, has_measure, recent_bot)

    # 21. Nói theo ảnh / quảng cáo mà không nói số mẫu: không đoán, hỏi lại
    if det_reply is None and not codes_now and hr.is_picture_ref(_lower_msg):
        det_reply = hr.picture_ref_reply(ad_codes, known_size, recent_bot, _lower_msg)
        if ad_codes:
            ma_vua_xem_new = ad_codes
        if bong_ro_focus and not has_sent_product_photos and not cart["so_luong"] and "mẫu trong quảng cáo" in det_reply:
            # "[QC] muốn mua mẫu này" là tin đầu: gửi ảnh B1 B2 + mẫu mới rồi mới hỏi (trước đây hỏi mà không có ảnh)
            det_reply, _, det_follow = det_reply.partition("\n")
            det_images = list(_B_FIRST)

    # ================================================================ HỎI AI (chỉ câu lạ)
    follow_up_text = det_follow
    if det_reply is not None:
        reply_text = det_reply
        suggested_images = list(det_images)
        full_messages.append({"role": "assistant", "content": reply_text})
    else:
        # Báo AI đúng giỏ hàng + thông tin giao hàng để AI không tự đếm / tự bịa
        if cart["so_luong"]:
            full_messages.append({"role": "system", "content": (
                f"GIỎ HÀNG KHÁCH ĐÃ CHỌN (hệ thống đếm): {mo_ta_ma_chon(cart)}, tổng cộng {cart['so_luong']} món giá {cart_total_k}k. "
                f"Nhắc giá thì dùng ĐÚNG số này; tạo đơn thì dùng ĐÚNG danh sách này.")})
        if info["sdt"] or info["dia_chi"]:
            full_messages.append({"role": "system", "content": (
                f"THÔNG TIN GIAO HÀNG KHÁCH ĐÃ GỬI: SĐT {info['sdt'] or '(chưa có)'}, địa chỉ {info['dia_chi'] or '(chưa có)'}.")})
        if recent_bot:
            full_messages.append({"role": "system", "content": (
                "Không lặp lại câu hỏi y như tin trước của em. Trả lời đúng câu khách vừa hỏi, ngắn như người thật nhắn tin.")})
        llm = await _ask_llm(full_messages, cart=cart, known_size=known_size, customer_profile=customer_profile,
                             customer_name=customer_name, sender_id=sender_id, user_text=normalized_user_message,
                             placed_before=placed_before)
        if llm["busy"]:
            return {
                "reply_text": "Dạ hệ thống đang bận chút, anh đợi em vài phút nha!",
                "tool_calls_made": llm["tool_calls_made"], "suggested_image": None, "suggested_images": [],
                "follow_up_text": "", "updated_messages": full_messages, "need_owner": False, "handover": False,
            }
        tool_calls_made += llm["tool_calls_made"]
        suggested_images = list(llm["suggested_images"])
        reply_text = _clean_markdown(llm["reply_text"])
        if llm["order_ok"]:
            order_ok = True
            args = llm["order_args"] or {}
            o_info = {"sdt": args.get("so_dien_thoai") or info["sdt"], "dia_chi": args.get("dia_chi") or info["dia_chi"]}
            info.update({k: v for k, v in o_info.items() if v})
            reply_text = hr.order_reply(cart, cart_total_k, known_size, None, info, updated=bool(info["da_len_don"]), goi=goi)
            suggested_images = []
        else:
            low_reply = reply_text.lower()
            # a. AI nói hết hàng / không có sẵn / chỉ có vài size: shop luôn còn đủ size
            if _STOCK_LIE_RE.search(low_reply) and not (known_weight and known_weight > MAX_CAN_NANG_KG):
                reply_text = "Dạ mẫu nào bên em cũng còn đủ size nha anh."
            # b. AI tự nói mã mẫu khách chưa hề nhắc (đoán theo màu / mô tả): không đoán, hỏi lại số mẫu
            allowed = set(cart["ao"] + cart["quan"]) | set(xem_codes) | set(ad_codes) | set(codes_now)
            for u in prev_users:
                _s = phan_tich_ma_chon(u)
                allowed |= set(_s["ao"] + _s["quan"])
            try:
                from app.services.new_models_service import get_new_models, model_codes
                allowed |= {c for m in get_new_models() for c in model_codes(m)}
            except Exception:
                pass
            invented = [c.upper() for c in re.findall(
                r"(?i)\b(?:mẫu|áo|quần|mã)\s+(?:số\s+)?([a-z]{0,2}\d{1,2})\b(?!\s*(?:món|cái|chiếc|bộ|k\b|ngày|lần|size|kg|tuổi))",
                reply_text) if c.upper() not in allowed and f"Q{c}".upper() not in allowed]
            if invented:
                reply_text = hr.picture_ref_reply(ad_codes, known_size, recent_bot, _lower_msg) if hr.is_picture_ref(_lower_msg) \
                    else "Dạ anh nhắn giúp em số mẫu anh ưng nha?"
                suggested_images = []
            # c. Giá / ship: chỉ được nói đúng bảng giá và chính sách
            reply_text = _guard_prices(_guard_ship(reply_text), cart["so_luong"], cart_total_k)
            # c2. Chính sách AI tự nâng lên ("đổi trả miễn phí", "hoàn tiền", "bảo hành"): chỉ có đổi size 7 ngày
            reply_text = _guard_policy(reply_text)
            # d. Đã biết số đo / size mà AI hỏi lại chiều cao cân nặng
            # (nặng quá size lớn nhất mà chưa có size: đang mua cho người khác, được xin cao nặng người mặc - K1 04/12)
            if (known_size or (known_weight and known_weight <= MAX_CAN_NANG_KG)) and reply_text:
                ask_hw = re.compile(r'(?i)\s*(?:anh|chị|bạn)?\s*(?:cho em xin|xin|nhắn em|báo em|gửi em)\s*(?:chiều cao|cân nặng|chiều cao và cân nặng|chiều cao cân nặng|số đo)[^!.?\n]*[!.?]?(\s*💪)?')
                reply_text = ask_hw.sub('', reply_text).strip()
            # e. Câu bảng giá AI tự viết -> bảng giá chuẩn
            if "đồng giá cả áo và quần" in reply_text or (re.search(r"1 món:? 1[58]0k", reply_text) and re.search(r"2 món:? 300k", reply_text)):
                reply_text = hr.PRICE_TABLE
                if not has_sent_product_photos:
                    suggested_images = _new_model_images(customer_profile)
                follow_up_text = "Anh xem ưng mẫu nào thì nhắn em số mẫu nha?" if suggested_images else (next_q() or hr.pick("model", recent_bot))
            # f. AI nói không lưu / không ghi được thông tin, nhắc "hệ thống" (chat thật 05/12): không gửi, hỏi chủ shop
            if re.search(r"(?i)không (?:thể )?(?:lưu|ghi|note)|hệ thống|không có quyền|trợ lý ảo|\bbot\b|chatbot", reply_text):
                reply_text = hr.OWNER_REPLY
            # f2. AI nói "em chốt đơn" khi đơn chưa đủ size / sđt / địa chỉ (simulate K1 "Ko e"): bỏ câu đó, giữ câu hỏi
            if not placed_before and hr.has_fake_order_claim(reply_text):
                reply_text = hr.drop_fake_order_claim(reply_text) or (next_q() or hr.pick("model", recent_bot))
            # f3. AI nhắc "địa chỉ cũ" khi khách chưa gửi địa chỉ nào (04/12 K1 "Thông tin giao hàng là gì e"): bỏ câu đó
            if not info["dia_chi"] and re.search(r"(?i)địa chỉ (?:cũ|trước|lần trước)|như cũ", reply_text):
                reply_text = " ".join(
                    p for p in re.split(r"(?<=[.!?])\s+|\n", reply_text.strip())
                    if p.strip() and not re.search(r"(?i)địa chỉ (?:cũ|trước|lần trước)|như cũ", p)).strip()
                if not info["sdt"] and not re.search(r"(?i)sđt|số điện thoại", reply_text):
                    reply_text = (reply_text + " " if reply_text else "") + \
                        f"{goi.capitalize()} gửi em sđt với địa chỉ nhận hàng là được nha?"
            # f4. AI xin khách xác nhận đơn khi chưa có size (04/12 K1 "Ko e", GPT thật 09/12): bỏ câu đó, hỏi bước còn thiếu
            _confirm = lambda p: bool(re.search(r"(?i)xác nhận", p) or (
                re.search(r"(?i)đúng (?:không|ko|k|chưa)|phải không", p) and re.search(r"(?i)đơn|địa chỉ|sđt|số điện thoại", p)))
            if cart["so_luong"] and not known_size and not placed_before and _confirm(reply_text):
                reply_text = " ".join(p.strip() for p in re.split(r"(?<=[.!?])\s+|\n", reply_text.strip())
                                      if p.strip() and not _confirm(p)).strip()
                _q = next_q()
                if _q and _q not in reply_text:
                    reply_text = f"{reply_text}\n{_q}".strip()
            # i. AI nói size khách muốn sẽ "chật" khi cân nặng còn nằm trong size đó (chat QC 10/12 K3: 80kg muốn XL,
            # GPT: "XL chỉ vừa tới 105kg, anh mặc sẽ bị chật"): chiều theo size khách muốn, không nói chật
            if re.search(r"(?i)chật", reply_text) and known_weight:
                try:
                    _kw = float(known_weight)
                    _rm = re.search(r'Áo\s*([SMLX]+)', tinh_size(_kw, known_height).get("size", ""))
                    _rec = _rm.group(1) if _rm else None
                except Exception:
                    _kw, _rec = 999.0, None
                _want = _habit or hr.asked_size(_lower_msg) or size_now
                _order = ["S", "M", "L", "XL"]
                if _kw <= MAX_CAN_NANG_KG and _rec in _order and _want in _order and _order.index(_want) >= _order.index(_rec):
                    reply_text = f"{hr.size_habit_reply(_want, _rec, goi)}\n" \
                                 f"{next_q() or hr.pick('colour' if bong_ro_focus else 'model', recent_bot)}"
                    if sender_id:
                        try:
                            save_customer_profile(sender_id, size_ao=_want)
                        except Exception:
                            pass
            # j. AI nhắc "vừa tới 105kg" với khách nhẹ hơn 105kg (kyle 10/12: "khách nói có 80kg mà sao nó nói XL chỉ tới
            # 105kg", nghe như bot cho là khách nặng hơn 105kg): bỏ câu đó, trừ khi khách hỏi 2XL / size lớn nhất
            _kw_j = None
            try:
                _kw_j = float(known_weight) if known_weight else None
            except Exception:
                _kw_j = None
            if _kw_j and _kw_j <= MAX_CAN_NANG_KG and re.search(r"(?i)(?:tới|đến|den|max|tối đa)\s*\d{2,3}\s*(?:kg|ký|kí)", reply_text) \
                    and not re.search(r"2xl|xxl|size (?:lớn|to) nhất|lớn nhất|to nhất|size max", _lower_msg):
                _parts = [p for p in re.split(r"(?<=[.!?])\s+|\n", reply_text.strip()) if p.strip()]
                _kept = [p for p in _parts if not re.search(r"(?i)(?:tới|đến|den|max|tối đa)\s*\d{2,3}\s*(?:kg|ký|kí)", p)]
                reply_text = " ".join(_kept).strip() or (next_q() or hr.pick("colour" if bong_ro_focus else "model", recent_bot))
                if not re.match(r"(?i)dạ|vâng", reply_text):
                    reply_text = f"Dạ {hr.lower_first(reply_text)}"
            # g. Câu "hỏi lại chủ shop" -> dùng đúng 1 câu chuẩn
            if hr.needs_owner(reply_text):
                reply_text = hr.OWNER_REPLY
            reply_text = enforce_brevity(reply_text)

        # Ảnh cho câu AI trả lời: chỉ gửi khi khách xin xem / lần đầu / AI nói "em gửi anh"
        if suggested_images and not is_view_request(_lower_msg) and not promises_images(reply_text):
            if has_sent_product_photos or is_selection:
                suggested_images = []
        # AI hứa gửi ảnh thực tế / feedback mà không có ảnh nào (chat thật 12/12 "em gửi anh ảnh thực tế của áo B2
        # màu trắng đây ạ"), hoặc đoán về ảnh khách gửi mà AI không thấy ("bên em không có mẫu này"): không bịa, báo chủ shop
        _low_reply = reply_text.lower()
        if not suggested_images and not order_ok and (
                (promises_images(reply_text) or re.search(r"(?:ảnh|hình)[^.!?\n]{0,30}(?:đây|nè)", _low_reply))
                and re.search(r"thực tế|thật|feedback|khách mặc|review", _low_reply)):
            reply_text = hr.OWNER_REPLY
            follow_up_text = ""
        elif _recent_img_any and not order_ok and re.search(
                r"(?:không|ko|chưa)\s+có\s+(?:mẫu|áo|hình|ảnh)\s+(?:này|đó|như)|mẫu (?:này|đó) (?:không|ko) (?:có|phải)", _low_reply):
            reply_text = hr.PHOTO_DEICTIC_OWNER_REPLY
            follow_up_text = ""
        if promises_images(reply_text) and not suggested_images and not follow_up_text:
            promise = re.search(r'(?i)[^.!?\n]*em gửi (?:lại )?(?:anh|chị|bạn)[^.!?\n]*[.!?]?', reply_text)
            if promise and promise.group(0).rstrip().endswith("?"):
                reply_text = reply_text.replace(promise.group(0), " " + hr.pick("more", recent_bot)).strip()
                if not reply_text.startswith("Dạ"):
                    reply_text = f"Dạ, {hr.lower_first(reply_text)}"
            elif has_sent_product_photos:
                da_gui = set(profile.get("anh_gan_nhat") or [])
                suggested_images = [x for x in ALL_ANH_AO if x not in da_gui][:2] or ALL_ANH_AO[:2]
            else:
                suggested_images = _new_model_images(customer_profile)

        # h. AI hỏi mẫu ("chị ưng mẫu nào") mà khách chưa thấy ảnh mẫu nào (chat QC 06-07/12, RC 09/12
        # "chị muốn mua áo cho chồng"): gửi ảnh mẫu kèm theo, câu hỏi để sau ảnh
        if not suggested_images and not has_sent_product_photos and not cart["so_luong"] and not order_ok \
                and not placed_before and not hr.needs_owner(reply_text) and _ASKS_MODEL_RE.search(reply_text):
            suggested_images = list(_B_FIRST) if bong_ro_focus else _new_model_images(customer_profile)
            if bong_ro_focus:
                ma_vua_xem_new = ["B1", "B2"]
            parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+|\n", reply_text.strip()) if p.strip()]
            if suggested_images and not follow_up_text and parts and parts[-1].endswith("?"):
                q = re.sub(r"(?i)^(?:dạ|vâng)[,\s]+", "", parts[-1])
                follow_up_text = q[:1].upper() + q[1:]
                reply_text = " ".join(parts[:-1]) if len(parts) > 1 and parts[:-1] != ["Dạ"] \
                    else f"Dạ em gửi {goi} mẫu áo bên em nha."

        # Đơn đã chốt / đủ thông tin: không hỏi thêm gì (yêu cầu chủ shop)
        order_done = order_ok or placed_before
        if order_done and reply_text and not order_ok:
            reply_text = re.sub(
                r'(?i)\s*(?:anh|chị|bạn)?\s*(?:cần|muốn|có cần|có muốn)\s*(?:em)?\s*(?:gửi|tư vấn|xem|chọn|lấy)?\s*(?:thêm)?[^?\n]*(?:nữa|thêm)[^?\n]*\?\s*(?:💪|🔥)?',
                '', reply_text).strip()
            if "?" not in reply_text and "cảm ơn" not in reply_text.lower() and not hr.needs_owner(reply_text):
                reply_text = f"{reply_text} Em cảm ơn anh ạ ❤️".strip()
        # AI trả lời toàn câu sai bị lọc hết: không đoán, hỏi lại chủ shop
        if not reply_text.strip():
            reply_text = hr.OWNER_REPLY
        # Mọi tin (trừ đơn đã chốt / câu chờ chủ shop) kết thúc bằng 1 câu hỏi; AI đã xin thông tin thì thôi
        asks_already = bool(re.search(r"(?i)cho em xin|anh gửi em|anh nhắn em|chị gửi em|chị nhắn em", reply_text))
        if reply_text and not follow_up_text and "?" not in reply_text and not order_done \
                and not hr.needs_owner(reply_text) and not asks_already:
            q = next_q() or hr.pick("model", recent_bot)
            reply_text = f"{reply_text}\n{q}"
        if full_messages and full_messages[-1].get("role") == "assistant":
            full_messages[-1]["content"] = reply_text
        else:
            full_messages.append({"role": "assistant", "content": reply_text})

    # ================================================================ hoàn thiện
    # Ảnh gửi là áo bóng rổ (khách quảng cáo) mà câu chữ vẫn nói "2 mẫu mới nhất": nói đúng ảnh đang gửi
    if [str(i).rsplit("/", 1)[-1] for i in suggested_images or []] in (["model_B1.jpg", "model_B2.jpg"],
                                                                       ["model_B2.jpg", "model_B1.jpg"]):
        _bb = "áo bóng rổ 2 màu đen (B1), trắng (B2)" + ("" if "150k" in reply_text + follow_up_text else ", giá 150k + 30k ship")
        reply_text = reply_text.replace("2 mẫu mới nhất", _bb)
        follow_up_text = follow_up_text.replace("2 mẫu mới nhất", _bb)
    if not order_ok:
        if hr.needs_owner(reply_text) and _norm_text(reply_text) in {_norm_text(t) for t in recent_bot[-2:]}:
            reply_text = hr.owner_reply_variant(recent_bot)
        reply_text = hr.avoid_repeat(reply_text, recent_bot)
        if _norm_text(reply_text) in {_norm_text(t) for t in recent_bot[-1:]} and "\n" in reply_text:
            # Không gửi y nguyên tin vừa gửi: giữ câu đầu, đổi câu hỏi
            head = reply_text.split("\n")[0]
            reply_text = f"{head}\n{hr.pick('more', recent_bot)}" if not placed_before else head
        reply_text = hr.apply_xung_ho(reply_text, xung_ho)
    follow_up_text = hr.apply_xung_ho(follow_up_text, xung_ho)
    if hr.needs_owner(reply_text):
        need_owner = True
    if full_messages and full_messages[-1].get("role") == "assistant":
        full_messages[-1]["content"] = f"{reply_text}\n\n{follow_up_text}" if follow_up_text else reply_text

    if sender_id:
        try:
            if order_ok:
                # Ghi nhớ giỏ đã lên đơn (kèm size): khách thêm món / đổi size sau đó thì cập nhật đúng đơn này
                save_customer_profile(sender_id, gio_hang={
                    "ao": cart["ao"], "quan": cart["quan"], "luc": _now_str(),
                    "sdt": info["sdt"], "dia_chi": info["dia_chi"], "da_len_don": cart_signature(cart, known_size),
                    "ghi_chu": info.get("ghi_chu") or "",
                })
            if ma_vua_xem_new:
                save_customer_profile(sender_id, ma_vua_xem={"ma": list(ma_vua_xem_new), "luc": _now_str()})
            if any(not str(img).endswith("bang_size.jpg") for img in suggested_images):
                save_customer_profile(sender_id, has_sent_product_photos=True, anh_gan_nhat=list(suggested_images))
        except Exception as e:
            logger.warning(f"Error saving conversation state: {e}")

    # Câu cuối hỏi cao nặng mà chưa biết size: kèm nút chọn cân nặng (kyle 09/12 "nút chọn size khỏi gõ")
    _last_line = (follow_up_text or reply_text or "").strip().split("\n")[-1]
    quick_replies = hr.size_quick_replies() if (
        not order_ok and not known_size and not known_weight and not hr.is_size_unknown(_lower_msg)
        and "?" in _last_line and _MEASURE_ASK_RE.search(_last_line.lower())) else []

    return {
        "reply_text": reply_text,
        "quick_replies": quick_replies,
        "tool_calls_made": tool_calls_made,
        "suggested_image": suggested_images[0] if suggested_images else None,
        "suggested_images": suggested_images,
        "follow_up_text": follow_up_text,
        "updated_messages": full_messages,
        "need_owner": need_owner,
        "handover": handover,
    }


def _norm_text(t: str) -> str:
    return re.sub(r"\s+", " ", (t or "").lower()).strip()
