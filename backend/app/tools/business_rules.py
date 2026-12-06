import re
from typing import Dict, List, Union, Optional, Any

# Danh mục nhóm sản phẩm & bảng size chuẩn theo hệ thống Fitman
DANH_MUC_NHOM = {
    "nhom_1": ["1", "5", "4", "6", "15", "20", "17", "16", "19"],
    "nhom_2": ["9", "10", "11", "12", "3", "8", "14", "2", "7"],
    "nhom_3": ["Q1", "Q2", "Q3", "Q4"],
    "nhom_4": ["21", "22", "23", "24", "W1", "W2", "28", "29", "W7"],
    "nhom_5": ["34", "36", "35", "39", "31", "30", "32", "Q6", "Q7"],
    "nhom_6": ["43", "44", "45", "46", "47"],
    "bang_size": ["bang size", "size", "bảng size", "bảng số đo", "bang so do", "form size"]
}

# Tạo bảng tra cứu ngược từ mã -> ảnh tương đối
ANH_THEO_MA = {}
for ten_nhom, danh_sach_ma in DANH_MUC_NHOM.items():
    duong_dan = f"/static/products/{ten_nhom}.jpg"
    for ma in danh_sach_ma:
        ANH_THEO_MA[ma.upper()] = duong_dan
        ANH_THEO_MA[ma.lower()] = duong_dan

ALL_ANH_QUAN = ["/static/products/nhom_3.jpg", "/static/products/nhom_5.jpg"]
ALL_ANH_AO = [
    "/static/products/nhom_1.jpg",
    "/static/products/nhom_2.jpg",
    "/static/products/nhom_4.jpg",
    "/static/products/nhom_5.jpg",
    "/static/products/nhom_6.jpg"
]
ANH_BANG_SIZE = ["/static/products/bang_size.jpg"]


def chuan_hoa_ma_quan(text: str) -> str:
    """
    Chuẩn hóa các mã quần dính liền (như 'quần 124', 'q124', 'quan 12', 'quần 134', 'quần 24', 'quần 1234')
    thành dạng danh sách mã riêng biệt (như 'quần 1, 2, 4').
    Quần short của Fitman chỉ có các mã đơn lẻ: 1, 2, 3, 4, 6, 7.
    """
    if not text:
        return text

    pattern = re.compile(
        r'(?i)\b(quần|quan|q|short|đùi)\s*([123467]{2,4})\b'
    )

    def replace_match(m):
        prefix = m.group(1)
        digits = m.group(2)
        clean_prefix = "quần" if prefix.lower() in ("q", "quần", "quan") else prefix
        formatted_numbers = ", ".join(digits)
        return f"{clean_prefix} {formatted_numbers}"

    return pattern.sub(replace_match, text)


_MA_QUAN_HOP_LE = {"1", "2", "3", "4", "6", "7"}
_TU_AO = {"áo", "ao", "mẫu", "mau", "mã", "ma", "aó"}
_TU_QUAN = {"quần", "quan", "short", "đùi", "dui", "qd", "quần đùi", "quàn", "quầm", "qần", "qan"}
_TU_DEM = {"cái", "cai", "món", "mon", "bộ", "bo", "chiếc", "chiec"}
# Các từ nối được phép nằm giữa danh sách mã ("áo 1, 6 và 15")
_TU_NOI = {"và", "va", "với", "voi", "số", "so", "+", "&", ",", "-", "/", "lun", "luôn"}
# Động từ chọn: số đứng ngay sau là mã áo ("lấy 46", "đổi qua 47", "chốt 30")
_TU_CHON = {"lấy", "lay", "thêm", "them", "chốt", "chot", "đặt", "dat", "qua", "sang", "thành", "thanh"}


def _ma_ao_hop_le() -> set:
    """Mã áo shop có thật: theo ảnh nhóm, catalog web, mẫu mới thêm qua Telegram và mã ghi trên ảnh mẫu mới ('46', 'W1', 'B2', 'R9'...).
    Không có mã M1, M2 (chủ shop xác nhận 2026-12-04)."""
    import json as _json
    import os as _os
    codes = {k.upper() for k in ANH_THEO_MA if not k.upper().startswith("Q") and re.fullmatch(r"[A-Za-z]{0,2}\d{1,2}", k)}
    base = _os.path.join(_os.path.dirname(_os.path.dirname(__file__)), "data")
    try:
        with open(_os.path.join(base, "catalog_individual.json"), encoding="utf-8") as f:
            for sp in _json.load(f):
                sid = str(sp.get("id", "")).upper()
                m = re.fullmatch(r"(CBUM|WOLVES)_(\d+)(?:_\w+)?", sid)
                if m:
                    # CBUM_46 -> mẫu 46, WOLVES_03 -> W3
                    codes.add(str(int(m.group(2))) if m.group(1) == "CBUM" else f"W{int(m.group(2))}")
                elif re.fullmatch(r"[A-Z]{1,2}\d{1,2}", sid):
                    codes.add(sid)
    except Exception:
        pass
    try:
        from app.services.new_models_service import get_new_models, get_old_models, model_codes
        for mdl in list(get_new_models()) + list(get_old_models()):
            codes.update(c for c in model_codes(mdl) if re.fullmatch(r"[A-Z]{0,2}\d{1,2}", c))
    except Exception:
        pass
    return codes


# Tên gọi mẫu theo chữ -> mã ("2 mẫu bóng rổ trắng đen" -> B2, B1). Chủ shop chốt: B1 đen, B2 trắng
# So khớp trên chữ BỎ DẤU nên "bóng rỗ", "bong ro", "trăng" (gõ thiếu dấu) vẫn hiểu
_TEN_MAU = [
    {"pattern": r"bong ro|basketball", "ten": "bóng rổ", "mau": {"den": "B1", "trang": "B2"}},
]


def bo_dau(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFD", text or "")
    t = "".join(ch for ch in t if unicodedata.category(ch) != "Mn")
    return t.replace("đ", "d").replace("Đ", "D")


def phan_tich_ma_chon(text: str) -> Dict[str, Any]:
    """
    Đọc chính xác các mã khách chọn trong tin nhắn — KHÔNG để AI tự đếm (AI hay đếm sai).
    Ví dụ:
      "mẫu 1 6 quần 4"            -> áo 1, áo 6, quần Q4  = 3 món
      "mẫu 1 mẫu 6 quần mẫu 4"    -> áo 1, áo 6, quần Q4  = 3 món
      "lấy áo 30 31 quần 124"     -> áo 30, áo 31, Q1, Q2, Q4 = 5 món
      "áo W1, B2 và q6"           -> áo B2, quần Q6 (W1 không có -> khong_ro)
      "2 mẫu bóng rổ trắng đen, quần 4" -> áo B2, áo B1, quần Q4 = 3 món
    Trả thêm:
      khong_ro:  mã khách gõ nhưng shop không có (ví dụ "M8") -> phải hỏi lại khách
      so_mon_noi: số món khách nói ("lấy 2 áo") -> nếu nhiều hơn số mã đọc được thì hỏi lại mẫu nào
    Số đứng một mình không có chữ "áo/mẫu/quần" phía trước thì bỏ qua (có thể là cân nặng, số lượng...).
    """
    result: Dict[str, Any] = {"ao": [], "quan": [], "so_luong": 0, "khong_ro": [], "so_ao_noi": 0, "so_quan_noi": 0, "hoi_mau": []}
    if not text:
        return result
    import unicodedata
    low = unicodedata.normalize("NFC", text).lower()
    # Bỏ các cụm số đo / tiền / SĐT để không đọc nhầm thành mã
    # "m8 80kg" = cao 1m80 nặng 80kg, không phải mẫu M8
    co_so_do = bool(re.search(r"\d\s*(?:kg|kí|ký|ki|cân|can)\b|nặng|nang|\bcao\b", low) or re.search(r"\bm\d{1,2}\s+\d{2,3}\b", low))
    low = re.sub(r"\d+(?:[.,]\d+)?\s*(?:kg|kí|ký|ki|cân|can|cm|m\d*|k|tr|đ|d|nghìn|ngàn|lít)\b", " ", low)
    low = re.sub(r"\b1m\d{1,2}\b", " ", low)
    if co_so_do:
        low = re.sub(r"\bm\d{1,2}\b", " ", low)
    low = re.sub(r"\b0\d{8,10}\b", " ", low)
    tokens = re.findall(r"[a-zà-ỹđ]+\d*|\d+|[,+&/-]", low)
    ma_ao_co = _ma_ao_hop_le()

    group: Dict[str, Any] = {}  # "2 áo 46" -> nhóm số lượng 2 chỉ có 1 mã -> 2 cái áo 46

    def add(lst: List[str], code: str) -> None:
        if code not in lst:
            lst.append(code)
            kind = "ao" if lst is result["ao"] else "quan" if lst is result["quan"] else ""
            if group and kind == group.get("kind"):
                group["codes"].append((lst, code))

    def close_group() -> None:
        if group and len(group["codes"]) == 1 and group["qty"] > 1:
            lst, code = group["codes"][0]
            lst.extend([code] * (group["qty"] - 1))
        group.clear()

    mode: Optional[str] = None
    just_said_quan = False  # "quần mẫu 4" = quần Q4, không phải áo 4
    after_qty = False       # vừa đọc "2 áo": số kế tiếp đứng trước "quần/áo" vẫn là số lượng ("2 áo 1 quần")
    for i, tok in enumerate(tokens):
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        prev_is_qty = i > 0 and tokens[i - 1].isdigit() and after_qty
        if tok in _TU_QUAN:
            mode = "quan"
            just_said_quan = not prev_is_qty  # "1 quần mẫu 46": "mẫu" mở danh sách áo
            continue
        if tok in _TU_AO:
            if not (just_said_quan and tok not in {"áo", "ao", "aó"}):
                mode = "ao"
            just_said_quan = False
            continue
        just_said_quan = False
        m_q = re.fullmatch(r"q(\d)", tok)
        if m_q:
            if m_q.group(1) in _MA_QUAN_HOP_LE:
                add(result["quan"], f"Q{m_q.group(1)}")
            else:
                add(result["khong_ro"], tok.upper())
            mode = "quan"
            continue
        if re.fullmatch(r"[a-z]{1,2}\d{1,2}", tok):
            # Mã chữ + số (B1, W7, R3, YL10, M1). Không có trong shop thì phải hỏi lại, không được bịa
            add(result["ao"] if tok.upper() in ma_ao_co else result["khong_ro"], tok.upper())
            mode = "ao"
            continue
        if tok.isdigit():
            # "2 áo", "2 mẫu", "3 cái", "1 quần" = SỐ LƯỢNG, không phải mã
            if (mode in (None, "chon") or after_qty) and len(tok) == 1 and (nxt in _TU_AO or nxt in _TU_QUAN or nxt in _TU_DEM):
                if nxt in _TU_QUAN:
                    result["so_quan_noi"] += int(tok)
                else:
                    result["so_ao_noi"] += int(tok)
                close_group()
                group.update({"qty": int(tok), "codes": [], "kind": "quan" if nxt in _TU_QUAN else "ao"})
                after_qty = True
                continue
            after_qty = False
            if mode == "quan":
                if all(ch in _MA_QUAN_HOP_LE for ch in tok) and 1 <= len(tok) <= 4:
                    for ch in tok:
                        add(result["quan"], f"Q{ch}")
                else:
                    add(result["khong_ro"], f"quần {tok}")
            elif mode in ("ao", "chon"):
                if len(tok) <= 2 and str(int(tok)) in ma_ao_co:
                    add(result["ao"], str(int(tok)))
                else:
                    add(result["khong_ro"], f"mẫu {tok}")
            continue
        if tok in _TU_DEM:
            if after_qty:
                mode = "ao"  # "2 cái 46"
            continue
        if tok in _TU_NOI:
            continue
        if tok in _TU_CHON:
            if mode not in ("ao", "quan"):
                mode = "chon"
            continue
        # Gặp từ khác (ví dụ "size", "nặng", "giao") thì kết thúc danh sách mã
        mode = None
    close_group()

    # Mẫu gọi theo tên ("bóng rổ trắng đen"); so khớp trên chữ bỏ dấu
    khong_dau = bo_dau(low)
    for ten_mau in _TEN_MAU:
        m = re.search(ten_mau["pattern"], khong_dau)
        if not m:
            continue
        sau = khong_dau[m.end():m.end() + 25]
        chon = []
        for mau_sac, code in ten_mau["mau"].items():
            # "2 đen 1 trắng" -> 2 cái B1, 1 cái B2
            mm = re.search(rf"(?:\b(\d)\s*(?:cai|ao|chiec)?\s*)?\b{mau_sac}\b", sau)
            if mm:
                for _ in range(max(1, int(mm.group(1) or 1))):
                    chon.append((mm.start(), code))
        if not chon:
            if result["so_ao_noi"] >= len(ten_mau["mau"]):
                # "2 áo bóng rổ" mà bóng rổ chỉ có 2 mẫu -> lấy cả 2
                chon = list(enumerate(ten_mau["mau"].values()))
            else:
                # "lấy áo bóng rổ" chưa nói màu -> hỏi lại màu
                lua_chon = " hay ".join(f"{'đen' if k == 'den' else 'trắng'} ({v})" for k, v in ten_mau["mau"].items())
                result.setdefault("hoi_mau", []).append(f"Áo {ten_mau['ten']} anh lấy màu {lua_chon} ạ?")
        for _, code in sorted(chon, key=lambda x: x[0]):
            if code not in result["ao"] or [c for _, c in chon].count(code) > result["ao"].count(code):
                result["ao"].append(code)

    result["so_luong"] = len(result["ao"]) + len(result["quan"])
    return result


def mon_con_thieu(chon: Dict[str, Any]) -> int:
    """Số món khách nói mà chưa rõ mẫu nào (khách nói 2 áo nhưng chỉ đọc được 1 mã áo)."""
    return max(0, chon.get("so_ao_noi", 0) - len(chon.get("ao", []))) + \
        max(0, chon.get("so_quan_noi", 0) - len(chon.get("quan", [])))


def mo_ta_ma_chon(chon: Dict[str, Any]) -> str:
    """{'ao': ['1','6'], 'quan': ['Q4']} -> 'áo 1, áo 6, quần Q4'"""
    parts = []
    for loai, ds in (("áo", chon.get("ao", [])), ("quần", chon.get("quan", []))):
        seen = []
        for c in ds:
            if c not in seen:
                seen.append(c)
        for c in seen:
            n = ds.count(c)
            parts.append(f"{n} {loai} {c}" if n > 1 else f"{loai} {c}")
    return ", ".join(parts)


def tim_anh_san_pham(ma_san_pham_hoac_tu_khoa: str) -> Dict[str, Any]:
    """
    Tìm danh sách ảnh sản phẩm hoặc bảng size dựa trên mã sản phẩm hoặc từ khóa tìm kiếm.
    Hỗ trợ gửi tất cả ảnh cho nhóm quần hoặc nhóm áo khi khách hỏi chung.
    """
    if not ma_san_pham_hoac_tu_khoa:
        return {"ma": "", "image_url": "", "image_urls": [], "found": False}

    # Tiền xử lý chuẩn hóa mã quần dính liền (ví dụ: 'quần 124' -> 'quần 1, 2, 4')
    ma_san_pham_hoac_tu_khoa = chuan_hoa_ma_quan(str(ma_san_pham_hoac_tu_khoa))

    tu_khoa = ma_san_pham_hoac_tu_khoa.strip()
    tu_khoa_lower = tu_khoa.lower()
    tu_khoa_upper = tu_khoa.upper()

    # Chuẩn hóa "quần mẫu N" hoặc "quần 123" -> "Q{N}" trước khi xử lý
    _quan_mau_map = {
        "quần mẫu 1": "Q1", "quan mau 1": "Q1", "mau quan 1": "Q1",
        "quần mẫu 2": "Q2", "quan mau 2": "Q2", "mau quan 2": "Q2",
        "quần mẫu 3": "Q3", "quan mau 3": "Q3", "mau quan 3": "Q3",
        "quần mẫu 4": "Q4", "quan mau 4": "Q4", "mau quan 4": "Q4",
        "quần mẫu 6": "Q6", "quan mau 6": "Q6", "mau quan 6": "Q6",
        "quần mẫu 7": "Q7", "quan mau 7": "Q7", "mau quan 7": "Q7",
    }
    for _phrase, _code in _quan_mau_map.items():
        if _phrase in tu_khoa_lower:
            tu_khoa = _code
            tu_khoa_lower = _code.lower()
            tu_khoa_upper = _code.upper()
            break

    image_urls: List[str] = []

    # Ưu tiên kiểm tra: Nếu câu chat có chứa mã mẫu cụ thể (do shop tự đặt như B1, B2, 48, W8... hoặc mã chuẩn W1, Q1...)
    # thì trả về đúng ảnh của mã đó, không rơi vào các danh mục chung chung!
    found_specific_codes = []
    try:
        from app.services.new_models_service import find_model_by_id
        m_direct = find_model_by_id(tu_khoa)
        # Mã có ảnh riêng (vd mẫu 4, 10 nằm trong ảnh tổng hợp bán chạy): gửi ảnh riêng của mẫu, không gửi lại ảnh tổng hợp
        if m_direct and m_direct.get("codes") and tu_khoa_upper in ANH_THEO_MA:
            m_direct = None
        if m_direct and m_direct.get("image_url"):
            found_specific_codes.append(m_direct["image_url"])
    except Exception:
        pass

    if not found_specific_codes and tu_khoa_upper in ANH_THEO_MA:
        found_specific_codes.append(ANH_THEO_MA[tu_khoa_upper])

    # Nhận diện từ khóa tên mẫu đặc biệt (Basketball, ...)
    if not found_specific_codes and any(k in tu_khoa_lower for k in ["basketball", "bóng rổ", "bong ro"]):
        if any(c in tu_khoa_lower for c in ["đen", "den", "black"]):
            found_specific_codes.append("/static/products/new_models/model_B1.jpg")
        elif any(c in tu_khoa_lower for c in ["trắng", "trang", "white"]):
            found_specific_codes.append("/static/products/new_models/model_B2.jpg")
        else:
            found_specific_codes.extend(["/static/products/new_models/model_B1.jpg", "/static/products/new_models/model_B2.jpg"])

    if not found_specific_codes:
        for word in tu_khoa.split():
            w_clean = word.strip(".,;:?!-_/#").upper()
            if not w_clean:
                continue
            try:
                from app.services.new_models_service import find_model_by_id
                m = find_model_by_id(w_clean)
                if m and m.get("codes") and w_clean in ANH_THEO_MA:
                    m = None  # mã có ảnh riêng: dùng ảnh riêng (bên dưới)
                if m and m.get("image_url") and m["image_url"] not in found_specific_codes:
                    found_specific_codes.append(m["image_url"])
            except Exception:
                pass
            if w_clean in ANH_THEO_MA and (len(w_clean) > 1 or any(k in tu_khoa_lower for k in [f"mẫu {w_clean.lower()}", f"mã {w_clean.lower()}", f"áo {w_clean.lower()}", f"quần {w_clean.lower()}"])):
                if ANH_THEO_MA[w_clean] not in found_specific_codes:
                    found_specific_codes.append(ANH_THEO_MA[w_clean])

    if found_specific_codes:
        image_urls = found_specific_codes

    # 0a. Khách hỏi xem MẪU MỚI ("mẫu mới", "mẫu áo mới", "áo mới", "quần mới", "2026", "hàng mới", "mới về", "mới nhất", "new"...)
    elif (
        any(k in tu_khoa_lower for k in [
            "mẫu mới", "mau moi", "mẫu áo mới", "mau ao moi", "mẫu quần mới", "mau quan moi",
            "áo mới", "ao moi", "quần mới", "quan moi", "hàng mới", "hang moi",
            "mới về", "moi ve", "mới nhất", "moi nhat", "2026", "bộ sưu tập mới"
        ])
        or (bool(re.search(r'\b(mới|moi|new)\b', tu_khoa_lower)) and not tu_khoa_lower.startswith("new_"))
    ):
        try:
            from app.services.new_models_service import get_new_models
            new_models = get_new_models()
            if new_models:
                image_urls = [m["image_url"] for m in new_models if m.get("image_url")][:2]
        except Exception:
            pass
        if not image_urls:
            image_urls = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]

    # 0b. Khách hỏi xem THÊM MẪU / CÒN MẪU NÀO NỮA / MẪU KHÁC / MẪU CŨ / BỘ SƯU TẬP TRƯỚC
    # CHỈ KHI NÀO KHÁCH HỎI CÁC CÂU NÀY MỚI GỬI NHỮNG ẢNH CÒN LẠI!
    elif any(k in tu_khoa_lower for k in [
        "còn mẫu nào nữa", "con mau nao nua", "còn mẫu nào ko", "con mau nao ko", "còn mẫu ko", "con mau ko",
        "thêm mẫu", "them mau", "xem thêm mẫu", "xem them mau", "muốn xem thêm mẫu", "muon xem them mau",
        "gửi thêm mẫu", "gui them mau", "cho thêm mẫu", "cho them mau", "còn mẫu nào", "con mau nao",
        "mẫu khác", "mau khac", "mẫu nào khác", "mau nao khac", "mẫu khác đâu", "xem mẫu khác",
        "mẫu cũ", "mau cu", "mẫu trước", "mau truoc", "bộ sưu tập cũ", "bo suu tap cu"
    ]):
        image_urls = list(ALL_ANH_AO)
        try:
            from app.services.new_models_service import get_old_models
            for m in get_old_models():
                img = m.get("image_url")
                if img and img not in image_urls:
                    image_urls.append(img)
        except Exception:
            pass

    # 0c. Khách hỏi xem TẤT CẢ ("tất cả", "tat ca", "xem hết", "xem all", "tất cả mẫu", "toàn bộ", "xem tất cả")
    elif any(k in tu_khoa_lower for k in ["tất cả", "tat ca", "xem hết", "xem het", "all", "xem all", "tất cả mẫu", "tat ca mau", "toàn bộ", "toan bo"]):
        image_urls = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"] + list(ALL_ANH_AO) + list(ALL_ANH_QUAN)
        try:
            from app.services.new_models_service import get_old_models
            for m in get_old_models():
                img = m.get("image_url")
                if img and img not in image_urls:
                    image_urls.append(img)
        except Exception:
            pass

    # 0d. Khách mới chat hỏi xem mẫu chung chung hoặc xem mẫu áo ("cho xem mẫu", "xem mẫu", "mẫu đâu", "cho xem mau", "xem mau", "sản phẩm", "san pham", "mẫu áo", "mau ao", "ảnh áo", "anh ao", "xem áo", "xem ao", "cac mau ao", "các mẫu áo", "gửi áo", "gửi mẫu", "gui mau", "áo", "ao", "áo thun", "ao thun")
    # QUY TẮC TUYỆT ĐỐI: CHỈ GỬI ĐÚNG 2 ẢNH MÃ MỚI ĐỂ TRÁNH SPAM KHÁCH
    elif any(k in tu_khoa_lower for k in [
        "cho xem mẫu", "xem mẫu", "mẫu đâu", "cho xem mau", "xem mau", "sản phẩm", "san pham",
        "mẫu áo", "mau ao", "ảnh áo", "anh ao", "xem áo", "xem ao", "cac mau ao", "các mẫu áo",
        "gửi áo", "gửi mẫu", "gui mau", "áo thun", "ao thun", "có mẫu nào", "co mau nao"
    ]) or tu_khoa_lower in ("mẫu", "mau", "áo", "ao"):
        try:
            from app.services.new_models_service import get_new_models
            new_models = get_new_models()
            if new_models:
                image_urls = [m["image_url"] for m in new_models if m.get("image_url")][:2]
        except Exception:
            pass
        if not image_urls:
            image_urls = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]
        image_urls = image_urls[:2]

    # 1. Khách hỏi xem toàn bộ ảnh Quần
    elif any(k in tu_khoa_lower for k in ["quần", "quan", "short", "đùi"]):
        matched_specific = False
        for q_code in ["Q1", "Q2", "Q3", "Q4", "Q6", "Q7"]:
            if q_code.lower() in tu_khoa_lower.split() or q_code in tu_khoa_upper.split() or q_code.lower() in tu_khoa_lower:
                if ANH_THEO_MA.get(q_code) and ANH_THEO_MA[q_code] not in image_urls:
                    image_urls.append(ANH_THEO_MA[q_code])
                matched_specific = True
        for word in tu_khoa.split():
            w_clean = word.strip(".,;:?!-_").upper()
            try:
                from app.services.new_models_service import find_model_by_id
                m = find_model_by_id(w_clean)
                if m and m.get("image_url") and m["image_url"] not in image_urls:
                    image_urls.append(m["image_url"])
                    matched_specific = True
            except Exception:
                pass
        if not matched_specific:
            image_urls = ALL_ANH_QUAN

    # 2. Khách hỏi xem toàn bộ ảnh Áo hoặc xem mẫu chung
    elif tu_khoa_lower in ("áo", "ao") or any(k in tu_khoa_lower for k in ["mẫu áo", "ảnh áo", "áo thun", "xem áo", "cac mau ao", "các mẫu áo"]):
        matched_specific = False
        for word in tu_khoa.split():
            w_clean = word.strip(".,;:?!-_").upper()
            if w_clean in ANH_THEO_MA:
                if ANH_THEO_MA[w_clean] not in image_urls:
                    image_urls.append(ANH_THEO_MA[w_clean])
                matched_specific = True
            else:
                try:
                    from app.services.new_models_service import find_model_by_id
                    m = find_model_by_id(w_clean)
                    if m and m.get("image_url") and m["image_url"] not in image_urls:
                        image_urls.append(m["image_url"])
                        matched_specific = True
                except Exception:
                    pass
        if not matched_specific:
            image_urls = ALL_ANH_AO

    # 3. Khách hỏi bảng size
    elif any(k in tu_khoa_lower for k in ["bảng size", "bang size", "bảng số đo", "bang so do", "size chart", "form size"]):
        image_urls = ANH_BANG_SIZE

    # 4. Tra cứu theo mã nhóm cụ thể (nhom_1, nhom_2, ...)
    elif tu_khoa_lower in DANH_MUC_NHOM:
        image_urls = [f"/static/products/{tu_khoa_lower}.jpg"]

    # 5. Tra cứu theo mã sản phẩm cụ thể (1, 5, 21, W1, Q1, 43, 48, W8, Q8, ...)
    elif tu_khoa_upper in ANH_THEO_MA:
        image_urls = [ANH_THEO_MA[tu_khoa_upper]]

    else:
        # Kiểm tra xem mã có nằm trong danh mục mẫu do chủ shop tự đặt không
        try:
            from app.services.new_models_service import find_model_by_id
            m = find_model_by_id(tu_khoa)
            if m and m.get("image_url"):
                image_urls = [m["image_url"]]
        except Exception:
            pass

        # 6. Nếu chưa tìm thấy mã trực tiếp, tìm mã trong từng từ của câu chat
        if not image_urls:
            for word in tu_khoa.split():
                w_clean = word.strip(".,;:?!-_").upper()
                if w_clean in ANH_THEO_MA:
                    if ANH_THEO_MA[w_clean] not in image_urls:
                        image_urls.append(ANH_THEO_MA[w_clean])
                else:
                    try:
                        from app.services.new_models_service import find_model_by_id
                        m = find_model_by_id(w_clean)
                        if m and m.get("image_url") and m["image_url"] not in image_urls:
                            image_urls.append(m["image_url"])
                    except Exception:
                        pass

    # Không thêm fallback "ao" ở đây vì dễ match sai (vd: "bao", "bao nhiêu")

    return {
        "ma": tu_khoa,
        "image_url": image_urls[0] if image_urls else "",
        "image_urls": image_urls,
        "found": bool(image_urls)
    }


# Size lớn nhất XL mặc được tới 105kg (theo chính sách shop). Nặng hơn thì báo khách KHÔNG có size, không ép XL.
MAX_CAN_NANG_KG = 105


def tinh_size(can_nang: float, chieu_cao: Optional[float] = None, loai_san_pham: str = "cả hai") -> dict:
    if can_nang <= 0:
        raise ValueError("Cân nặng phải lớn hơn 0")
    if chieu_cao is not None and chieu_cao <= 0:
        raise ValueError("Chiều cao phải lớn hơn 0")
    
    has_height = chieu_cao is not None and chieu_cao > 0
    if has_height:
        if chieu_cao > 3:
            chieu_cao = chieu_cao / 100
    else:
        chieu_cao = 1.70  # Chiều cao trung bình giả định

    # --- Size Áo ---
    if can_nang < 60:
        ao = "S"
    elif can_nang <= 72:
        ao = "M"
    elif can_nang <= 81:
        ao = "L"
    else:
        ao = "XL"

    # Upsize áo nếu chiều cao < 1.65 (chỉ khi có chiều cao thực tế)
    ly_do = ""
    if has_height and chieu_cao < 1.65:
        upsize_map = {"S": "M", "M": "L", "L": "XL", "XL": "XL"}
        ao = upsize_map[ao]
        ly_do = "Chiều cao dưới 1m65 nên tự động up 1 size áo để mặc thoải mái. "

    # --- Size Quần ---
    # Quần chỉ có M, L, XL chia đều 55-100kg
    if can_nang <= 66:
        quan = "M"
    elif can_nang <= 75:
        quan = "L"
    else:
        quan = "XL"

    # Ghi chú form rộng cho khách nặng ký (>= 90kg, 100kg+)
    if can_nang >= 90:
        ly_do += f"Form Oversize CBUM rộng rãi, vai to giấu bụng cực tốt, người {can_nang}kg mặc size XL vừa vặn thoải mái!"

    # --- Trả kết quả theo loại sản phẩm ---
    if loai_san_pham == "áo":
        final_size = f"Áo {ao}"
    elif loai_san_pham == "quần":
        final_size = f"Quần {quan}"
    else:
        final_size = f"Áo {ao}, Quần {quan}"

    if can_nang > MAX_CAN_NANG_KG:
        return {
            "size": "Không có size",
            "het_size": True,
            "can_nang": can_nang,
            "chieu_cao": chieu_cao if has_height else 1.70,
            "ly_do": f"Size lớn nhất XL chỉ mặc vừa tới {MAX_CAN_NANG_KG}kg. KHÔNG có size cho {can_nang}kg: báo khách thật lòng, KHÔNG nói 'có ạ', KHÔNG xin SĐT/địa chỉ."
        }

    return {
        "size": final_size,
        "can_nang": can_nang,
        "chieu_cao": chieu_cao if has_height else 1.70,
        "ly_do": ly_do if ly_do else f"Form chuẩn theo {can_nang}kg."
    }


def tinh_gia(so_luong: int) -> dict:
    if so_luong <= 0:
        raise ValueError("Số lượng phải lớn hơn 0")

    don_gia_co_ban = 150000

    upsell_hint = ""
    if so_luong == 1:
        phi_ship = 30000
        freeship = False
        tong_tien = 180000
        chi_tiet = "1 món: 150.000đ + 30.000đ phí ship = 180.000đ"
        upsell_hint = "Gợi ý 1 câu ngắn: thêm 1 món chỉ 120k nữa là combo 2 món 300k freeship."
    elif so_luong == 2:
        phi_ship = 0
        freeship = True
        tong_tien = 300000
        chi_tiet = "2 món: 300.000đ (Freeship)"
        upsell_hint = "Gợi ý 1 câu ngắn: thêm 1 món chỉ 100k nữa là combo 3 món 400k freeship."
    elif so_luong == 3:
        phi_ship = 0
        freeship = True
        tong_tien = 400000
        chi_tiet = "3 món: 400.000đ combo ưu đãi (Freeship)"
    else:
        phi_ship = 0
        freeship = True
        tong_tien = 400000 + (so_luong - 3) * 130000
        chi_tiet = f"{so_luong} món: 400.000đ combo 3 món + {(so_luong - 3) * 130000:,}đ ({so_luong - 3} món thêm x 130k) = {tong_tien:,}đ (Freeship)"

    tong_tien_format = f"{tong_tien:,}".replace(",", ".") + "đ"

    res = {
        "so_luong": so_luong,
        "don_gia_co_ban": don_gia_co_ban,
        "phi_ship": phi_ship,
        "freeship": freeship,
        "tong_tien": tong_tien,
        "tong_tien_format": tong_tien_format,
        "chi_tiet": chi_tiet
    }
    if upsell_hint:
        res["upsell_hint"] = upsell_hint
    return res


def goi_y_upsell(so_luong: int, danh_sach_mon: Optional[Union[List[str], str]] = None) -> dict:
    """
    Gợi ý kịch bản upsell thông minh theo hành vi chọn đồ của khách:
    1. Khách mua 1 món (150k + 30k ship):
       - Gợi ý thêm 1 món chéo (mua áo -> gợi ý quần đùi; mua quần -> gợi ý áo thun gym).
       - Trở thành combo 2 món 300k FREESHIP (bù thêm 120k).
    2. Khách mua 2 món (300k freeship):
       - Gợi ý thêm 1 món chéo (mua 2 quần -> offer thêm 1 áo; mua 2 áo -> offer thêm 1 quần).
       - CHỈ CẦN THÊM ĐÚNG 100K là được combo 3 món 400k cực hời (thay vì giá lẻ 150k)!
    """
    if isinstance(danh_sach_mon, str):
        danh_sach_mon = [danh_sach_mon]
    danh_sach_mon = danh_sach_mon or []
    text_mon = " ".join(danh_sach_mon).lower()

    co_ao = any(k in text_mon for k in ["áo", "ao", "thun", "oversize", "cbum", "wolves"])
    co_quan = any(k in text_mon for k in ["quần", "quan", "short", "đùi", "dui", "q1", "q2", "q3", "q4", "q6", "q7"])

    if co_ao and not co_quan:
        loai_hien_tai = "áo"
        loai_goi_y = "quần đùi tập gym"
    elif co_quan and not co_ao:
        loai_hien_tai = "quần"
        loai_goi_y = "áo thun oversize tập gym"
    else:
        loai_hien_tai = "sản phẩm"
        loai_goi_y = "áo hoặc quần đùi tập gym"

    if so_luong == 1:
        loi_khuyen = (
            f"Dạ 1 món là 150k + 30k ship ạ, anh thêm 1 {loai_goi_y} chỉ 120k nữa là 300k freeship, anh lấy thêm không? 🔥"
        )
        return {
            "so_luong_hien_tai": 1,
            "gia_hien_tai": "180.000đ (gồm 30k ship)",
            "loi_khuyen_upsell": loi_khuyen,
            "combo_muc_tieu": "2 món 300.000đ (Freeship)",
            "so_tien_bu_them": "120.000đ",
            "mon_goi_y": loai_goi_y
        }
    elif so_luong == 2:
        loi_khuyen = (
            f"Dạ 300k freeship ạ, thêm 1 {loai_goi_y} chỉ 100k nữa là combo 3 món 400k, anh lấy thêm không? 🔥"
        )
        return {
            "so_luong_hien_tai": 2,
            "gia_hien_tai": "300.000đ (Freeship)",
            "loi_khuyen_upsell": loi_khuyen,
            "combo_muc_tieu": "Combo 3 món 400.000đ (Freeship)",
            "so_tien_bu_them": "100.000đ",
            "mon_goi_y": loai_goi_y
        }
    else:
        return {
            "so_luong_hien_tai": so_luong,
            "loi_khuyen_upsell": "Đơn đã đạt combo tốt nhất, không cần upsell."
        }


async def tao_don_hang(
    danh_sach_mon: Union[List[str], str],
    so_luong: int,
    tong_tien: int,
    so_dien_thoai: str,
    dia_chi: str,
    ten_khach_hang: str = "Khách hàng",
    sender_id: str = "",
    ghi_chu: str = ""
) -> dict:
    """
    Tạo đơn hàng chính thức, lưu vào hệ thống và gửi thông báo đơn mới tới shop owner qua Telegram.
    Kiểm tra nghiêm ngặt: SĐT, Địa chỉ, Tổng tiền hợp lệ mới cho phép tạo đơn!
    """
    # 1. Kiểm tra SĐT
    digits_phone = re.sub(r'\D', '', str(so_dien_thoai or ''))
    if len(digits_phone) < 10:
        return {
            "success": False,
            "error": "Chưa có Số Điện Thoại hợp lệ (tối thiểu 10 chữ số). Tuyệt đối CẤM tạo đơn khi chưa có SĐT thật!"
        }

    # 2. Kiểm tra Địa chỉ
    clean_addr = str(dia_chi or "").strip()
    hallucinated_addrs = [
        "chưa có địa chỉ cụ thể", "chưa có địa chỉ", "123 lê lợi", "123 đường lê lợi",
        "địa chỉ bạn đã cung cấp", "địa chỉ khách cung cấp", "địa chỉ của anh", ""
    ]
    if len(clean_addr) < 6 or clean_addr.lower() in hallucinated_addrs:
        return {
            "success": False,
            "error": "Chưa có Địa Chỉ giao hàng cụ thể của khách. Hãy hỏi xin địa chỉ (số nhà, đường, phường...) trước khi tạo đơn!"
        }

    # 3. Kiểm tra Tổng tiền
    try:
        val_tien = int(tong_tien)
    except Exception:
        val_tien = 0
    if val_tien < 100000:
        return {
            "success": False,
            "error": f"Tổng tiền đơn hàng không hợp lệ ({val_tien}đ). Đơn hàng tối thiểu phải từ 150.000đ trở lên. Chưa thể tạo đơn!"
        }

    from app.services.order_service import save_order
    from app.services.telegram_service import send_new_order_notification

    if isinstance(danh_sach_mon, str):
        danh_sach_mon = [danh_sach_mon]

    order_data = {
        "ten_khach_hang": str(ten_khach_hang or "Khách hàng"),
        "danh_sach_mon": danh_sach_mon,
        "so_luong": int(so_luong),
        "tong_tien": val_tien,
        "so_dien_thoai": str(so_dien_thoai),
        "dia_chi": clean_addr,
        "sender_id": str(sender_id)
    }
    if str(ghi_chu or "").strip():
        order_data["ghi_chu"] = str(ghi_chu).strip()

    saved = save_order(order_data)
    if not saved:
        return {
            "success": False,
            "error": "Lỗi lưu đơn hàng vào hệ thống!"
        }

    telegram_ok = await send_new_order_notification(saved)

    is_up = saved.get("is_updated", False)
    if is_up:
        msg = f"Đơn hàng {saved['id']} (Đơn #{saved.get('order_number_today', 1)} hôm nay) đã được cập nhật món mới thành công!"
    else:
        msg = f"Đơn hàng {saved['id']} (Đơn #{saved.get('order_number_today', 1)} hôm nay) đã được ghi nhận và gửi thông báo thành công!"

    return {
        "success": True,
        "order_id": saved["id"],
        "order_number_today": saved.get("order_number_today", 1),
        "is_updated": is_up,
        "message": msg,
        "telegram_notified": telegram_ok
    }
