"""
Câu trả lời giống người thật bán hàng: ngắn, tự nhiên, không lặp lại, đúng xưng hô.

Mọi câu bot tự nói bằng code (không qua AI) nằm ở đây để dễ sửa giọng văn một chỗ.
Nguyên tắc:
- Trả lời đúng câu khách hỏi trước, rồi mới hỏi bước tiếp theo.
- Không lặp lại y nguyên câu hỏi bot vừa hỏi ở các tin trước (có nhiều cách hỏi để thay phiên).
- Không văn mẫu kiểu "= 3 món", không viết hoa "SĐT", không liệt kê dài.
- Chỉ nói thông tin shop đã có; câu nào shop chưa có câu trả lời thì "hỏi lại chủ shop".
"""
import re
import unicodedata
from typing import Any, Dict, Iterable, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Câu hỏi bước tiếp theo: mỗi loại có vài cách nói, chọn cách chưa dùng gần đây
# ---------------------------------------------------------------------------
QUESTIONS: Dict[str, List[str]] = {
    "size": [
        "Anh cao nặng bao nhiêu để em chọn size chuẩn ạ?",
        "Anh cho em xin chiều cao cân nặng để em lấy size cho mình nha?",
        "Anh nặng nhiêu ký, cao bao nhiêu để em chọn size ạ?",
    ],
    # Khách nặng quá size lớn nhất mà vẫn chọn mẫu (chat thật 04/12: "M6 120kg" rồi lấy 4 món): hỏi người mặc
    "size_other": [
        "Áo này anh lấy cho ai mặc ạ, cho em xin cao nặng người mặc để em chọn size nha?",
        "Anh cho em xin cao nặng của người mặc để em chọn size cho chuẩn nha?",
    ],
    "contact": [
        "Anh gửi em sđt với địa chỉ để em lên đơn nha?",
        "Anh cho em xin sđt và địa chỉ nhận hàng ạ?",
        "Anh nhắn em sđt + địa chỉ để em gửi hàng cho mình nha?",
    ],
    "phone": [
        "Anh cho em xin thêm sđt nhận hàng nha?",
        "Anh gửi em số điện thoại nhận hàng ạ?",
    ],
    "address": [
        "Anh gửi em thêm địa chỉ nhận hàng nha?",
        "Anh cho em xin địa chỉ nhận hàng (số nhà, đường, phường, tỉnh) ạ?",
    ],
    # Địa chỉ còn thiếu phường / quận / tỉnh (khách gửi từng mảnh): llm_service hỏi đúng phần thiếu bằng addr_missing_question
    "address_more": [
        "Anh gửi em thêm phường/xã, quận/huyện, tỉnh/thành để shipper giao đúng nha?",
        "Anh cho em xin địa chỉ đầy đủ (phường, quận, tỉnh) để em lên đơn nha?",
    ],
    "model": [
        "Anh ưng mẫu nào ạ?",
        "Anh thích mẫu số mấy để em giữ size cho mình ạ?",
        "Anh xem ưng mẫu nào thì nhắn em số mẫu nha?",
    ],
    "more": [
        "Anh cần em gửi thêm mẫu cho dễ chọn không ạ?",
        "Anh muốn xem thêm mẫu nào nữa không ạ?",
    ],
    "style": [
        "Anh thích áo thun oversize hay áo bóng rổ để em gợi ý mẫu cho mình ạ?",
        "Anh cần em tư vấn thêm gì không ạ?",
    ],
    # Áo bóng rổ (quảng cáo) chỉ có đen B1 / trắng B2: hỏi màu thay cho "mẫu số mấy"
    "colour": [
        "Anh lấy màu đen hay trắng, hay ưng mẫu nào khác trong ảnh ạ?",
        "Anh ưng màu đen hay trắng ạ?",
    ],
}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", s or "").lower()).strip()


def pick(kind: str, recent_bot: Iterable[str]) -> str:
    """Chọn cách hỏi chưa xuất hiện trong mấy tin bot vừa gửi (tránh lặp như máy)."""
    options = QUESTIONS[kind]
    recent = [_norm(t) for t in recent_bot if t]
    for q in options:
        if not any(_norm(q) in r for r in recent):
            return q
    # Đã dùng hết: lấy câu không trùng tin vừa gửi
    for q in options:
        if recent and _norm(q) not in recent[-1]:
            return q
    return options[0]


def question_kind(info: Dict[str, Any], known_size: Optional[str], has_measurements: bool) -> str:
    """Bước còn thiếu để lên đơn ("" = đủ rồi, không hỏi gì thêm)."""
    if not known_size:
        # có cân nặng mà vẫn không có size = nặng quá size lớn nhất: hỏi cao nặng người mặc (mua cho người khác)
        return "size_other" if has_measurements else "size"
    if not info.get("sdt") and not info.get("dia_chi"):
        return "contact"
    if not info.get("sdt"):
        return "phone"
    if not info.get("dia_chi"):
        return "address"
    if not addr_complete(info["dia_chi"]):
        return "address_more"
    return ""


def lower_first(s: str) -> str:
    return s[:1].lower() + s[1:] if s else s


def upper_first(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def fmt_h(h: Optional[float]) -> str:
    """1.7 -> "1m70"."""
    if not h:
        return ""
    return ("%.2f" % h).replace("1.", "1m", 1)


def fmt_w(w: float) -> str:
    return f"{int(w) if float(w).is_integer() else w}kg"


# ---------------------------------------------------------------------------
# Mô tả giỏ hàng như người nói: "áo 46, 47 và quần Q4", "2 áo B1, áo B2"
# ---------------------------------------------------------------------------
def mo_ta_gio(cart: Dict[str, Any]) -> str:
    parts = []
    for loai, key in (("áo", "ao"), ("quần", "quan")):
        ds = list(cart.get(key) or [])
        if not ds:
            continue
        codes = list(dict.fromkeys(ds))
        multis = [f"{ds.count(c)} {loai} {c}" for c in codes if ds.count(c) > 1]
        singles = [c for c in codes if ds.count(c) == 1]
        if not multis:
            parts.append(f"{loai} " + ", ".join(singles))
            continue
        # "2 áo B1 với 1 áo B2" (không viết "2 áo B1, áo B2")
        group = multis + [f"1 {loai} {c}" for c in singles]
        parts.append(group[0] if len(group) == 1 else ", ".join(group[:-1]) + " với " + group[-1])
    return " và ".join(parts)


def ten_mau(codes: List[str]) -> str:
    """["46", "47"] -> "mẫu 46, 47"; ["Q2"] -> "quần Q2"; ["46", "Q2"] -> "mẫu 46 và quần Q2";
    ["B1"] -> "áo bóng rổ B1 màu đen"; ["B1", "B2"] -> "áo bóng rổ đen (B1), trắng (B2)"."""
    codes = list(dict.fromkeys(codes))
    if len(codes) == 1 and str(codes[0]).upper() in ("B1", "B2"):
        return ten_bong_ro(codes[0])
    if {str(c).upper() for c in codes} == {"B1", "B2"}:
        return "áo bóng rổ đen (B1), trắng (B2)"
    ao = [c for c in codes if not c.upper().startswith("Q")]
    quan = [c for c in codes if c.upper().startswith("Q")]
    parts = []
    if ao:
        parts.append("mẫu " + ", ".join(ao))
    if quan:
        parts.append("quần " + ", ".join(quan))
    return " và ".join(parts)


def gia_gio(n: int, tong_k: int) -> str:
    if n == 1:
        return "giá 150k + 30k ship"
    return f"là {tong_k}k freeship"


# Câu mời lấy thêm món / combo. Chỉ mời 1 lần cả đoạn chat (chat thật 05/12: khách "Đừng up-sale a nữa :))")
_UPSELL_RE = re.compile(r"thêm 1 món|lấy (?:thêm )?2 (?:món|áo)|2 (?:món|áo|quần):? (?:là |thì )?300k|combo 3 món|đủ 2 món|"
                        r"lấy combo|3 (?:món|áo|quần):? 400k")


def upsold(bot_texts: Iterable[str]) -> bool:
    """Bot đã mời lấy thêm món / báo giá combo trong đoạn chat này chưa."""
    return any(_UPSELL_RE.search((t or "").lower()) for t in bot_texts)


_UPSELL_COMPLAINT_RE = re.compile(r"up\s*-?\s*sale|upsale|úp sale|đừng (?:mời|dụ|chào|gợi ý)|ko mời|không mời|"
                                  r"(?:mời|dụ) (?:thêm|hoài|mãi|quá)|(?:không|ko|k|hông) (?:lấy|mua) thêm")


def is_upsell_complaint(text_lower: str) -> bool:
    return bool(_UPSELL_COMPLAINT_RE.search(text_lower or ""))


def selection_reply(cart: Dict[str, Any], tong_k: int, known_size: Optional[str], has_measurements: bool,
                    info: Dict[str, Any], recent_bot: List[str], already_upsold: bool = False) -> str:
    """Khách vừa chọn mẫu: báo đúng giỏ + giá, gợi ý combo 1 lần cả đoạn chat, hỏi bước tiếp theo."""
    n = len(cart.get("ao") or []) + len(cart.get("quan") or [])
    items = mo_ta_gio(cart)
    first = f"Dạ {items} {gia_gio(n, tong_k)} anh nha"
    da_goi_y = already_upsold or upsold(recent_bot)
    if not da_goi_y and n == 1:
        # kyle 05/12: báo đủ bậc 2, 3 áo và từ áo thứ 4 thêm 130k, mỗi bậc 1 dòng, không chỉ "2 món 300k"
        don_vi = "áo" if cart.get("ao") and not cart.get("quan") else "món"
        first += ", lấy nhiều thì rẻ hơn nữa ạ:\n" + bang_gia(don_vi).split("\n", 1)[1]
    elif not da_goi_y and n == 2:
        first += ", thêm 1 món nữa là combo 3 món 400k ạ."
    else:
        first += "."
    kind = question_kind(info, known_size, has_measurements)
    if not kind:
        return first
    q = pick(kind, recent_bot)
    if known_size and kind in ("contact", "phone", "address") and not mentioned_size(known_size, recent_bot):
        q = f"Size {known_size} nha anh, {lower_first(q)}"
    return f"{first}\n{q}"


def mentioned_size(size: str, recent_bot: List[str]) -> bool:
    """Bot đã nhắc size này ở mấy tin gần đây chưa (người thật không nhắc lại size mỗi tin)."""
    return any(re.search(rf"\b(?:size|áo) {re.escape(size.lower())}\b", _norm(t)) for t in recent_bot[-2:])


def unclear_reply(selection: Dict[str, Any], cart: Dict[str, Any], missing: int, text_lower: str) -> str:
    """Khách nói số món / màu / mã mà chưa rõ mẫu: hỏi lại tự nhiên, không đoán."""
    known = mo_ta_gio(cart)
    ghi = f"em ghi {known} rồi nha, " if known else ""
    if selection.get("hoi_mau"):
        sz = asked_size(text_lower)
        co_size = f"áo bóng rổ có size {sz} nha anh, có " if sz else "áo bóng rổ có "
        return f"Dạ {ghi}{co_size}màu đen (B1) với trắng (B2), anh lấy màu nào ạ?"
    if selection.get("khong_ro"):
        bad = ", ".join(x if x.startswith(("mẫu", "quần")) else f"mẫu {x}" for x in selection["khong_ro"])
        return f"Dạ bên em không có {bad} anh ơi{', ' + ghi.rstrip(', ') if ghi else ''}.\nAnh xem lại số mẫu giúp em nha?"
    mau = re.search(r"\b(?:màu\s*)?(đen|trắng|xám|xanh|đỏ|be|kem|nâu)\b", text_lower)
    if mau and not known:
        return f"Dạ màu {mau.group(1)} bên em có nhiều mẫu lắm, anh ưng mẫu số mấy ạ?"
    thieu_ao = max(0, selection.get("so_ao_noi", 0) - len(selection.get("ao", [])))
    thieu_quan = max(0, selection.get("so_quan_noi", 0) - len(selection.get("quan", [])))
    con = " và ".join(x for x in [f"{thieu_ao} áo" if thieu_ao else "", f"{thieu_quan} quần" if thieu_quan else ""] if x) or f"{missing} món"
    if known:
        return f"Dạ {ghi}còn {con} nữa anh lấy mẫu số mấy ạ?"
    return f"Dạ {con} anh lấy mẫu số mấy ạ?"


def ten_bong_ro(code: str) -> str:
    """B1 -> "áo bóng rổ B1 màu đen" (chủ shop chốt B1 đen, B2 trắng; không có mã M1, M2)."""
    return f"áo bóng rổ {code} màu {'đen' if str(code).upper() == 'B1' else 'trắng'}"


# ---------------------------------------------------------------------------
# Áo bóng rổ đang chạy quảng cáo: báo giá giống quảng cáo (chủ shop chốt 05/12: "150k + 30k ship")
# ---------------------------------------------------------------------------
GIA_1_MON = "150k + 30k ship"


def bang_gia(don_vi: str = "món") -> str:
    """Bảng giá đủ bậc, mỗi bậc 1 dòng (kyle 05/12: "báo giá có 3 áo và áo thứ 4 chỉ thêm 130k như cách a báo giá
    ban đầu chứ k chỉ báo có 2 áo, và xuống dòng nhìn cho chuyên nghiệp")."""
    return (f"1 {don_vi}: 150k + 30k ship\n"
            f"2 {don_vi}: 300k freeship\n"
            f"3 {don_vi}: 400k freeship\n"
            f"Từ {don_vi} thứ 4 chỉ thêm 130k/{don_vi} thôi ạ 🔥")


def has_price_ladder(texts: Iterable[str]) -> bool:
    """Bot đã gửi bảng giá đủ bậc trong mấy tin gần đây chưa (gửi rồi thì lần sau nói ngắn)."""
    return any("thứ 4" in (t or "") and "130k" in (t or "") for t in texts)


# Báo giá như chủ shop nhắn tay (chat Instagram BMăng 05/12): "Dạ e gửi giá" + bảng giá + "Cả áo và quần đều đồng giá á,
# e bao a kiểm tra hàng mặc thử trc khi nhận"
PRICE_QUOTE = ("Dạ bảng giá bên em nha anh:\n" + bang_gia("áo")
               + "\nCả áo và quần đều đồng giá, anh được kiểm tra hàng, mặc thử trước khi nhận nha.")


def ten_goi(full_name: Optional[str]) -> str:
    """Tên gọi của khách ("Âu Hùng" -> "Hùng") để chào như chủ shop ("Dạ chào a Măng"). Tên lạ / tên shop thì bỏ."""
    toks = str(full_name or "").split()
    if not 2 <= len(toks) <= 4 or str(full_name).strip() == "Khách hàng":
        return ""
    if any(not t.isalpha() or not t[0].isupper() for t in toks):
        return ""
    return toks[-1] if 2 <= len(toks[-1]) <= 7 else ""


def ask_measure_greeting(ten: str = "", hello: bool = False) -> str:
    """Tin đầu cho khách bấm "Tư vấn size cho mình" / chào: như chủ shop, chào tên + xin cao nặng, chưa gửi giá, ảnh."""
    goi = f"anh {ten}" if ten else "anh"
    return f"Dạ {'em chào' if hello else 'chào'} {goi}, anh cho em xin chiều cao cân nặng để em tư vấn size chuẩn cho anh nha?"


ASK_MEASURE = "Anh cho em xin chiều cao cân nặng để em tư vấn size chuẩn cho anh nha?"


def photo_greeting(ten: str = "", hello: bool = False) -> str:
    """Tin đầu kèm ảnh mẫu (kyle 06/12: "bot trả lời ok rồi nhưng ko có gửi hình ảnh cho khách"): chào tên, báo gửi mẫu.
    Câu xin cao nặng gửi SAU ảnh (ASK_MEASURE) để tin cuối khách thấy là câu hỏi."""
    goi = f"anh {ten}" if ten else "anh"
    return f"Dạ {'em chào' if hello else 'chào'} {goi}, em gửi anh mẫu áo bên em nha."


def size_first_reply(size_line: str, ao: str, ten: str = "") -> str:
    """Lần đầu báo size cho khách quảng cáo: như chủ shop ("Dạ a Măng mặc size XL bên e đẹp đó a").
    Không tự nói dài áo (kyle 06/12: "chiều dài áo khách hỏi hả nói chứ ko phải khách nào cũng trả lời vậy")."""
    line = size_line.strip()
    if ten and line.startswith("Dạ ") and ten not in line:
        line = f"Dạ anh {ten} {line[3:]}"
    return line


BONG_RO_SIZES = "Dạ áo bóng rổ có size S, M, L, XL, mặc vừa từ 55kg tới 105kg nha anh."
# Tin đầu cho khách quảng cáo bấm "Giá bao nhiêu" (kyle 09/12 chọn "Sửa bot rồi bật lại QC": tin đầu gọn).
# 4 dòng, mỗi dòng 1 bậc (vẫn đủ 3 áo + áo thứ 4 như kyle muốn), bỏ dòng tiêu đề và dòng "đồng giá, kiểm tra hàng".
PRICE_FIRST = ("Dạ 1 áo 150k + 30k ship anh nha\n2 áo 300k freeship\n3 áo 400k freeship\n"
               "Từ áo thứ 4 chỉ thêm 130k/áo 🔥")

# Nút chọn cân nặng (Messenger / Instagram quick reply) dưới câu hỏi cao nặng, để khách khỏi phải gõ.
# Theo đúng mốc của tinh_size: S dưới 60kg, M 60-72kg, L 73-81kg, XL 82-105kg; cao dưới 1m65 thì lên 1 size.
SIZE_BUTTONS = [("Dưới 60kg", "S"), ("60-72kg", "M"), ("73-81kg", "L"), ("82-105kg", "XL")]
SIZE_UNKNOWN_BUTTON = "Chưa biết size"
_SIZE_BTN_RE = re.compile(r"^\s*(dưới\s*60|60\s*-\s*72|73\s*-\s*81|82\s*-\s*105)\s*kg\s*$")
_SIZE_UNKNOWN_RE = re.compile(r"^\s*chưa biết (?:size|sz)\s*[.!?]*\s*$")
_UP_ONE = {"S": "M", "M": "L", "L": "XL"}


def size_quick_replies() -> List[Dict[str, str]]:
    return [{"content_type": "text", "title": t, "payload": f"SIZE_{s}"} for t, s in SIZE_BUTTONS] + \
        [{"content_type": "text", "title": SIZE_UNKNOWN_BUTTON, "payload": "SIZE_UNKNOWN"}]


def size_button(text_lower: str) -> Optional[Tuple[str, str]]:
    """Khách bấm nút cân nặng (tin nhắn = đúng chữ trên nút): (chữ trên nút, size)."""
    m = _SIZE_BTN_RE.match(text_lower or "")
    if not m:
        return None
    key = re.sub(r"\s+", "", m.group(1))
    for title, size in SIZE_BUTTONS:
        if re.sub(r"\s+", "", title.lower()).startswith(key):
            return title, size
    return None


def is_size_unknown(text_lower: str) -> bool:
    return bool(_SIZE_UNKNOWN_RE.match(text_lower or ""))


def size_button_reply(title: str, size: str, goi: str = "anh") -> str:
    note = f", {goi} cao dưới 1m65 thì lấy lên size {_UP_ONE[size]} cho thoải mái ạ" if size in _UP_ONE else ""
    return f"Dạ {title[:1].lower() + title[1:]} {goi} mặc size {size} là vừa đẹp nha{note}."


BONG_RO_PRICE = "Dạ áo bóng rổ bên em giá:\n" + bang_gia("áo")
BONG_RO_COLOURS = "Dạ áo bóng rổ có 2 màu đen (B1) với trắng (B2) nha anh, giá 150k + 30k ship ạ."
BONG_RO_HELLO = "Dạ em chào anh, áo bóng rổ bên em có 2 màu đen (B1) với trắng (B2) nha."

_GIA_1_RE = re.compile(r",\s*giá 150k \+ 30k ship(?=\s*(?:nha|ạ|,|\.|$))")


def bong_ro_with_photos(lead: str, more: bool = True) -> str:
    """Câu trả lời lần đầu cho khách hỏi áo bóng rổ: câu trả lời, bảng giá đủ bậc (mỗi bậc 1 dòng),
    rồi 1 dòng giới thiệu ảnh 2 màu (+ 2 ảnh mẫu mới khi more=True, kyle 05/12: cho khách thấy nhiều mẫu)."""
    lead = (lead or "").strip()
    if "130k" not in lead:
        lead = _GIA_1_RE.sub("", lead)  # giá 1 áo nằm trong bảng giá bên dưới, không nói 2 lần
        lead = f"{lead}\n{'Bảng giá' if '150k' in lead else 'Giá'} bên em:\n{bang_gia('áo')}"
    low = lead.lower()
    mau = "2 màu" if ("(b1)" in low and "(b2)" in low) else "2 màu đen (B1), trắng (B2)"
    if more and "mẫu mới" not in low:
        return f"{lead}\nEm gửi anh ảnh {mau} với mấy mẫu mới bên em nha."
    return f"{lead}\nEm gửi anh ảnh {mau} nha."


def bong_ro_ask_colour(n: int, tong_k: int, with_price: bool) -> str:
    """"Cho mình 1 áo": hỏi màu (áo bóng rổ chỉ có đen B1 / trắng B2), không hỏi "mẫu số mấy"."""
    if n <= 1:
        gia = "150k + 30k ship nha anh, " if with_price else ""
        return f"Dạ áo bóng rổ {gia}anh lấy màu đen (B1) hay trắng (B2) ạ?"
    return f"Dạ {n} áo bóng rổ {tong_k}k freeship nha anh, anh lấy mấy áo đen (B1), mấy áo trắng (B2) ạ?"


def bong_ro_other_colour(colour: str) -> str:
    return (f"Dạ áo bóng rổ chỉ có màu đen (B1) với trắng (B2) thôi anh, không có màu {colour} ạ.\n"
            f"Anh lấy màu nào, hay anh muốn xem thêm mẫu khác ạ?")


def which_one_reply(codes: List[str]) -> str:
    """Khách nói "lấy cái đó" mà vừa xem nhiều mẫu: hỏi lại mẫu nào."""
    codes = list(dict.fromkeys(codes))
    if {str(c).upper() for c in codes} == {"B1", "B2"}:
        return "Dạ anh lấy màu đen (B1) hay trắng (B2) ạ, hay lấy cả 2 luôn?"
    if len(codes) == 2:
        return f"Dạ anh lấy {ten_mau(codes[:1])} hay {codes[1]} ạ, hay lấy cả 2 luôn?"
    return f"Dạ anh lấy mẫu nào trong {', '.join(codes)} ạ?"


# ---------------------------------------------------------------------------
# Size
# ---------------------------------------------------------------------------
_SIZE_ORDER = ["S", "M", "L", "XL", "XXL"]


def size_reply(w: float, h: Optional[float], ao: str, quan: Optional[str], show_quan: bool,
               saved_cart: Dict[str, Any], info: Dict[str, Any], recent_bot: List[str],
               asked: Optional[str] = None, viewing: Optional[List[str]] = None, model_kind: str = "model") -> str:
    """Báo size theo bảng size. Khách hỏi "mặc L được không" thì so với size đúng.
    viewing: mẫu khách vừa hỏi/xem (chưa chọn) -> hỏi luôn "anh lấy mẫu 46 size M luôn không"."""
    who = f"{fmt_h(h)} {fmt_w(w)}" if h else fmt_w(w)
    if asked and asked != ao:
        to_hon = _SIZE_ORDER.index(asked) > _SIZE_ORDER.index(ao) if asked in _SIZE_ORDER and ao in _SIZE_ORDER else True
        # khách muốn size to hơn: chiều theo, nói form rộng hơn (chat QC 10/12: không cãi "XL sẽ chật" với khách 80kg)
        first = (f"Dạ {who} mặc size {asked} được nha anh, form rộng thoải mái hơn, còn size {ao} là vừa đẹp ạ."
                 if to_hon else f"Dạ {who} mặc size {ao} là vừa đẹp nha anh, size {asked} sẽ chật hơn ạ.")
    elif asked:
        first = f"Dạ {who} mặc size {ao} là vừa đẹp luôn nha anh."
    else:
        first = f"Dạ {who} mặc áo {ao}" + (f", quần {quan}" if show_quan and quan else "") + " là vừa đẹp nha anh."
    if saved_cart.get("ao") or saved_cart.get("quan"):
        kind = question_kind(info, ao, True)
        if not kind:
            return first
        return f"{first}\nEm giữ size {ao} cho {mo_ta_gio(saved_cart)}, {lower_first(pick(kind, recent_bot))}"
    if viewing and len(viewing) == 1:
        return f"{first}\nAnh lấy {ten_mau(viewing)} size {ao} luôn không ạ?"
    return f"{first}\n{pick(model_kind, recent_bot)}"


def over_size_reply(w: float, h: Optional[float], max_kg: int) -> str:
    who = f"{fmt_h(h)} {fmt_w(w)}" if h else fmt_w(w)
    return (f"Dạ {who} thì size lớn nhất bên em (XL, vừa tới {max_kg}kg) mặc sẽ bị chật ạ, em xin lỗi anh nha.\n"
            f"Anh có mua cho người thân hay bạn bè không ạ?")


def under_size_reply(w: float, h: Optional[float], min_kg: int) -> str:
    who = f"{fmt_h(h)} {fmt_w(w)}" if h else fmt_w(w)
    return (f"Dạ size nhỏ nhất bên em là S, mặc vừa từ {min_kg}kg trở lên, {who} mặc sẽ hơi rộng ạ.\n"
            f"Mặc rộng kiểu oversize vẫn đẹp, em lấy size S cho mình nha anh?")


def size_change_reply(size: str, text_lower: str = "") -> str:
    """"đổi sang M được ko" -> đổi qua; "size L" (chỉ báo size, có thể trùng size đã có) -> ghi size."""
    if not text_lower or re.search(r"đổi|doi|sang|chuyển|thay|lên size|xuống size|lên 1 size|xuống 1 size", text_lower):
        return f"Dạ được anh, em đổi qua size {size} cho mình nha."
    return f"Dạ em ghi size {size} cho anh rồi nha."


def ask_measure_for_size(asked: Optional[str], lead: str = "") -> str:
    q = (f"anh cao nặng bao nhiêu để em xem size {asked} có vừa không ạ?" if asked
         else "anh cao nặng bao nhiêu để em chọn size chuẩn cho mình ạ?")
    if lead:
        return f"{lead}\n{upper_first(q)}"
    return f"Dạ {q}"


# ---------------------------------------------------------------------------
# Liên hệ / đơn hàng
# ---------------------------------------------------------------------------
def contact_reply(got_phone: bool, got_addr: bool, cart_n: int, info: Dict[str, Any], known_size: Optional[str],
                  has_measurements: bool, recent_bot: List[str]) -> str:
    nhan = "sđt và địa chỉ" if got_phone and got_addr else ("sđt" if got_phone else "địa chỉ")
    if not cart_n:
        return f"Dạ em lưu {nhan} rồi nha anh.\nAnh ưng mẫu nào để em lên đơn luôn ạ?"
    kind = question_kind(info, known_size, has_measurements)
    first = f"Dạ em nhận {nhan} rồi nha anh."
    if kind == "address_more":
        return f"{first}\n{addr_missing_question(info['dia_chi'])}"
    return f"{first}\n{pick(kind, recent_bot)}" if kind else first


def order_reply(cart: Dict[str, Any], tong_k: int, size_ao: Optional[str], size_quan: Optional[str],
                info: Dict[str, Any], updated: bool, goi: str = "anh") -> str:
    """Tóm tắt đơn vừa lên. Không hỏi thêm gì (yêu cầu chủ shop)."""
    n = len(cart.get("ao") or []) + len(cart.get("quan") or [])
    sz = []
    if cart.get("ao") and size_ao:
        if cart.get("quan") and size_quan and size_quan != size_ao:
            sz += [f"áo size {size_ao}", f"quần size {size_quan}"]
        else:
            sz.append(f"size {size_ao}")
    elif cart.get("quan") and (size_quan or size_ao):
        sz.append(f"size {size_quan or size_ao}")
    sz_txt = f" ({', '.join(sz)})" if sz else ""
    gia = "180k (150k + 30k ship)" if n == 1 else f"{tong_k}k freeship"
    lam = "cập nhật đơn" if updated else "lên đơn"
    note = re.sub(r"\s+", " ", str(info.get("ghi_chu") or "")).strip(" .;")
    note_line = f"Ghi chú cho shipper: {upper_first(note)}.\n" if note and not note.startswith("[Chủ shop") else ""
    return (f"Dạ em {lam} rồi nha {goi}:\n"
            f"{upper_first(mo_ta_gio(cart))}{sz_txt}\n"
            f"Tổng {gia}, giao {info.get('dia_chi')}, sđt {info.get('sdt')}.\n"
            f"{note_line}"
            f"Hàng tới trong 1-4 ngày, {goi} để ý điện thoại giúp em nha, em cảm ơn {goi} ạ ❤️")


def order_followup_reply() -> str:
    """Khách nhắc lại đơn cũ ngay sau khi bot nói sẽ kiểm tra đơn."""
    return "Dạ em ghi lại rồi nha anh, em báo chủ shop kiểm tra đơn cho anh liền ạ."


def location_reply(place: str, cart_n: int, info: Dict[str, Any], known_size: Optional[str],
                   has_measurements: bool, recent_bot: List[str]) -> str:
    first = f"Dạ bên em giao tới {place} 1-4 ngày nha anh"
    if cart_n and not info.get("dia_chi"):
        kind = question_kind(info, known_size, has_measurements)
        if kind in ("contact", "address", "phone"):
            return f"{first}, anh gửi em địa chỉ cụ thể với sđt để em lên đơn ạ?"
        return f"{first}.\n{pick(kind, recent_bot)}" if kind else f"{first}."
    if cart_n:
        kind = question_kind(info, known_size, has_measurements)
        return f"{first}.\n{pick(kind, recent_bot)}" if kind else f"{first}."
    return f"{first}.\n{pick('model', recent_bot)}"


# ---------------------------------------------------------------------------
# Hỏi mẫu cụ thể / xem mẫu / giá
# ---------------------------------------------------------------------------
def availability_reply(ten: str, asked_size: Optional[str], known_size: Optional[str], recent_bot: List[str]) -> str:
    if asked_size:
        return f"Dạ {ten} có size {asked_size} nha anh.\nAnh lấy luôn không ạ?"
    first = f"Dạ {ten} còn đủ size nha anh."
    if known_size:
        return f"{first}\nAnh lấy size {known_size} luôn không ạ?"
    return f"{first}\n{pick('size', recent_bot)}"


def view_code_reply(ten: str, known_size: Optional[str], recent_bot: List[str], order_done: bool = False) -> str:
    if order_done:
        return f"Dạ {ten} đây anh ơi, anh ưng thì em thêm vào đơn cho mình nha?"
    if known_size:
        return f"Dạ {ten} đây anh ơi, anh ưng thì em giữ size {known_size} cho mình nha?"
    return f"Dạ {ten} đây anh ơi.\n{pick('size', recent_bot)}"


def _don_vi(ten: str) -> str:
    low = (ten or "").lower()
    if " và " in low or "," in low:
        return "món"
    return "quần" if low.startswith("quần") else "áo"


def code_price_reply(ten: str, known_size: Optional[str], recent_bot: List[str]) -> str:
    if has_price_ladder(recent_bot[-6:]):
        first = f"Dạ {ten} cũng giá 150k + 30k ship nha anh."
    else:
        first = f"Dạ {ten} bên em giá:\n{bang_gia(_don_vi(ten))}"
    if known_size:
        return f"{first}\nAnh lấy size {known_size} luôn không ạ?"
    return f"{first}\n{pick('size', recent_bot)}"


PRICE_TABLE = "Dạ bên em đồng giá cả áo và quần nha anh:\n" + bang_gia("món")


def view_more_reply(recent_bot: List[str], text_lower: str = "") -> str:
    if "màu" in (text_lower or ""):
        return f"Dạ bên em còn nhiều màu khác nữa anh, em gửi anh xem thêm nha.\n{pick('model', recent_bot)}"
    # như chủ shop: "E gửi hơn 50 mẫu a tham khảo ạ" (bên em hơn 50 mẫu, câu chào Bắt đầu cũng nói vậy)
    return f"Dạ em gửi anh thêm mẫu tham khảo nha, bên em có hơn 50 mẫu ạ.\n{pick('model', recent_bot)}"


def view_new_reply(known_size: Optional[str], has_measurements: bool, recent_bot: List[str]) -> str:
    if not known_size and not has_measurements:
        return f"Dạ em gửi anh 2 mẫu mới nhất nha, bên em còn nhiều mẫu khác nữa ạ.\n{pick('size', recent_bot)}"
    return f"Dạ em gửi anh 2 mẫu mới nhất nha, bên em còn nhiều mẫu khác nữa ạ.\n{pick('model', recent_bot)}"


def view_quan_reply(recent_bot: List[str]) -> str:
    return "Dạ bên em có quần short tập nha anh, em gửi anh xem mẫu quần ạ.\nAnh ưng quần số mấy nhắn em nha?"


def view_size_chart_reply(known_size: Optional[str], recent_bot: List[str]) -> str:
    if known_size:
        return f"Dạ em gửi anh bảng size nha, anh mặc size {known_size} là vừa ạ.\n{pick('model', recent_bot)}"
    return f"Dạ em gửi anh bảng size nha.\n{pick('size', recent_bot)}"


def resend_photos_reply(recent_bot: List[str]) -> str:
    return f"Dạ em gửi lại ảnh cho anh nha.\n{pick('model', recent_bot)}"


def not_sold_reply(has_sent_photos: bool, recent_bot: List[str]) -> str:
    first = "Dạ bên em chỉ có áo thun oversize, áo bóng rổ với quần short tập gym thôi anh ạ."
    if not has_sent_photos:
        return f"{first}\nEm gửi anh 2 mẫu mới nhất, anh ưng mẫu nào ạ?"
    return f"{first}\n{pick('more', recent_bot)}"


# ---------------------------------------------------------------------------
# Tin nhắn ngắn / xã giao: trả lời như người, theo ngữ cảnh tin bot vừa hỏi
# ---------------------------------------------------------------------------
_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hello|helo|hey|alo+|al[oô]|chào(?: shop| em| bạn| ad)?|xin chào|chao shop|shop ơi|shop oi|ad ơi|ad oi|"
    r"e ơi|em ơi|có ai không|co ai ko|có ai ko|có ai k|alo shop|shop|ê shop|shop đâu rồi|bắt đầu|bat dau|get started)\s*[.!?]*\s*"
    r"(?:ạ|a|shop|em|e|ơi|oi|ơi ạ)?\s*[.!?]*\s*"
    r"(?:[\U0001F300-\U0001FAFF\u2600-\u27BF\uFE0F\u200d]\s*)*$"  # "hello 👋" (chat thật 04/12)
)
_ADVICE_RE = re.compile(
    r"^\s*(?:shop ơi\s*|shop oi\s*)?(?:cho (?:mình|em|anh|a|tôi|t|e) )?tư vấn(?: (?:giúp|cho|dùm|giùm))?"
    r"(?: (?:mình|em|anh|a|tôi|t|e|với|vs|nha|nhé|đi|ạ|size|sz|mẫu|cho|giúp|dùm|giùm))*\s*[.!?]*\s*$"
)
_ACK_RE = re.compile(
    r"^\s*(?:ok+|oke+|okie|okela|okay|uk|uh|ừ+|ừm|um|dạ|vâng|vang|được|đc|dc|rồi|r|👍+|❤️|🥰|😊|ok e|ok em|oke e|"
    r"dạ vâng|ok shop|okk|oki|ok ạ|dạ ok|ok nha|ok nhé|vâng ạ|dạ ạ|nhé ạ|nhé|nhe|nhen|nhed ạ|nhed|nha ạ|đúng rồi|đúng rồi ạ|đúng rồi em|đúng rồi e|đúng ạ|chuẩn|chuẩn rồi|hihi+|hehe+|haha+|kk+|😍+|😂+|🤣+|😁+|😄+|🙏+|💪+|🔥+|❤+|♥️+|😘+|🥰+)"
    r"\s*[.!]*\s*$"
)
_YES_RE = re.compile(
    r"^\s*(?:có|co|ừ|uh|ok+|oke|okie|okay|được|đc|dc|lấy|lay|chốt|chot|vâng|dạ|uk|đúng rồi|đúng|chuẩn|gọi đi|gọi luôn|"
    r"lấy luôn|chốt luôn|lấy đi|ok lấy|ok luôn|dạ có|dạ được|có ạ|được ạ|lấy nha|chốt nha|lấy nhé|chốt đi|lấy cả 2|lấy cả hai|"
    r"lấy hết)\s*(?:e|em|nha|nhé|ạ|a|luôn|đi|shop)?\s*[.!👍]*\s*$"
)
_NO_RE = re.compile(
    r"^\s*(?:(?:à|àh|ah|á|uhm|um|ừm|ừ|dạ|thôi)\s*,?\s*)?"  # "Ah ko cần ạh" (chat thật 05/12)
    r"(?:không|ko|k|hông|hok|khỏi|thôi|chưa|ko cần|không cần|khỏi cần|chưa cần|dạ không|dạ thôi|thôi khỏi|ko đâu|không đâu)"
    r"\s*(?:e|em|ạ|ạh|a|nha|nhé|shop|đâu|nữa)?\s*(?:e|em|ạ|ạh|a|nha|nhé|đâu)?\s*[.!]*\s*$"
)
_THINK_RE = re.compile(
    r"suy nghĩ|suy nghi|tham khảo|tham khao|để (?:a|anh|e|em|c|chị|mình|t|tôi)? ?(?:xem|coi|tính) (?:đã|lại|thêm)|"
    r"để sau|để mai|chưa mua|chưa cần|xem thêm đã|xem đã|hỏi vợ|hỏi ý|bàn với|"
    r"để (?:a|anh|e|em|c|chị|mình|t|tôi)?\s?(?:xem|coi|tính)\s*(?:đã|lại|thêm|thử|sao|nha|nhé|nhe|ạ|e|em|shop)?\s*[.!]*\s*$"
)
_BOT_RE = re.compile(
    r"\bbot\b|người máy|máy trả lời|trả lời tự động|tự động à|có phải người|(?:là|phải) người thật (?:không|ko|k|hả|à)|"
    r"ai đang trả lời|là ai vậy|\bai\s+(?:hả|à)\b|chatgpt|\bgpt\b"
)
_PICTURE_REF_RE = re.compile(
    r"cái thứ|mẫu thứ|cái đầu(?!\s*lâu)|cái cuối|trong ảnh|trong hình|trên ảnh|trên hình|cái này|mẫu này|cái đó|mẫu đó|"
    r"trong video|trong clip|quảng cáo|cái kia|mẫu kia|cái (?:màu|có chữ|có hình|in chữ|in hình|chữ)|mẫu (?:màu|có chữ|có hình)|"
    r"áo (?:có chữ|in chữ|có hình)|(?:cái|áo|mẫu) (?:hình )?(?:đầu lâu|mây|vết cào|con chó|bulldog)"
)
# Khách tả hình in trên áo (không phải áo bóng rổ trong quảng cáo): không đoán là mẫu quảng cáo, hỏi số mẫu trên ảnh
_PRINT_DESC_RE = re.compile(r"đầu lâu|mây|vết cào|con chó|bulldog|chữ|có hình|in hình")
_ORDER_STATUS_RE = re.compile(
    r"(?:đã|mới|vừa|hôm qua|hôm kia|bữa trước|bữa|tuần trước)\b.{0,15}\bđặt\b|đặt rồi|đặt hàng rồi|"
    r"chưa (?:nhận|thấy) (?:được )?hàng|đơn (?:của )?(?:a|anh|e|em|c|chị|mình|tôi|t)\b.{0,20}(?:sao|chưa|đâu|bao giờ|khi nào)|"
    r"(?:kiểm tra|check|xem) (?:giúp |dùm |giùm )?(?:đơn|đơn hàng)|mã vận đơn|hủy đơn|huỷ đơn"
)
_CUSTOM_PRINT_RE = re.compile(r"\bin (?:theo|tên|logo|hình|chữ|số|team|lên|ảnh)|in ấn|đặt in|\bcustom\b|thiết kế riêng|in áo")
# "shop có mẫu nào in chữ to không": hỏi mẫu in sẵn, không phải in theo yêu cầu (RC 09/12 GPT thật)
_PRINTED_MODEL_Q_RE = re.compile(
    r"(?:mẫu|áo|cái)(?: nào)?(?: có)? in (?:chữ|hình|số)(?!.*(?:theo|tên (?:mình|em|anh|tôi)|logo|đặt in|custom|thiết kế))")
_WHOLESALE_RE = re.compile(r"\bsỉ\b|bán buôn|đại lý|cộng tác viên|\bctv\b|hợp tác|số lượng lớn")
_FEMALE_FIT_RE = re.compile(r"nữ (?:mặc|mang|có mặc)|con gái (?:mặc|có mặc)|(?:mặc|dành|đồ|áo) cho nữ|\bunisex\b|phụ nữ mặc")
_NOT_SOLD_RE = re.compile(
    r"(?:bán|ban)\s+(?:giày|giay|dép|dep|găng|gang tay|túi|tui|balo|ba lô|bình nước|binh nuoc|nón|non\b|mũ|mu\b|"
    r"tất|vớ|vo\b|đai lưng|dai lung|whey|thực phẩm|phụ kiện|phu kien|dây kéo|quần lót|đồ lót|bra|legging|váy|vay\b)"
    r"|(?:có|co)\s+(?:giày|giay|dép|găng tay|balo|bình nước|whey|legging|váy)\b"
)
_LOCATION_RE = re.compile(
    r"^\s*(?:a|anh|c|chị|e|em|mình|t|tôi|nhà (?:a|anh|c|chị|e|em|mình))?\s*(?:ở|o|ơ)\s+([^\d?]{3,30}?)\s*(?:nha|nhé|ạ|a|e|em|shop)?\s*[.!]*\s*$"
)


def is_greeting(t: str) -> bool:
    return bool(_GREETING_RE.match(t or ""))


# Câu mẫu khách bấm sẵn trong quảng cáo (không hỏi gì cụ thể): chào + giới thiệu đúng mẫu quảng cáo
_AD_TEMPLATE_RE = re.compile(
    r"^\s*(?:(?:tôi|mình|em|e|t|anh|a)\s+)?(?:muốn|mún|cần|can)\s+(?:biết|tìm hiểu|xem|được tư vấn|tư vấn)"
    r"(?:\s+(?:thêm|về|thông tin|sản phẩm|mẫu này|áo này|giá|ạ|nha|shop|với))*\s*[.!?]*\s*$"
    r"|quan tâm đến (?:sản phẩm|mặt hàng)|quan tam den (?:san pham|mat hang)|cho tôi biết thêm thông tin|"
    r"^\s*(?:tư vấn|cho (?:tôi|mình) xem) mẫu này\s*[.!?]*\s*$|^\s*tìm hiểu thêm\s*[.!?]*\s*$|"
    r"có ai ở đây không|có ai để chat không"
)


def is_ad_template(t: str) -> bool:
    return bool(_AD_TEMPLATE_RE.search(t or ""))


def is_advice(t: str) -> bool:
    return bool(_ADVICE_RE.match(t or ""))


# "mình muốn mua hàng", "e ơi a muốn đặt hàng", "cho mình đặt áo": khách muốn mua mà chưa nói mẫu, size.
# Chat QC 06-07/12: tin này rơi xuống GPT, GPT hỏi "ưng mẫu nào" mà không gửi ảnh mẫu nào.
_BUY_INTENT_RE = re.compile(
    r"^\s*(?:(?:dạ|vâng|ok|oke|alo|hi|hello|chào shop|shop|sốp|ad|admin|e|em|chị|c|anh|a|bạn|b)\s*(?:ơi)?\s*[,.!]?\s+)?"
    r"(?:(?:tôi|mình|em|e|t|anh|a|tui|chị|c)\s+)?"
    r"(?:(?:muốn|mún|cần|định|tính|đang muốn|muốn được)\s+|cho\s+(?:tôi|mình|em|e|t|anh|a|tui|chị|c)\s+)?"
    r"(?:mua|đặt|order|oder|lên đơn|chốt đơn)"
    r"(?:\s+(?:hàng|áo|đồ|sp|sản phẩm|đơn|đơn hàng|bên (?:shop|em|e|mình)|với|nha|nhé|nhe|ạ|shop|e|em|luôn|ngay|"
    r"được không|đc không|dc không|được ko|đc ko|dc ko|"
    r"cho (?:chồng|vợ|ny|người yêu|bạn trai|bạn gái|bố|ba|con|con trai|em trai|anh trai|bạn|người nhà|anh nhà|ông xã|bà xã)"
    r"(?: (?:chị|c|em|e|mình|tôi|t|anh|a))?))*"
    r"\s*[.!?]*\s*$"
)


# "mình mua tặng sinh nhật bạn được không", "mua làm quà được ko": muốn mua, size theo người được tặng
_GIFT_RE = re.compile(r"\b(?:mua|lấy|đặt)\s+(?:áo\s+)?(?:để\s+)?(?:tặng|làm quà)\b|\bquà tặng\b")


def is_gift(t: str) -> bool:
    t = t or ""
    return bool(_GIFT_RE.search(t)) and len(t.split()) <= 12 and not re.search(r"\d", t)


def is_buy_intent(t: str) -> bool:
    return bool(_BUY_INTENT_RE.match(t or "")) or is_gift(t)


_BUY_FOR_OTHER_RE = re.compile(r"\bcho (?:chồng|vợ|ny|người yêu|bạn trai|bạn gái|bố|ba|con|em trai|anh trai|bạn|người nhà|anh nhà|ông xã|bà xã)\b")


def buys_for_other(t: str) -> bool:
    """"chị muốn mua áo cho chồng": size theo người mặc, không theo cao nặng của khách."""
    return bool(_BUY_FOR_OTHER_RE.search(t or "")) or is_gift(t)


def buy_intent_question(goi: str, need_size: bool, above: bool = False, bong_ro: bool = False,
                        for_other: bool = False) -> str:
    """Câu hỏi sau khi khách nói muốn mua: chọn mẫu + cao nặng nếu chưa có size.
    above=True: ảnh đã gửi ở trên rồi (câu nối sau "Dạ vâng anh, "). bong_ro=True: khách QC áo bóng rổ, ảnh B1 B2
    không ghi mã nên hỏi màu đen/trắng như QUESTIONS["colour"]."""
    g = goi if above else goi.capitalize()
    tren = " em gửi ở trên" if above else ""
    nguoi_mac = "người mặc " if for_other else ""
    if bong_ro:
        mau = f"{g} ưng màu đen, trắng hay mẫu khác trong ảnh{tren}"
        if need_size:
            return f"{mau}, kèm chiều cao cân nặng {nguoi_mac}để em chọn size nha?"
        return f"{mau} để em lên đơn luôn ạ?"
    mau = f"{g} ưng mẫu nào trong ảnh{tren} thì nhắn em số mẫu" if above else f"{g} ưng mẫu nào thì nhắn em số mẫu ghi trên ảnh"
    if need_size:
        return f"{mau}, kèm chiều cao cân nặng {nguoi_mac}để em chọn size{'' if for_other else ' cho ' + goi} nha?"
    return f"{mau} để em lên đơn luôn nha?"


def is_ack(t: str) -> bool:
    return bool(_ACK_RE.match(t or ""))


def is_yes(t: str) -> bool:
    return bool(_YES_RE.match(t or ""))


def is_no(t: str) -> bool:
    return bool(_NO_RE.match(t or ""))


def is_thinking(t: str) -> bool:
    return bool(_THINK_RE.search(t or ""))


# "cho mình hỏi chút", "shop ơi cho hỏi xíu": khách xin phép hỏi, chưa hỏi gì
_ASK_FIRST_RE = re.compile(
    r"^(?:(?:shop|sốp|ad|admin|em|e|bạn)\s*(?:ơi|oi)?\s*,?\s*)?"
    r"(?:cho\s+)?(?:mình|minh|em|e|anh|a|chị|c|tôi|t|tui)?\s*(?:hỏi|hoi)\s*"
    r"(?:chút|chut|xíu|xiu|tí|ti|cái|cai|1 chút|1 xíu|1 câu|một chút|một câu|cái này|cai nay|này|nay|với|voi|tý)?\s*"
    r"(?:xíu|chút|tí|nha|nhé|nhe|với|đc|được|ko|không|k|shop|ạ|a|e|em|ad)?\s*(?:không|ko|k|shop|ạ|nha|nhé)?\s*[?.!]*\s*$")


def is_ask_first(t: str) -> bool:
    return bool(_ASK_FIRST_RE.search((t or "").strip()))


def ask_first_reply() -> str:
    return "Dạ anh cứ hỏi nha, anh cần em tư vấn gì ạ?"


# "ib", "check ib", "?", ".": khách gõ cho có / bấm từ quảng cáo
_PING_RE = re.compile(r"^\s*(?:check\s*|chek\s*|xin\s*)?(?:ib|inbox|in box|ibx)(?:\s*(?:shop|e|em|ạ|a|mình|nha|giá|gia))?\s*[.!?]*\s*$"
                      r"|^\s*[.?!…,]+\s*$")
# "rep đi", "sao ko rep", "lâu vậy": khách chờ lâu
_SLOW_RE = re.compile(
    r"\brep\b|\brép\b|sao (?:không|ko|k|hông) trả lời|trả lời đi|trả lời (?:giúp|dùm) ?(?:a|anh|c|chị|mình)?\s*(?:với|đi)|"
    r"lâu (?:vậy|thế|quá|vại|v)\b|sao im|im re|đâu rồi|shop đâu|seen (?:không|ko|k|mà)|xem (?:mà )?(?:không|ko|k) (?:trả lời|rep)|"
    r"ơi ơi|alo alo|có ai (?:trực|ở đó|đó)")
# "cảm ơn shop", "thanks"
_THANKS_RE = re.compile(r"^\s*(?:dạ\s*|ok\s*|vâng\s*)?(?:cảm ơn|cám ơn|cam on|camon|thanks|thank you|thank|thks|tks|tk)\b"
                        r"[^?]{0,20}$")
# "a muốn đổi địa chỉ", "sửa lại sđt", "nhầm số"
_CHANGE_CONTACT_RE = re.compile(
    r"(?:đổi|sửa|thay|nhầm|sai|ghi lại|cập nhật)\s*(?:lại\s*)?(?:cái\s*)?"
    r"(?:(địa chỉ|đc|dc|đ/c|chỗ nhận|nơi nhận)|(sđt|sdt|số điện thoại|số đt|số phone|số))\b")


def is_ping(t: str) -> bool:
    return bool(_PING_RE.search(t or ""))


def is_slow_complaint(t: str) -> bool:
    return bool(_SLOW_RE.search(t or ""))


def is_thanks(t: str) -> bool:
    return bool(_THANKS_RE.search(t or ""))


def change_contact_kind(t: str) -> Optional[str]:
    m = _CHANGE_CONTACT_RE.search(t or "")
    if not m:
        return None
    return "address" if m.group(1) else "phone"


def change_contact_reply(kind: str, order_done: bool) -> str:
    what = "địa chỉ mới" if kind == "address" else "số mới"
    where = "sửa đơn" if order_done else "ghi lại"
    return f"Dạ được anh, anh gửi em {what} để em {where} cho mình nha?"


def _kind_from_last(last_bot: str) -> Optional[str]:
    """Câu bot vừa hỏi thuộc loại nào (để nhắc lại bằng cách nói khác)."""
    lb = _norm(last_bot)
    if "sđt" in lb or "địa chỉ" in lb or "số điện thoại" in lb:
        if "địa chỉ" in lb and "sđt" not in lb and "số điện thoại" not in lb:
            return "address"
        if ("sđt" in lb or "số điện thoại" in lb) and "địa chỉ" not in lb:
            return "phone"
        return "contact"
    if "cao nặng" in lb or "chiều cao" in lb or "cân nặng" in lb or "nặng nhiêu" in lb:
        return "size"
    if "mẫu" in lb or "áo hay quần" in lb:
        return "model"
    return None


def nudge_reply(last_bot: str, recent_bot: List[str], fallback_q: str, slow: bool, order_done: bool) -> str:
    """Khách nhắn "?" / "rep đi" giữa chừng: xin lỗi (nếu chờ lâu) rồi hỏi tiếp đúng bước đang dở."""
    head = "Dạ em xin lỗi để anh đợi ạ" if slow else "Dạ em đây anh ơi"
    if order_done:
        return f"{head}, đơn của anh em lên rồi nha, hàng tới trong 1-4 ngày ạ."
    lb = _norm(last_bot)
    if "hỏi lại chủ shop" in lb or "báo chủ shop" in lb or "kiểm tra đơn" in lb:
        return f"{head}, em đang hỏi chủ shop rồi, có câu trả lời em nhắn anh liền nha."
    kind = _kind_from_last(last_bot)
    q = pick(kind, recent_bot) if kind else fallback_q
    return f"{head}, {lower_first(q)}"


def thanks_reply(order_done: bool, recent_bot: List[str]) -> str:
    if order_done:
        return "Dạ em cảm ơn anh nhiều ạ ❤️"
    return f"Dạ không có gì anh ơi, {lower_first(pick('more', recent_bot))}"


def is_bot_question(t: str) -> bool:
    return bool(_BOT_RE.search(t or ""))


def is_picture_ref(t: str) -> bool:
    return bool(_PICTURE_REF_RE.search(t or ""))


def asks_not_sold(t: str) -> bool:
    return bool(_NOT_SOLD_RE.search(t or ""))


def location_of(t: str) -> Optional[str]:
    """"chị ở hà nội" -> "hà nội" (câu kể, không phải câu hỏi)."""
    m = _LOCATION_RE.match(t or "")
    if not m:
        return None
    place = m.group(1).strip(" ,.")
    if re.search(r"\b(?:đâu|nào|không|ko|sao|gì)\b", place):
        return None
    if place in ("hcm", "tphcm", "tp hcm", "sg"):
        return "TP.HCM"
    return " ".join(w[:1].upper() + w[1:] for w in place.split())


def greeting_reply(recent_bot: List[str]) -> str:
    if any(t for t in recent_bot):
        return "Dạ em đây anh ơi, anh cần em tư vấn gì ạ?"
    return "Dạ em chào anh, anh đang tìm áo hay quần tập ạ?"


def advice_reply(known_size: Optional[str], has_measurements: bool, recent_bot: List[str], send_photos: bool) -> str:
    if send_photos:
        first = "Dạ em gửi anh 2 mẫu mới nhất nha, bên em còn nhiều mẫu khác nữa ạ."
        if known_size:
            return f"{first}\n{pick('model', recent_bot)}"
        return f"{first}\nAnh cao nặng bao nhiêu để em tư vấn size cho mình ạ?"
    if known_size:
        return f"Dạ anh mặc size {known_size} nha.\n{pick('model', recent_bot)}"
    return "Dạ anh cao nặng bao nhiêu để em tư vấn size với mẫu hợp cho mình nha?"


def offered_more(last_bot_lower: str) -> bool:
    """Bot vừa HỎI "anh cần em gửi thêm mẫu không ạ?" (không phải câu "em gửi anh xem thêm mẫu nha")."""
    return bool(re.search(r"(?:gửi thêm mẫu|xem thêm mẫu|gửi (?:anh|chị) xem thêm)[^.?!\n]*\?", last_bot_lower or ""))


def offered_staff(last_bot_lower: str) -> bool:
    return "gặp nhân viên" in last_bot_lower and "gọi" in last_bot_lower


def offered_take(last_bot_lower: str) -> bool:
    """Bot vừa hỏi "anh lấy luôn không", "em giữ size L cho mình nha?", "em thêm vào đơn nha?"."""
    return bool(re.search(r"lấy (?:(?:mẫu|áo|quần) [\w ,]+? )?(?:size \w+ )?luôn không|em giữ size \w+ cho mình nha\?"
                          r"|thêm vào đơn cho mình nha\?|có phải (?:anh|chị) lấy áo bóng rổ b[12]", last_bot_lower or ""))


def ack_reply(order_done: bool, last_bot: str, recent_bot: List[str], prev_acks: int = 0) -> Optional[str]:
    """Khách nhắn "ok", "dạ", "👍": đáp theo câu bot vừa hỏi. Không rõ ngữ cảnh thì trả None (để AI)."""
    lb = _norm(last_bot)
    if order_done or "em cảm ơn" in lb:
        return "Dạ em cảm ơn anh nhiều ạ ❤️"
    if "hỏi lại chủ shop" in lb or "báo chủ shop" in lb or "kiểm tra đơn" in lb:
        return "Dạ anh đợi em chút xíu nha."
    if prev_acks >= 2:
        return f"Dạ vâng, {lower_first(pick('style', recent_bot))}"
    if prev_acks == 1:
        return f"Dạ, {lower_first(pick('more', recent_bot))}"
    kind = _kind_from_last(last_bot)
    if kind:
        return f"Dạ vâng, {lower_first(pick(kind, recent_bot))}"
    return None


def no_reply(last_bot: str, order_done: bool, recent_bot: List[str]) -> Optional[str]:
    """Khách trả lời "không", "thôi" cho câu bot vừa hỏi."""
    lb = _norm(last_bot)
    if order_done or "em cảm ơn" in lb:
        return "Dạ em cảm ơn anh nhiều ạ ❤️"
    if "người thân hay bạn bè" in lb:
        return "Dạ vâng, em cảm ơn anh đã ghé shop nha, có size lớn hơn em báo anh liền ạ ❤️"
    if "gặp nhân viên" in lb:
        return f"Dạ vâng, {lower_first(pick('model', recent_bot))}"
    if ("sđt" in lb or "địa chỉ" in lb) and "lên đơn" in lb and "thêm 1 món" not in lb:
        # "không" khi bot xin sđt, địa chỉ: khách còn phân vân, không ép
        return "Dạ vâng anh, anh còn phân vân gì để em tư vấn thêm ạ?"
    if "gửi thêm mẫu" in lb or "xem thêm mẫu" in lb or "tư vấn thêm" in lb:
        return "Dạ vâng anh cứ xem thoải mái nha, ưng mẫu nào nhắn em liền ạ 😊"
    if "lấy luôn không" in lb or "giữ size" in lb or "thêm vào đơn" in lb or "thêm 1 món" in lb:
        return f"Dạ vâng anh, {lower_first(pick('more', recent_bot))}"
    return None


def thinking_reply(recent_bot: List[str]) -> str:
    return "Dạ vâng anh cứ thong thả nha, ưng mẫu nào nhắn em giữ size cho mình ạ.\n" + pick("more", recent_bot)


def bot_question_reply() -> str:
    return "Dạ em là trợ lý tự động của shop ạ, anh cần gặp nhân viên thì em gọi liền nha?"


HANDOFF_REPLY = "Dạ anh đợi em chút xíu nha, em gọi nhân viên vào nhắn với anh liền ạ."


def image_received_reply(known_size: Optional[str], has_measurements: bool, order_done: bool = False) -> str:
    first = "Dạ em nhận được ảnh rồi nha anh, em kiểm tra mẫu này rồi báo anh liền ạ."
    if order_done:
        # đơn đã chốt: không hỏi thêm (kyle 04/12); ảnh đã gửi qua Telegram cho chủ shop xem
        return "Dạ em nhận được ảnh rồi nha anh, em báo chủ shop xem mẫu này rồi trả lời anh liền ạ."
    if known_size:
        return f"{first}\nAnh vẫn lấy size {known_size} đúng không ạ?"
    if has_measurements:
        return first
    return f"{first}\nAnh cao nặng bao nhiêu để em chọn size luôn ạ?"


# Khách xin ảnh thực tế / feedback / review (chat thật 12/12: bot gửi lại cả album mẫu "bên em có hơn 50 mẫu",
# GPT nói "em gửi anh ảnh thực tế đây ạ" mà không gửi ảnh nào). Kyle trả lời tay khách đó (áo B2):
# "mẫu này e mới lên hàng á chưa có feedback", "cho mình kiểm tra hàng trc khi nhận á a yên tâm nha",
# "K giống hình chất lượng kém a cứ hoàn mà k tốn 1 đồng tiền ship"
_REAL_PHOTO_RE = re.compile(
    r"(?<!\w)(?:(?:ảnh|hình|hinh|pic|clip|video)\s+(?:chụp\s+)?(?:thực tế|thuc te|thực|thật|that|khách|khach|mặc thật|"
    r"người mặc|nguoi mac|feedback|feed back|review|thật sự)|"
    r"feedback|feed back|feedbak|feeback|phít bách|review|riviu|reviu|rì viu|đánh giá|danh gia|nhận xét|"
    r"(?:có\s+)?(?:ai|khách|khach)\s+(?:đã\s+)?(?:mua|mặc|mac|dùng)\s*(?:thật|that|rồi|roi)?\s*"
    r"(?:chưa|sao|thế nào|ntn|như nào|ra sao|có đẹp|có ok|khen|nói gì|thấy sao)|"
    r"mặc (?:thật|thực tế)|(?:xin|gửi|gui|cho xem|có|co|xem)\s+(?:ít\s+|vài\s+)?(?:ảnh\s+|hình\s+)?thực tế)(?!\w)")


def is_real_photo_request(text_lower: str) -> bool:
    return bool(_REAL_PHOTO_RE.search(text_lower or ""))


def real_photo_reply(goi: str = "anh", order_done: bool = False) -> str:
    """Áo bóng rổ B1 / B2 (mẫu mới): nói như kyle nhắn tay 12/12, không hứa gửi ảnh."""
    return (f"Dạ áo bóng rổ em mới lên hàng nên chưa có feedback khách mặc {goi} ạ. {upper_first(goi)} được kiểm tra hàng "
            f"trước khi nhận, không giống hình, chất lượng kém {goi} cứ hoàn, không tốn 1 đồng tiền ship nha"
            + (f", em cảm ơn {goi} ạ ❤️" if order_done else "."))


REAL_PHOTO_OWNER_REPLY = "Dạ ảnh khách mặc thật em hỏi lại chủ shop rồi gửi anh ngay nha."
REAL_PHOTO_AGAIN_REPLY = "Dạ em báo chủ shop gửi anh ảnh thật mẫu này liền nha, anh đợi em xíu ạ."

# Khách gửi ảnh kèm "Đây b", "nè", "ảnh b gửi đó" (chat thật 12/12): nói về chính ảnh đó, bot không thấy ảnh
# nên không được đoán "bên em không có mẫu này"
_PHOTO_DEICTIC_RE = re.compile(
    r"^\s*(?:dạ\s+|à\s+|thì\s+)?(?:đây|nè|này|đó|day|ne|nay|kìa)(?:\s+(?:nè|nha|ạ|a|b|bạn|ban|shop|s|e|em|anh|chị|c|nhé|nhe|"
    r"á|ak|ah|à|luôn|nhá|đó|này))*\s*[.!?]*\s*$"
    r"|(?:ảnh|hình|hinh|mẫu|áo|cái)\s+(?:mà\s+)?(?:b|bạn|ban|shop|s|e|em)\s+(?:gửi|gởi|gui|đăng|dang)"
    r"|(?:ảnh|hình|mẫu|áo)\s+(?:trong|như)\s+(?:ảnh|hình)\s+(?:này|đó|nè)")


def is_photo_deictic(text_lower: str) -> bool:
    t = (text_lower or "").strip()
    return bool(t) and all(_PHOTO_DEICTIC_RE.search(x) for x in t.split("\n") if x.strip())


# Khách đặt theo ảnh mình gửi ("Đặt 2 mẫu này size a nha shop" + "S" kèm 2 ảnh, chat thật 22/12 Dương Hoàng Nghiệp):
# bot không thấy ảnh, báo chủ shop xem rồi lên đơn; trả lời 1 lần, không hỏi lại thứ khách đã nói (kyle: "sao tự nhiên
# nó nhắn nhiều câu hỏi liên tục vậy")
_PHOTO_ORDER_RE = re.compile(r"(?<!\w)(?:đặt|dat|lấy|lay|chốt|chot|order|mua|lên đơn|gói|ship)(?!\w)")
_PHOTO_COUNT_RE = re.compile(r"(?<!\w)(\d|hai|ba)\s*(?:mẫu|mau|áo|ao|cái|cai|chiếc)(?!\w)")
_PHOTO_REF_TXT_RE = re.compile(r"(?:áo|mẫu|mau|cái|cai|bộ|hình|ảnh)\s+(?:này|nay|đó|do|trên|ở trên|trong (?:hình|ảnh))"
                               r"|(?<!\w)(?:2|hai|cả 2|cả hai) (?:mẫu|áo|cái)(?!\w)")


def is_photo_order(text_lower: str) -> bool:
    t = text_lower or ""
    return bool(_PHOTO_ORDER_RE.search(t) and (_PHOTO_REF_TXT_RE.search(t) or _PHOTO_COUNT_RE.search(t)))


def photo_count_text(text_lower: str) -> str:
    m = _PHOTO_COUNT_RE.search(text_lower or "")
    n = {"hai": 2, "ba": 3}.get(m.group(1), None) if m else None
    if m and n is None:
        n = int(m.group(1))
    return f"{n} mẫu" if n and n > 1 else "mẫu"


def photo_order_reply(text_lower: str, size: Optional[str], has_measurements: bool, goi: str = "anh") -> str:
    """Khách gửi ảnh + "đặt mẫu này": ghi size khách nói, báo chủ shop xem ảnh rồi lên đơn. Chỉ hỏi cao nặng khi chưa
    có size lẫn số đo (1 câu hỏi duy nhất)."""
    sz = f", size {size} em ghi lại rồi" if size else ""
    first = (f"Dạ em nhận ảnh {photo_count_text(text_lower)} {goi} gửi rồi nha{sz}, em báo chủ shop kiểm tra mẫu "
             f"rồi lên đơn cho {goi} liền ạ.")
    if size or has_measurements:
        return first
    return f"{first}\n{upper_first(goi)} cao nặng bao nhiêu để em chọn size luôn ạ?"


def photo_followup_reply(text_lower: str, size: Optional[str], goi: str = "anh") -> str:
    """Khách nhắn thêm ngay sau ảnh, bot đang chờ chủ shop xem ảnh: ghi nhận, không hỏi thêm."""
    if size and not is_photo_order(text_lower):
        return f"Dạ em ghi size {size} rồi nha {goi}, em báo chủ shop kiểm tra mẫu {goi} gửi rồi nhắn {goi} liền ạ."
    sz = f"size {size} cho " if size else ""
    return (f"Dạ em ghi {sz}{photo_count_text(text_lower)} {goi} gửi rồi nha, em báo chủ shop kiểm tra rồi "
            f"lên đơn cho {goi} liền ạ.")


PHOTO_DEICTIC_OWNER_REPLY = "Dạ em thấy rồi nha anh, em báo chủ shop xem mẫu này rồi trả lời anh liền ạ."
PHOTO_DEICTIC_WAIT_REPLY = "Dạ em báo chủ shop rồi nha anh, anh đợi em xíu, có câu trả lời em nhắn anh liền ạ."


def picture_ref_reply(ad_codes: List[str], known_size: Optional[str], recent_bot: List[str], text_lower: str = "") -> str:
    if ad_codes and not (_PRINT_DESC_RE.search(text_lower or "") and not re.search(r"bóng rổ|bong ro", text_lower or "")):
        ten = ", ".join(ad_codes[:3])
        q = f"Anh lấy size {known_size} luôn không ạ?" if known_size else pick("size", recent_bot)
        return f"Dạ mẫu trong quảng cáo là mẫu {ten} đó anh, còn đủ size nha.\n{q}"
    if re.search(r"video|clip|quảng cáo", text_lower or ""):
        return ("Dạ mẫu nào bên em cũng còn đủ size nha anh, anh chụp màn hình mẫu trong video gửi em, "
                "em kiểm tra liền cho mình ạ?")
    if any("video" in _norm(t) for t in recent_bot[-2:]):
        return "Dạ anh chụp màn hình mẫu đó gửi em giúp em nha, em lên đơn liền cho mình ạ?"
    options = [
        "Dạ anh nhắn giúp em số mẫu ghi trên ảnh nha, hoặc chụp lại cái anh ưng gửi em cũng được ạ?",
        "Dạ anh chụp lại đúng mẫu anh ưng gửi em nha, em xem liền cho mình ạ?",
        "Dạ bên em nhiều mẫu giống nhau lắm, em sợ đoán sai, anh gửi em ảnh mẫu đó giúp em nha?",
    ]
    recent = [_norm(t) for t in recent_bot[-2:]]
    return next((o for o in options if _norm(o) not in recent), options[0])


# ---------------------------------------------------------------------------
# Câu hỏi chính sách: trả lời CỐ ĐỊNH, không để AI tự chế (yêu cầu chủ shop)
# ---------------------------------------------------------------------------
OWNER_REPLY = "Dạ để em hỏi lại chủ shop rồi báo anh ngay nha."

# (chủ đề, mẫu câu hỏi, câu trả lời, các chủ đề câu trả lời đã bao gồm). Thứ tự = ưu tiên.
# Câu trả lời chỉ dùng thông tin shop đã công bố.
POLICY_FAQ = [
    # "Thông tin giao hàng là gì e" (04/12 K1): GPT thật 09/12 đòi sđt địa chỉ "để chốt đơn" khi khách chưa chọn mẫu
    ("ship_info",
     r"thông tin (?:giao hàng|ship|vận chuyển)|giao hàng (?:thế nào|như nào|ra sao|sao|kiểu gì)|"
     r"ship (?:thế nào|như nào|ra sao|kiểu gì)|(?:cách|hình thức) (?:giao hàng|ship|vận chuyển)",
     "Dạ bên em giao toàn quốc 1-4 ngày, 1 món ship 30k, từ 2 món freeship, anh nhận hàng kiểm tra rồi mới trả tiền nha.",
     {"ship_info", "ship_place", "delivery", "cod", "ship_fee"}),
    ("ship_place",
     r"(?:ship|giao|gửi)\s+(?:ra|về|tới|đến|vô|vào|lên|xuống|đi)\s+[^\d?]{2,25}(?:không|ko|k|hông|được không|đc ko|dc ko)\b"
     r"|\bở\s+[^\d?]{2,20}\s+có\s+(?:ship|giao)|có (?:ship|giao) (?:ra|về|tới|đến|vô|vào) [^\d?]{2,25}(?:không|ko|k|hông)\b",
     "Dạ có ạ, bên em giao toàn quốc 1-4 ngày, nhận hàng kiểm tra rồi mới trả tiền nha anh.",
     {"ship_place", "delivery", "cod"}),
    ("ship_fee",
     r"free\s?ship|phí ship|phi ship|tiền ship|tien ship|ship bao nhiêu|ship bao nhieu|mất phí ship|tính ship|phí vận chuyển|"
     r"(?:dưới|duoi) \d+k?.*ship|ship (?:mấy|bao nhiêu) (?:tiền|k)",
     "Dạ 1 món thì 150k + 30k ship anh nha, lấy từ 2 món (300k) là freeship luôn ạ.",
     {"ship_fee"}),
    ("cod",
     r"\bcod\b|thanh toán khi nhận|kiểm tra hàng|kiem tra hang|xem hàng|được kiểm|coi hàng|trả tiền khi|chuyển khoản trước|ck trước|"
     r"trả tiền (?:sao|thế nào|như nào|kiểu gì|ra sao)|thanh toán (?:sao|thế nào|như nào|kiểu gì|bằng gì|ra sao)",
     "Dạ bên em ship COD, anh nhận hàng kiểm tra xong mới trả tiền nha.",
     {"cod"}),
    ("return",
     r"trả lại|hoàn tiền|hoàn hàng|refund|(?:không|ko|k|hông) ưng",
     "Dạ anh được kiểm tra hàng rồi mới trả tiền nha, còn trả lại hàng thì em hỏi lại chủ shop rồi báo anh ngay ạ.",
     {"return", "exchange", "cod"}),
    ("exchange",
     r"đổi (?:size|hàng|trả|được|đc|dc)|đổi trả|trả hàng|tra hang|không vừa|ko vừa|k vừa|bảo hành",
     "Dạ mặc không vừa anh cứ báo em, shipper qua đổi size tận nhà miễn phí trong 7 ngày ạ.",
     {"exchange"}),
    ("owner",
     r"ra màu|phai màu|bay màu|co rút|co rut|co lại|bị co|có co\b(?! giãn| dãn)|xù lông|xu long|bị xù|\bbai\b|giãn ra|bạc màu|lem màu|"
     r"hỏa tốc|hoả tốc|trong ngày|\bgrab\b|giống hình|giống ảnh|ảnh thật|hình thật|có video|quay video|\bclip\b|"
     r"in hay thêu|thêu hay in|bị bong|bong tróc|bong (?:chữ|hình)|áo trơn|hoá đơn|hóa đơn|xuất xứ|made in|có túi|túi quần|"
     r"(?:chuyển khoản|\bck\b)(?! trước)|\bmomo\b|zalo|hotline|số (?:của )?shop|sđt (?:của )?shop|"
     r"giờ hành chính|giờ giao|hẹn giờ|giao (?:vào )?(?:buổi |lúc )?(?:sáng|chiều|tối|trưa|thứ \d|chủ nhật|cuối tuần)|gói quà|"
     # kyle 12/12 "khi ko hiểu vấn đề thì nhắn t qua telegram": GPT thật tự nói "chỉ giao trong nước",
     # "áo 46 với quần 4 phối rất đẹp" -> hỏi chủ shop, không đoán
     r"nước ngoài|quốc tế|\binternational\b|\bship to\b|\boverseas\b|singapore|malaysia|thái lan|thailand|campuchia|cambodia|"
     r"phối (?:với nhau|chung|đồ|cùng|với)|\bmix (?:với|chung|đồ)",
     OWNER_REPLY,
     {"owner"}),
    ("hot",
     r"nóng không|nóng ko|nóng k\b|có nóng|bí không|bí ko|thoáng không|thoáng ko|mồ hôi|thấm hút|"
     r"(?:mặc|đi|để) (?:đi )?tập (?:gym )?(?:được|đc|dc|ok|ổn|thích|hợp)",
     "Dạ áo cotton 100% thoáng mát, mặc đi tập thoải mái lắm anh.",
     {"hot"}),
    ("durable",
     r"\brách\b|\bbền\b|độ bền|\bsờn\b|mau hỏng|dễ hỏng|chắc không|chắc ko|có chắc",
     "Dạ vải cotton 100% dày 260GSM, không mỏng manh đâu anh, mặc tập nặng vẫn thoải mái nha.",
     {"durable", "fabric"}),
    ("fabric",
     r"vải|chất liệu|chat lieu|chất vải|chất áo|chất gì|chat gi|cotton|dày không|dày ko|mỏng không|mỏng ko|co giãn|nhăn|"
     r"chat v[aãảáàạ]i\b|chất v[ãảáàạ]i\b|"
     r"\bchất\b.{0,10}(?:sao|thế nào|như nào|ok|tốt)",
     "Dạ áo cotton 100%, dày 260GSM, chống nhăn giữ form lâu anh nha.",
     {"fabric"}),
    ("delivery",
     r"mấy ngày|bao lâu|bao giờ (?:nhận|tới|đến|có)|khi nào (?:nhận|tới|đến|có)|giao (?:mất|trong)|nhanh không|nhanh ko|"
     r"mai (?:có|nhận|tới|đến|giao)|nay đặt|đặt (?:hôm )?nay|kịp (?:không|ko|k)\b",
     "Dạ bên em giao toàn quốc 1-4 ngày là tới anh nha.",
     {"delivery"}),
    ("online",
     r"shop ở đâu|shop o dau|cửa hàng|cua hang|ghé shop|ghé xem|tới shop|đến shop|qua shop|địa chỉ shop|shop mình ở|"
     r"\bstore\b|showroom|chi nhánh|cơ sở|^\s*ở đâu|bên (?:e|em|shop) ở đâu|"
     r"thử (?:đồ|trực tiếp)|xem trực tiếp|mua trực tiếp",
     "Dạ bên em chỉ bán online thôi anh, giao tận nơi toàn quốc, được kiểm tra hàng rồi mới trả tiền ạ.",
     {"online", "cod"}),
    ("expensive",
     r"đắt|mắc|giá cao|chát|(?:shop|chỗ|bên|nơi|tiệm) khác (?:bán|có|chỉ|giá|rẻ)",
     "Dạ áo cotton 100% dày 260GSM nên giá vậy anh ạ, lấy nhiều thì rẻ hơn nhiều:\n" + bang_gia("món").split("\n", 1)[1],
     {"discount", "expensive"}),
    ("discount",
     r"\bgiảm\b(?! cân| mỡ| béo)|giam gia|\bbớt\b|khuyến mãi|khuyến mại|\bsale\b|rẻ hơn|ưu đãi|voucher|freeship thêm|"
     r"(?<!mua )(?<!để )(?<!làm quà )\btặng\b(?! (?:bạn|sinh nhật|người|ny|vợ|chồng|bố|mẹ|ba|anh|em|chị|quà))|\bkm\b",
     "Dạ bên em giảm theo combo anh nha:\n" + bang_gia("món").split("\n", 1)[1],
     {"discount"}),
    ("bigsize",
     r"(?:size|sz)\s*(?:2xl|xxl|3xl|xxxl|lớn nhất|to nhất)|có (?:2xl|xxl|3xl)|size lớn|size to",
     "Dạ bên em có S, M, L, XL, size XL mặc vừa tới 105kg anh nha.",
     {"bigsize", "sizes"}),
    ("retail",
     r"bán lẻ|mua lẻ|lấy lẻ|(?:mua|lấy|đặt) (?:1|một) (?:cái|áo|món) (?:được|đc|dc) (?:không|ko|k)",
     "Dạ có ạ, lấy 1 món bên em 150k + 30k ship nha anh.",
     {"retail"}),
    ("unisex",
     r"nữ (?:mặc|mang|có mặc)|con gái (?:mặc|có mặc)|(?:mặc|dành|đồ|áo) cho nữ|\bunisex\b|phụ nữ mặc|"
     r"(?:đồ|áo|size) nữ\b|cho nữ\b|\bnam (?:mặc|mang)|nam nữ",
     "Dạ áo bên em form unisex, nam nữ mặc đều được nha anh.",
     {"unisex"}),
    ("sizes",
     r"size nào|size nao|những size|size gì|size gi|mấy size|may size|các size|cac size|có size gì|có size cho|"
     r"^\s*(?:sz|size|sai|xai|sie)\s*(?:sao|ntn|thế nào|như nào|gì|j|nào|ạ|shop|e)?\s*[?]*\s*$",
     "Dạ bên em có size S, M, L, XL, mặc vừa từ 55kg tới 105kg nha anh.",
     {"sizes"}),
    ("length",
     r"dài không|dài ko|có dài|dài quá|dài bao nhiêu|độ dài|dài mấy|dài nhiêu|ngắn không|ngắn ko|có ngắn|số đo áo|thông số|"
     r"vai bao nhiêu|ngực bao nhiêu|rộng bao nhiêu|vai (?:rộng )?(?:nhiêu|mấy|bn)\b|ngực (?:rộng )?(?:nhiêu|mấy|bn)\b|"
     r"rộng vai|vòng ngực|ngang ngực|kích thước áo",
     "Dạ áo dài từ 70cm (size S) tới 75cm (size XL) nha anh, em gửi anh bảng size có đủ số đo vai, ngực, dài áo ạ.",
     {"length", "form"}),
    ("form",
     r"rộng không|rộng ko|có rộng|chật không|chật ko|có chật|form (?:rộng|to|như nào|sao|chuẩn)|oversize",
     "Dạ áo form oversize nên mặc rộng thoải mái anh ạ.",
     {"form"}),
    ("stock",
     r"còn (?:size|hàng|màu|đủ)|size \w+ còn|hết hàng|còn không shop|còn ko shop|có sẵn|có hàng|"
     r"^\s*(?:còn|con)\s*(?:không|ko|k|hông|hk|hok|hem|hong)\s*(?:shop|em|e|ạ|a|bạn)?\s*[?]*\s*$",
     "Dạ mẫu nào bên em cũng còn đủ size nha anh.",
     {"stock"}),
]

# Câu hỏi shop chưa có câu trả lời: báo chủ shop (không bịa)
OWNER_TOPICS = [_WHOLESALE_RE]


def faq_topics(text_lower: str) -> List[str]:
    """Các chủ đề chính sách khách đang hỏi ("ship_fee", "length"...)."""
    t = text_lower or ""
    return [topic for topic, pat, _ans, _cov in POLICY_FAQ if re.search(pat, t)]


# Cách nói khác khi khách hỏi lại cùng chủ đề (người thật không trả lời y chang 2 lần)
FAQ_ALT = {
    "ship_place": "Dạ ship được hết anh, toàn quốc 1-4 ngày là tới nơi ạ.",
    "ship_fee": "Dạ lấy từ 2 món là freeship luôn anh, 1 món thì 150k + 30k ship ạ.",
    "cod": "Dạ có anh, nhận hàng kiểm tra rồi mới trả tiền nha.",
    "exchange": "Dạ anh yên tâm, không vừa thì bên em đổi size tận nhà miễn phí trong 7 ngày ạ.",
    "hot": "Dạ được anh, vải cotton thoáng nên mặc tập gym thoải mái lắm ạ.",
    "fabric": "Dạ vải cotton 100% dày 260GSM, mặc đứng form lắm anh.",
    "delivery": "Dạ tầm 1-4 ngày là anh nhận được hàng rồi nha.",
    "online": "Dạ bên em bán online thôi anh, ship tận nơi được kiểm tra hàng ạ.",
    "discount": "Dạ lấy combo là rẻ nhất anh ạ, 3 món chỉ 400k freeship thôi.",
    "form": "Dạ form oversize mặc rộng, thoải mái lắm anh.",
    "stock": "Dạ còn đủ size hết anh nha.",
}


def answer_policy_question(text_lower: str, recent_bot: Optional[List[str]] = None) -> str:
    """Trả lời cố định cho câu hỏi về ship, COD, đổi trả, chất vải, giá... Không khớp thì trả rỗng."""
    t = text_lower or ""
    if any(r.search(t) for r in OWNER_TOPICS):
        return OWNER_REPLY
    recent = [_norm(x) for x in (recent_bot or [])[-3:]]
    answers: List[str] = []
    covered: set = set()
    for topic, pat, ans, covers in POLICY_FAQ:
        if topic in covered or not re.search(pat, t):
            continue
        if ans == OWNER_REPLY:
            return OWNER_REPLY
        if topic == "bigsize" and re.search(r"2\s?xl|xxl|3xl", t):
            # Chủ shop 05/12: 2XL rất ít hàng, coi như không có
            ans = "Dạ bên em không có 2XL anh ơi, size lớn nhất là XL, mặc vừa tới 105kg nha."
        if topic in FAQ_ALT and any(_norm(ans) in r for r in recent):
            ans = FAQ_ALT[topic]
        elif topic == "discount" and any(re.search(r"3 món:? 400k", r) for r in recent):
            ans = "Dạ hiện bên em chỉ giảm theo combo thôi anh, lấy 3 món là rẻ nhất, chỉ 400k freeship ạ."
        answers.append(ans)
        covered |= covers
    # Câu có bảng giá nhiều dòng để cuối, các câu khác nối trước nó
    answers = sorted(answers[:2], key=lambda a: "\n" in a)
    out = answers[:1]
    for a in answers[1:2]:
        out[0] = re.sub(r",?\s*(?:nha anh|anh nha|anh ạ|nha|ạ)\.$", ".", out[0])
        rest = a[3:] if a.startswith("Dạ ") else a
        out.append(upper_first(rest))
    return " ".join(out)


# Số đo áo theo bảng size (bang_size.jpg). Kyle 06/12: trả lời theo vai / ngực / dài của bảng, KHÔNG theo cột cân nặng
# của bảng (bot chọn size theo cân nặng bằng tinh_size như cũ).
DAI_AO_CM = {"S": 70, "M": 72, "L": 74, "XL": 75}
VAI_CM = {"S": 51, "M": 53, "L": 55, "XL": 56}
NGUC_CM = {"S": 52, "M": 54, "L": 56, "XL": 58}
_SO_DO = (("vai", VAI_CM), ("ngực", NGUC_CM), ("dài", DAI_AO_CM))
_SIZE_IN_Q_RE = re.compile(r"\b(?:size|sz|sai|áo|ao)\s*(xl|[sml])\b(?![\w])")


def measure_reply(text_lower: str, known_size: Optional[str] = None, goi: str = "anh") -> str:
    """Khách hỏi dài áo / vai / ngực / thông số: trả lời đúng số đo khách hỏi theo bảng size (chỉ khi khách hỏi)."""
    t = text_lower or ""
    want = [k for k, pat in (("vai", r"\bvai\b"), ("ngực", r"ngực|nguc"), ("dài", r"dài|ngắn")) if re.search(pat, t)]
    if not want and re.search(r"rộng (?:bao nhiêu|nhiêu|mấy)", t):
        want = ["ngực"]  # "áo rộng bao nhiêu" (không nói vai) = ngang ngực
    if not want or re.search(r"số đo áo|thông số|kích thước", t):
        want = ["vai", "ngực", "dài"]
    m = _SIZE_IN_Q_RE.search(t)
    sz = (m.group(1).upper() if m else None) or asked_size(t) or known_size
    sz = sz if sz in DAI_AO_CM else None

    def so_do(size: str) -> str:
        return ", ".join(f"{k} {tbl[size]}cm" for k, tbl in _SO_DO if k in want)

    # "có bị ngắn không": thêm câu yên tâm như kyle nhắn ("bên e làm form bự a yên tâm nha")
    yen_tam = f", bên em làm form rộng {goi} yên tâm nha" if re.search(r"ngắn|cộc|coc", t) else ""
    if sz:
        return f"Dạ áo size {sz} {so_do(sz)}{yen_tam or ' nha ' + goi}."
    if len(want) == 1:
        k = want[0]
        tbl = dict(_SO_DO)[k]
        ten = {"vai": "Vai áo", "ngực": "Ngực áo", "dài": "Áo dài"}[k]
        return f"Dạ {ten[0].lower() + ten[1:]} từ {tbl['S']}cm (size S) tới {tbl['XL']}cm (size XL){yen_tam or ' nha ' + goi}."
    return f"Dạ số đo áo bên em nha {goi}:\n" + "\n".join(f"Size {x}: {so_do(x)}" for x in ("S", "M", "L", "XL"))


def combo_price_reply(n: int, tong_k: int, discount: bool = False) -> str:
    """"mua 3 cái có bớt ko": báo đúng giá combo cho số món khách nói."""
    if n <= 1:
        return "Dạ 1 món 150k + 30k ship anh nha, lấy nhiều thì rẻ hơn:\n" + bang_gia("món").split("\n", 1)[1]
    tb = tong_k * 1000 // n // 1000
    if discount:
        return f"Dạ mua {n} món là bên em giảm theo combo rồi anh, chỉ {tong_k}k freeship, tính ra khoảng {tb}k/cái thôi ạ."
    return f"Dạ {n} món bên em chỉ {tong_k}k freeship thôi anh, tính ra khoảng {tb}k/cái ạ."


# GPT tự nói đã / sẽ chốt đơn ("Giờ em chốt đơn cho anh nha", "Em chốt đơn với áo 1, 2, 3 ..."). "để em chốt đơn" (xin
# thông tin để chốt) và "để em lên đơn luôn" là câu hỏi bình thường, giữ nguyên.
_FAKE_ORDER_CLAIM_RE = re.compile(r"(?i)(?<!để )\b(?:em|mình|shop)\s+(?:đã\s+|sẽ\s+|xin\s+)?chốt đơn")


def has_fake_order_claim(text: str) -> bool:
    return bool(_FAKE_ORDER_CLAIM_RE.search(text or ""))


def drop_fake_order_claim(text: str) -> str:
    """Bỏ câu "em chốt đơn ..." của GPT khi đơn chưa lên (chưa đủ size, sđt, địa chỉ), giữ phần trả lời và câu hỏi.
    Câu khẳng định có "em chốt đơn": bỏ cả câu. Câu hỏi ("Giờ em chốt đơn cho anh nha, cho em xin cao nặng ...?"):
    chỉ bỏ vế có "em chốt đơn"."""
    out = []
    for sent in re.split(r"(?<=[.!?])\s+|\n", (text or "").strip()):
        sent = sent.strip()
        if not sent:
            continue
        if not _FAKE_ORDER_CLAIM_RE.search(sent):
            out.append(sent)
        elif sent.endswith("?"):
            kept = [c.strip() for c in sent.split(",") if c.strip() and not _FAKE_ORDER_CLAIM_RE.search(c)]
            if kept and kept != ["Dạ"]:
                rest = ", ".join(k for k in kept if k != "Dạ")
                out.append(rest[:1].upper() + rest[1:])
    res = " ".join(out).strip()
    return "" if res in ("", "Dạ", "Dạ,") else res


def special_reply(text_lower: str) -> Optional[str]:
    """Hỏi tình trạng đơn / in theo yêu cầu: cần chủ shop trả lời."""
    if _ORDER_STATUS_RE.search(text_lower):
        return "Dạ để em kiểm tra đơn rồi báo anh ngay nha."
    if _CUSTOM_PRINT_RE.search(text_lower) and not _PRINTED_MODEL_Q_RE.search(text_lower):
        return "Dạ để em báo chủ shop tư vấn in theo yêu cầu cho anh nha."
    return None


OWNER_REPLY_ALT = [
    "Dạ câu này em cũng hỏi lại chủ shop luôn rồi báo anh nha.",
    "Dạ em báo chủ shop câu này luôn, có câu trả lời em nhắn anh liền ạ.",
]


def owner_reply_variant(recent_bot: List[str]) -> str:
    recent = [_norm(t) for t in recent_bot[-2:]]
    return next((o for o in OWNER_REPLY_ALT if _norm(o) not in recent), OWNER_REPLY_ALT[0])


def needs_owner(reply: str) -> bool:
    r = _norm(reply)
    return "hỏi lại chủ shop" in r or "báo chủ shop" in r or "kiểm tra đơn rồi báo" in r


# ---------------------------------------------------------------------------
# Xưng hô: khách nữ thì gọi "chị"
# ---------------------------------------------------------------------------
_FEMALE_RE = re.compile(
    r"(?:^|\s)(?:chị|c)\s+(?:mua|lấy|muốn|ở|cao|nặng|đặt|hỏi|xem|là|cần|thích|ưng|mặc|tính|định|gửi)\b"
    r"|\bcho chị\b|\b(?:em|mình|tôi|t|e)\s+là\s+(?:nữ|con gái|gái)\b|\bchồng (?:chị|c|em|e|mình)\b|\bmua cho chồng\b|\bnữ mặc\b"
    r"|\bem gái\b(?= mặc)|\bmua cho (?:bạn trai|người yêu|ny|anh xã|ông xã)\b"
    r"|^\s*(?:chị|c)\s+(?=1m|\d)|(?:^|\s)chị\s+(?:cao|nặng)\b"
)


def detect_female(text_lower: str) -> bool:
    return bool(_FEMALE_RE.search(text_lower or ""))


def apply_xung_ho(text: str, xung_ho: Optional[str]) -> str:
    """Đổi "anh" -> "chị" khi khách là nữ (giữ nguyên "anh ấy", "anh nhà", "anh xã")."""
    if xung_ho != "chị" or not text:
        return text
    text = re.sub(r"\banh\b(?!\s+(?:ấy|nhà|xã|trai))", "chị", text)
    text = re.sub(r"\bAnh\b(?!\s+(?:ấy|nhà|xã|trai))", "Chị", text)
    return text


# ---------------------------------------------------------------------------
# Đổi size: "đổi sang M được ko", "lấy 46 size S", "size L nha"
# ---------------------------------------------------------------------------
_SIZE_CHANGE_RE = re.compile(r"(?:đổi|chuyển|lấy lại|đổi lại)\s*(?:sang|qua|thành|lại)?\s*(?:size|sz)?\s*\b(xxl|xl|[sml])\b(?![\w])")
_SIZE_STATED_RE = re.compile(r"\b(?:size|sz|sai)\s*(xxl|xl|[sml])\b(?![\w])")
_SIZE_ASKED_RE = re.compile(
    r"\b(?:size|sz|sai)\s*(xxl|xl|[sml])\b(?![\w])"
    r"|\bmặc\s+(?:size\s+)?(xxl|xl|[sml])\b(?![\w])"
    r"|(?:^|\s)(xxl|xl|[sml])\s+(?:có\s+)?(?:vừa|được|đc|dc|ok|rộng|chật|nhỏ|to)\b"
)


_SIZE_PICK_RE = re.compile(
    r"(?:^|[\s,.])(?:lấy|lay|hay|chọn|chon|thôi|vậy|v|cứ lấy|cu lay|cho\s+(?:mình|minh|em|anh|a|e|m|tôi|t|chị|c))"
    r"\s+(?:size\s+|sz\s+|cỡ\s+|áo\s+)?(xxl|2xl|xl|[sml])\b(?![\w])"
    r"|^\s*(?:size\s+|sz\s+)?(xxl|2xl|xl|[sml])\s*(?:nha|nhé|nhe|đi|đu|ạ|luôn|lun|e|em|nha e|nha em)?\s*[.!]*\s*$"
)


# "Bt a hay maecj xl" = "bình thường anh hay mặc XL" (chat QC 10/12 K3): khách quen mặc size này -> lấy size đó
_SIZE_HABIT_RE = re.compile(
    r"(?<!\w)(?:hay|thường|thuong|quen|bt|bình thường|binh thuong|toàn|toan|vẫn|van|đều|deu)\s+"
    r"(?:(?:anh|a|em|e|mình|minh|m|tôi|t|chị|c|hay|vẫn|toàn|thường)\s+)?(?:mặc|mac|mặt|bận|ban)\s+"
    r"(?:size\s+|sz\s+|sai\s+|cỡ\s+|áo\s+)?(xxl|2xl|xl|[sml])\b(?![\w])")

# Gõ sai hay gặp trong chat thật (10/12): "Láy mẩu trắng đó", "hay maecj xl". Chỉ dùng để đọc ý khách, không sửa địa chỉ.
_TYPOS = [
    (re.compile(r"(?<!\w)m[ẩã]u(?!\w)", re.I), "mẫu"),
    (re.compile(r"(?<!\w)láy(?!\w)", re.I), "lấy"),
    (re.compile(r"(?<!\w)(?:maecj|mawcj|mặcj|măc)(?!\w)", re.I), "mặc"),
]


def fix_typos(text: str) -> str:
    t = text or ""
    for pat, rep in _TYPOS:
        t = pat.sub(rep, t)
    return t


def size_habit(text_lower: str) -> Optional[str]:
    """Size khách nói mình hay mặc ("bt a hay mặc xl", "thường mặc L")."""
    return _last_size(_SIZE_HABIT_RE, fix_typos(text_lower or "").lower())


def size_habit_reply(size: str, rec: Optional[str] = None, goi: str = "anh") -> str:
    """Khách muốn size khác size bot gợi ý: chiều theo khách. To hơn thì nói form rộng hơn, không bao giờ nói "chật"."""
    if rec and rec != size and rec in _SIZE_ORDER and size in _SIZE_ORDER:
        if _SIZE_ORDER.index(size) > _SIZE_ORDER.index(rec):
            return f"Dạ {goi} quen mặc {size} thì em lấy size {size} cho {goi} nha, form rộng thoải mái hơn {rec} một chút ạ."
        return f"Dạ {goi} quen mặc {size} thì em lấy size {size} cho {goi} nha, mặc sẽ ôm người hơn {rec} một chút ạ."
    return f"Dạ em lấy size {size} cho {goi} nha."


def _last_size(pattern: "re.Pattern", text: str) -> Optional[str]:
    found = [next(g for g in m.groups() if g) for m in pattern.finditer(text or "")]
    if not found:
        return None
    sz = found[-1].upper()
    return "XXL" if sz == "2XL" else sz


_BARE_SIZE_LINE_RE = re.compile(r"\s*(?:size\s*|sz\s*|sai\s*)?(xl|s|m|l)\s*(?:nha|nhé|nhe|nhá|ạ|shop|e|em|b|bạn)?\s*[.!]*\s*")


def size_from_message(text_lower: str, is_question: bool, has_order_verb: bool) -> Optional[str]:
    """Size khách CHỐT trong tin này (hỏi "size L còn ko" thì không tính). Nhắc nhiều size thì lấy size nói sau cùng
    ("Cho mình size L nha, Hay XL" -> XL)."""
    picks = []
    for m in _SIZE_CHANGE_RE.finditer(text_lower or ""):
        picks.append((m.start(), m.group(1).upper()))
    for m in _SIZE_PICK_RE.finditer(text_lower or ""):
        g = next(x for x in m.groups() if x).upper()
        picks.append((m.start(), "XXL" if g == "2XL" else g))
    for m in _SIZE_HABIT_RE.finditer(text_lower or ""):
        g = m.group(1).upper()
        picks.append((m.start(), "XXL" if g == "2XL" else g))
    if not is_question or has_order_verb:
        for m in _SIZE_STATED_RE.finditer(text_lower or ""):
            picks.append((m.start(), m.group(1).upper()))
    if "\n" in (text_lower or ""):
        # tin gom: "Đặt 2 mẫu này size a nha shop" + "S" (chat thật 22/12): dòng chỉ có size là size khách chốt
        pos = 0
        for line in (text_lower or "").split("\n"):
            m = _BARE_SIZE_LINE_RE.fullmatch(line)
            if m:
                picks.append((pos, m.group(1).upper()))
            pos += len(line) + 1
    if not picks:
        return None
    return max(picks)[1]


def asked_size(text_lower: str) -> Optional[str]:
    """Size khách nhắc tới trong câu hỏi: "mặc L đc ko", "size M có vừa ko", "L có rộng ko"."""
    m = _SIZE_ASKED_RE.search(text_lower or "")
    if not m:
        return None
    return next(g for g in m.groups() if g).upper()


def asks_size_fit(text_lower: str) -> bool:
    """Khách hỏi mình mặc size gì / size đó có vừa không."""
    t = text_lower or ""
    return bool(
        re.search(r"\bsize\b|\bsai\b|\bsz\b|vừa (?:ko|không|k)\b|mặc (?:được|đc|dc|vừa)|mặc size|size gì|size nào|size mấy", t)
        or _SIZE_ASKED_RE.search(t)
    )


def is_size_change(text_lower: str) -> bool:
    return bool(_SIZE_CHANGE_RE.search(text_lower or ""))


# ---------------------------------------------------------------------------
# Lưới cuối: không hỏi lại y nguyên câu vừa hỏi
# ---------------------------------------------------------------------------
_KIND_HINTS = [
    ("contact", ("sđt và địa chỉ", "sđt với địa chỉ", "sđt + địa chỉ", "sdt và địa chỉ")),
    ("phone", ("sđt", "số điện thoại")),
    ("address", ("địa chỉ",)),
    ("size_other", ("người mặc",)),
    ("size", ("cao nặng", "chiều cao", "cân nặng", "nặng nhiêu")),
    ("colour", ("đen hay trắng",)),
    ("model", ("mẫu nào", "mẫu số mấy", "số mẫu")),
]


def avoid_repeat(reply: str, recent_bot: List[str]) -> str:
    """Câu hỏi cuối giống hệt câu bot đã hỏi ở tin trước -> đổi sang cách hỏi khác cùng ý."""
    if not reply or not recent_bot:
        return reply
    lines = reply.split("\n")
    last = lines[-1]
    sentences = re.split(r"(?<=[.!])\s+", last)
    q = sentences[-1]
    if "?" not in q:
        return reply
    nq = _norm(q)
    if not any(nq and nq in _norm(t) for t in recent_bot[-2:]):
        return reply
    for kind, hints in _KIND_HINTS:
        if any(h in nq for h in hints):
            alt = pick(kind, recent_bot)
            if _norm(alt) != nq:
                if len(lines) == 1 and len(sentences) == 1:
                    alt = f"Dạ {lower_first(alt)}"
                sentences[-1] = alt
                lines[-1] = " ".join(sentences)
                return "\n".join(lines)
            break
    return reply


def split_bubbles(text: str) -> List[str]:
    """Tách 1 tin 2 dòng thành 2 tin nhắn liên tiếp như người thật nhắn (không tách bảng giá / tóm tắt đơn)."""
    if not text:
        return []
    lines = [x.strip() for x in text.split("\n") if x.strip()]
    if len(lines) == 2 and len(lines[0]) <= 220 and len(lines[1]) <= 160:
        return lines
    return [text]


# ---------------------------------------------------------------------------
# Địa chỉ giao hàng: khách hay gửi từng mảnh ("36 Nguyễn Văn Cừ" / "P Tân Mai" / "Biên Hoà Đồng Nai", chat thật 05/12).
# Chỉ lên đơn khi địa chỉ đủ (có tỉnh/thành, hoặc số nhà + quận/huyện); mảnh sau ghép vào mảnh trước.
# ---------------------------------------------------------------------------
_PROVINCES = (
    "ho chi minh|hcm|tphcm|tp hcm|sai gon|saigon|sg|ha noi|hn|da nang|hai phong|can tho|an giang|ba ria|vung tau|"
    "bac giang|bac kan|bac can|bac lieu|bac ninh|ben tre|binh dinh|binh duong|binh phuoc|binh thuan|ca mau|cao bang|"
    "dak lak|daklak|dac lac|dak nong|dien bien|dong nai|dong thap|gia lai|ha giang|ha nam|ha tinh|hai duong|hau giang|"
    "hoa binh|hung yen|khanh hoa|kien giang|kon tum|lai chau|lam dong|lang son|lao cai|long an|nam dinh|nghe an|"
    "ninh binh|ninh thuan|phu tho|phu yen|quang binh|quang nam|quang ngai|quang ninh|quang tri|soc trang|son la|"
    "tay ninh|thai binh|thai nguyen|thanh hoa|thua thien hue|(?<!nguyen )hue|tien giang|tra vinh|tuyen quang|vinh long|vinh phuc|"
    "yen bai|nha trang|da lat|bien hoa|thu duc|thu dau mot|di an|buon ma thuot|pleiku|quy nhon|ha long"
)
_ADDR_PROV_RE = re.compile(rf"\b(?:tinh|thanh pho|tp\.?|t\.p|{_PROVINCES})\b")
_ADDR_DIST_RE = re.compile(r"\b(?:quan|huyen|thi xa|tx|q\.?\s?\d{1,2}|q\.\s?[a-z]+|thanh pho thuoc)\b")
_ADDR_WARD_RE = re.compile(r"\b(?:phuong|xa|thi tran|tt|ap|thon|xom|khu pho|kp|to dan pho|p\.?\s?\d{1,2})\b|(?:^|[\s,])p\.?\s+[a-z]{2,}")
_ADDR_HOUSE_RE = re.compile(r"(?:^|[\s,])(?:so\s*)?\d+[a-z]?(?:/\d+)*\s+[a-z]{2,}")


# Chữ có dấu trùng với tên địa danh khi bỏ dấu: "quần" -> "quan", "tính tiền" -> "tinh", "giá lại" -> "gia lai",
# "Huyền" -> "huyen", "quan tâm", "xa quá". Bỏ trước khi bỏ dấu để không đọc nhầm thành quận / tỉnh.
_AMBIG_RE = re.compile(
    r"quần|quàn|quầnn|quán|quan tâm|quan trọng|quan hệ|tính|giá lại|đi ăn|huyền|áp dụng|(?<!\w)áp(?!\w)"
    r"|(?<!\w)xa\s*(?:quá|lắm|không|ko|k|hông|vậy|thế|hơn|nhỉ|ha|hả|nha|ghê|z)(?!\w)|(?<!\w)xa\s*[?.!]*$")


def _ad(text: str) -> str:
    from app.tools.business_rules import bo_dau
    low = _AMBIG_RE.sub(" _ ", (text or "").lower())
    return re.sub(r"\s+", " ", bo_dau(low))


def addr_parts(addr: str) -> Dict[str, bool]:
    t = _ad(addr)
    return {"tinh": bool(_ADDR_PROV_RE.search(t)), "quan": bool(_ADDR_DIST_RE.search(t)),
            "phuong": bool(_ADDR_WARD_RE.search(t)), "so_nha": bool(_ADDR_HOUSE_RE.search(t))}


def addr_complete(addr: str) -> bool:
    """Đủ để giao: có tỉnh/thành + thêm 1 phần nữa, hoặc số nhà + quận/huyện ("5 lê lợi q1")."""
    p = addr_parts(addr)
    return (p["tinh"] and (p["quan"] or p["phuong"] or p["so_nha"])) or (p["so_nha"] and p["quan"])


def addr_fragment(text: str) -> bool:
    """Mảnh địa chỉ không có số nhà: "P Tân Mai", "Biên Hoà Đồng Nai", "quận 7 tp hcm"."""
    t = _ad(text).strip(" .,!")
    if not t or len(t.split()) > 10 or "?" in (text or ""):
        return False
    # tin chọn mẫu / hỏi hàng ("lấy thêm quần Q1", "size L", "ship bao lâu") không phải mảnh địa chỉ
    if _SHOP_TALK_RE.search((text or "").lower()):
        return False
    p = addr_parts(t)
    return p["tinh"] or p["quan"] or p["phuong"]


_SHOP_TALK_RE = re.compile(r"(?<!\w)(?:lấy|lay|thêm|them|chốt|chot|mẫu|size|sz|áo|quần|quàn|đổi|doi|sửa|màu|giá|bao nhiêu|"
                           r"ship|cod|freeship|đen|trắng|mặc|kg|ký|cân|cao)(?!\w)")
_ADDR_EDIT_RE = re.compile(r"(?<!\w)(?:đổi|doi|sửa|sua|thay|nhầm|nham|lộn|ghi lại|địa chỉ mới|dia chi moi|chuyển|chuyen)(?!\w)")


def addr_is_edit(text_lower: str) -> bool:
    """Khách sửa địa chỉ ("đổi qua quận 7", "nhầm, ở Thủ Đức") chứ không gửi thêm mảnh."""
    return bool(_ADDR_EDIT_RE.search(text_lower or ""))


def merge_address(prev: str, new: str, edit: bool = False) -> str:
    """Ghép mảnh địa chỉ khách gửi nhiều tin ("36 Nguyễn Văn Cừ" / "P Tân Mai" / "Biên Hoà Đồng Nai")."""
    prev = (prev or "").strip(" ,.")
    new = (new or "").strip(" ,.")
    if not prev or edit or not new:
        return new or prev
    a_prev, a_new = _ad(prev), _ad(new)
    if a_new in a_prev:
        return prev
    if a_prev in a_new:
        return new
    p_new, p_prev = addr_parts(new), addr_parts(prev)
    if not p_new["so_nha"]:
        return f"{prev}, {new}"
    # mảnh có số nhà tới sau phường / tỉnh: số nhà đứng trước
    if not p_prev["so_nha"] and not addr_complete(new):
        return f"{new}, {prev}"
    return new


_PROV_NAME_RE = re.compile(rf"\b(?:{_PROVINCES})\b")


def addr_province(text: str) -> str:
    """Tên tỉnh / thành khách nhắc trong tin ("chị ở hà nội" -> "hà nội"), giữ nguyên chữ khách gõ."""
    from app.tools.business_rules import bo_dau
    raw = text or ""
    low = raw.lower()
    plain = bo_dau(low)
    if len(plain) != len(raw):
        return ""
    m = _PROV_NAME_RE.search(plain)
    if not m or not _ADDR_PROV_RE.search(_ad(raw)):
        return ""
    return raw[m.start():m.end()]


def addr_adds_part(prev: str, frag: str) -> bool:
    """Mảnh mới bổ sung phần địa chỉ cũ chưa có ("tp hcm" sau "36 Nguyễn Văn Cừ, Quận 7")."""
    p_prev, p_new = addr_parts(prev), addr_parts(frag)
    return any(p_new[k] and not p_prev[k] for k in ("tinh", "quan", "phuong"))


def addr_missing_question(addr: str) -> str:
    p = addr_parts(addr)
    thieu = []
    if not p["so_nha"] and not p["phuong"]:
        thieu.append("số nhà, đường")
    if not p["phuong"] and not p["quan"]:
        thieu.append("phường/xã")
    # Địa chỉ kiểu mới chỉ còn phường/xã + tỉnh/thành: không hỏi quận/huyện (chat thật 12/12 "phường đức nhuận"
    # bị hỏi thêm "quận/huyện, tỉnh/thành phố")
    if not p["tinh"]:
        thieu.append("tỉnh/thành phố")
    return f"Anh gửi em thêm {', '.join(thieu) or 'địa chỉ cụ thể'} để shipper giao đúng nha?"


# Khách nhờ ghi chú cho đơn ("Bạn note vao cho dễ tìm", "ghi chú giúp: giao giờ hành chính")
_NOTE_RE = re.compile(r"\b(?:note|nốt|ghi chú|ghi chu|ghi giúp|ghi dùm|ghi giùm|ghi vào|ghi vao|ghi lại|nhắn shipper|dặn shipper)\b")
_NOTE_FILLER_RE = re.compile(
    r"(?i)(?:à|àh|ah|ừ|uhm)?\s*(?:thì|thi)?\s*(?:đó|do)\s*(?:là|la)\s*địa\s*chỉ\s*(?:của\s*)?(?:mình|minh|anh|a|em|e|tôi)\s*(?:đó|do)?[.,!]*"
    r"|(?:bạn|ban|em|e|shop|anh|a)?\s*(?:note|nốt|ghi chú|ghi chu|ghi giúp|ghi dùm|ghi giùm|ghi lại)\s*(?:vào|vao|lại|giúp|dùm|giùm)?"
    r"\s*(?:đơn|don)?\s*(?:cho|giúp|dùm)?\s*(?:mình|minh|anh|a|em|e|tôi)?\s*(?:cho|để|de)?\s*(?:dễ|de)?\s*(?:tìm|tim|giao)?\s*(?:nha|nhé|nhe|với|nhá|ạ)?\s*:?"
)


def is_note_request(text_lower: str) -> bool:
    return bool(_NOTE_RE.search(text_lower or ""))


def note_content(text: str) -> str:
    """Phần khách muốn ghi chú (bỏ câu nhờ "bạn note vào cho dễ tìm", "đó là địa chỉ mình đó")."""
    out = _NOTE_FILLER_RE.sub(" ", text or "")
    out = re.sub(r"\s+", " ", out).strip(" ,.;:-!")
    return out if len(re.findall(r"[^\W\d_]{2,}", out)) >= 2 else ""


# Khách dặn giờ / ngày giao ("Sang tuần giao h hành chính giùm mình nha b" gửi kèm "Tp hcm", chat thật 12/12): đó là
# ghi chú cho shipper, không phải 1 phần địa chỉ (trước đây bot ghép "h hành chính giùm mình nha b" vào địa chỉ đơn)
_DELIVERY_STRONG_RE = re.compile(
    r"(?<!\w)(?:giờ hành chính|gio hanh chinh|h hành chính|h hanh chinh|giao hành chính|sang tuần|sang tuan|tuần sau|tuan sau|"
    r"tuần tới|tuan toi|cuối tuần|cuoi tuan|đầu tuần|dau tuan|giờ nghỉ trưa|ngoài giờ (?:làm|hành chính)|gọi trước|goi truoc|"
    r"(?:sau|trước|truoc|từ|tu|tầm|tam)\s+\d{1,2}\s*(?:h|g|giờ|gio)(?:\s*\d{0,2})?(?:\s*(?:sáng|chiều|tối|trưa))?|"
    r"buổi (?:sáng|chiều|tối|trưa)|chủ nhật|thứ\s*(?:[2-7]|hai|ba|tư|năm|sáu|bảy))(?!\w)")
_DELIVERY_WEAK_RE = re.compile(
    r"(?<!\w)(?:giao|ship|nhận hàng|nhận)\s+(?:hàng\s+)?(?:vào\s+|lúc\s+)?(?:sáng|chiều|tối|trưa|ngày mai|mai)(?!\w)")
_DELIVERY_VERB_RE = re.compile(r"(?<!\w)(?:giao|ship|nhận|gọi|goi|đi giao)(?!\w)")
_NOTE_TAIL_RE = re.compile(
    r"(?i)(?:\s+(?:giùm|giúp|dùm|hộ|gium|giup|dum)(?:\s+(?:mình|minh|m|em|e|anh|a|chị|c|tôi|t|tui))?)?"
    r"(?:\s+(?:nha|nhé|nhe|nhá|ạ|với|nghen|nhen|nhaa))?(?:\s+(?:b|bạn|ban|shop|s|em|e|ạ|a|anh|chị))?\s*[.!]*\s*$")


def _is_delivery_clause(cl: str) -> bool:
    c = (cl or "").lower()
    if "?" in c or re.search(r"(?<!\w)(?:được không|đc không|dc ko|được ko|đc ko|có được|không ạ|ko ạ)(?!\w)", c):
        return False   # câu hỏi "giao giờ hành chính được không" để phần chính sách trả lời
    if re.search(r"(?<!\w)(?:giờ hành chính|gio hanh chinh|h hành chính|h hanh chinh|gọi trước|goi truoc)(?!\w)", c):
        return True
    return bool(_DELIVERY_WEAK_RE.search(c) or (_DELIVERY_STRONG_RE.search(c) and _DELIVERY_VERB_RE.search(c)))


def clean_note(note: str) -> str:
    out = re.sub(r"\s+", " ", _NOTE_FILLER_RE.sub(" ", note or "")).strip(" ,.;:-!")
    for _ in range(2):
        out = _NOTE_TAIL_RE.sub("", out).strip(" ,.;:-!")
    return re.sub(r"(?i)(?<!\w)h (hành chính|hanh chinh)", r"giờ \1", out)


def split_delivery_note(text: str) -> Tuple[str, str]:
    """Tách câu dặn giờ / ngày giao khỏi tin: ("12 lê lợi, tp hcm", "Sang tuần giao giờ hành chính").
    Câu không có dặn giờ giao thì trả nguyên văn, ghi chú rỗng."""
    raw = text or ""
    if not (_DELIVERY_STRONG_RE.search(raw.lower()) or _DELIVERY_WEAK_RE.search(raw.lower())):
        return raw, ""
    lines_out, notes = [], []
    for line in raw.split("\n"):
        kept = []
        for cl in re.split(r"\s*[,;!]\s*|\.\s+", line):
            if not cl.strip():
                continue
            if not _is_delivery_clause(cl):
                kept.append(cl)
                continue
            # "12 lê lợi giao giờ hành chính": giữ phần địa chỉ đứng trước chữ "giao"
            low = cl.lower()
            v = [m for m in _DELIVERY_VERB_RE.finditer(low)]
            head = cl[:v[0].start()].strip() if v else ""
            if head and re.search(r"\d", head) and len(re.findall(r"[^\W\d_]{2,}", head)) >= 2 \
                    and not _DELIVERY_STRONG_RE.search(head.lower()):
                kept.append(head)
                cl = cl[v[0].start():]
            n = clean_note(cl)
            if n:
                notes.append(n)
        lines_out.append(", ".join(kept))
    rest = "\n".join(x for x in lines_out if x.strip())
    return rest, "; ".join(dict.fromkeys(notes))


def note_reply(note: str, order_done: bool, goi: str = "anh") -> str:
    """Đã ghi chú cho shipper. Đơn đã chốt thì chỉ cảm ơn, không hỏi thêm."""
    note = re.sub(r"(?i)\s*(?:nha|nhé|nhe|nhá|ạ|với|giúp|giùm|dùm)(?:\s+(?:em|e|shop|bạn|ban))?\s*[.!]*$", "", note).strip() or note
    head = f"Dạ em ghi chú \"{note}\" cho shipper rồi nha {goi}"
    return f"{head}, em cảm ơn {goi} ạ ❤️" if order_done else f"{head}."
