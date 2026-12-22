"""
Lên đơn Pancake POS (pos.pages.fm) từ đơn chatbot chốt (kyle 10/12: "viết cho bot tự lên đơn trên pos.pancake").

Luồng:
- Bot chốt đơn (tao_don_hang) -> Telegram báo đơn như cũ, rồi gửi thêm 1 tin "xem trước đơn Pancake":
  từng món khớp mã POS nào, địa chỉ khớp tỉnh / quận / phường nào, ship, giảm giá, tiền thu hộ.
- PANCAKE_POS_MODE=button (mặc định): có nút "📦 Lên đơn Pancake", chủ shop bấm mới tạo đơn (trạng thái Mới).
  PANCAKE_POS_MODE=auto: đơn nào khớp đủ món thì tự tạo luôn, rồi báo mã đơn POS. off: tắt hẳn.
- Thiếu PANCAKE_API_KEY hoặc PANCAKE_SHOP_ID thì không làm gì (đơn vẫn lưu và báo Telegram như trước).

Cách kyle lên đơn tay (đọc 8 đơn Facebook gần nhất trên POS, 10/12):
- Món: biến thể theo mẫu + size ("Áo Gym Oversize C.Bum" mã AG, biến thể AGL48 = size L mẫu 48).
- Giá combo bằng giảm giá tổng đơn: 1 món 150k + 30k ship, 2 món 300k, 3 món 400k freeship, từ món 4 thêm 130k.
- Cao nặng ghi ở ghi chú, kho "kho st p4".
- Địa chỉ: mã tỉnh / quận / phường kiểu cũ (POS tự đổi sang tỉnh mới sau sáp nhập 2025) hoặc mã mới 84_VN...
"""
from __future__ import annotations

import asyncio
import calendar
import html
import logging
import re
import time
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

BASE_URL = "https://pos.pages.fm/api/v1"
_transport: Optional[httpx.AsyncBaseTransport] = None  # test gắn MockTransport vào đây

# Mã bot -> mã sản phẩm trên POS (trường "Mẫu" của biến thể là số đi sau chữ)
PREFIX_TO_PRODUCT = {"": "AG", "YL": "AYL", "R": "AR", "W": "AW", "Q": "QCB"}
# Mã bot không theo quy tắc trên -> (mã sản phẩm POS, số mẫu), đúng như kyle lên đơn tay.
# Đơn kyle lên tay: #7925 (10/12) áo bóng rổ trắng B2 = Áo Gym Oversize C.Bum mẫu 49 (AGXL49);
# #7908 (06/12, bot ghi "Áo B1, B2 size L") = AGL48 + AGL49 -> áo bóng rổ đen B1 = AG mẫu 48.
DEFAULT_CODE_MAP: Dict[str, Tuple[str, int]] = {"B1": ("AG", 48), "B2": ("AG", 49)}
PRODUCT_LABEL = {"AG": "Áo Gym Oversize C.Bum", "AYL": "Áo Gym YoungLA", "AR": "Áo Oversize RAW",
                 "AW": "Áo Oversize WOLF", "QCB": "Quần CBum", "ABR": "Áo bóng rổ"}

ERROR_HINTS = {
    105: "khoá API Pancake sai hoặc đã bị đổi",
    114: "khoá API Pancake đang giới hạn IP, máy chủ bot không nằm trong danh sách IP cho phép",
    429: "gọi Pancake quá nhanh, thử lại sau 1 phút",
}


class PancakeError(Exception):
    def __init__(self, message: str, code: Optional[int] = None, unknown: bool = False):
        super().__init__(message)
        self.code = code
        self.unknown = unknown  # không biết Pancake đã nhận lệnh hay chưa (mất mạng giữa chừng)

    def vi(self) -> str:
        hint = ERROR_HINTS.get(self.code or 0)
        return f"{hint} (mã lỗi {self.code})" if hint else str(self)


# ------------------------------------------------------------------ cấu hình
def mode() -> str:
    m = str(getattr(settings, "PANCAKE_POS_MODE", "button") or "button").strip().lower()
    return m if m in ("off", "button", "auto") else "button"


def enabled() -> bool:
    return bool(getattr(settings, "PANCAKE_API_KEY", "") and getattr(settings, "PANCAKE_SHOP_ID", "")) and mode() != "off"


def _custom_code_map() -> Dict[str, Tuple[str, int]]:
    """PANCAKE_CODE_MAP="B1=ABR:1,B2=ABR:2": mã bot -> (mã sản phẩm POS, số mẫu)."""
    out: Dict[str, Tuple[str, int]] = {}
    for part in str(getattr(settings, "PANCAKE_CODE_MAP", "") or "").split(","):
        m = re.fullmatch(r"\s*([A-Za-z]{0,2}\d{1,2})\s*=\s*([A-Za-z0-9]+)\s*:\s*(\d{1,3})\s*", part)
        if m:
            out[m.group(1).upper()] = (m.group(2).upper(), int(m.group(3)))
    return out


# ------------------------------------------------------------------ gọi API
def _clean(text: str) -> str:
    key = str(getattr(settings, "PANCAKE_API_KEY", "") or "")
    t = str(text or "")
    return t.replace(key, "***") if key else t


async def _request(method: str, path: str, params: Optional[Dict[str, Any]] = None,
                   body: Optional[Dict[str, Any]] = None, timeout: float = 20.0) -> Dict[str, Any]:
    p: Dict[str, Any] = dict(params or {})
    p["api_key"] = settings.PANCAKE_API_KEY
    try:
        async with httpx.AsyncClient(timeout=timeout, transport=_transport) as c:
            r = await c.request(method, f"{BASE_URL}{path}", params=p, json=body)
    except httpx.TimeoutException:
        raise PancakeError("Pancake không trả lời kịp", unknown=method != "GET")
    except httpx.HTTPError as e:  # không ghi str(e): có thể chứa URL kèm khoá
        raise PancakeError(f"không kết nối được Pancake ({type(e).__name__})", unknown=method != "GET")
    try:
        data = r.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {"data": data}
    if r.status_code >= 400 or data.get("success") is False:
        code = data.get("error_code") or data.get("code") or r.status_code
        try:
            code = int(code)
        except Exception:
            code = r.status_code
        msg = _clean(str(data.get("message") or data.get("error") or f"HTTP {r.status_code}"))[:200]
        raise PancakeError(msg, code=code)
    return data


_cache: Dict[str, Tuple[float, Any]] = {}


async def _cached(key: str, ttl: float, loader):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = await loader()
    _cache[key] = (time.time(), val)
    return val


def clear_cache() -> None:
    _cache.clear()


async def get_variations() -> List[Dict[str, Any]]:
    async def load():
        shop = settings.PANCAKE_SHOP_ID
        out: List[Dict[str, Any]] = []
        page = 1
        while page <= 50:
            data = await _request("GET", f"/shops/{shop}/products/variations",
                                  {"page_size": 100, "page_number": page})
            rows = data.get("data") or []
            out.extend(r for r in rows if isinstance(r, dict))
            total_pages = int(data.get("total_pages") or 1)
            if page >= total_pages or not rows:
                break
            page += 1
        return out
    return await _cached("variations", 1800, load)


async def get_warehouse_id() -> str:
    wid = str(getattr(settings, "PANCAKE_WAREHOUSE_ID", "") or "").strip()
    if wid:
        return wid

    async def load():
        data = await _request("GET", f"/shops/{settings.PANCAKE_SHOP_ID}/warehouses")
        want = norm(str(getattr(settings, "PANCAKE_WAREHOUSE_NAME", "") or "kho st p4"))
        for w in data.get("data") or []:
            if norm(str(w.get("name") or "")).strip() == want.strip():
                return str(w.get("id") or "")
        return ""
    try:
        return await _cached("warehouse", 6 * 3600, load)
    except PancakeError:
        return ""


async def _geo(path: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
    key = path + "?" + "&".join(f"{k}={v}" for k, v in sorted(params.items()))

    async def load():
        data = await _request("GET", path, params)
        return [r for r in (data.get("data") or []) if isinstance(r, dict)]
    return await _cached(key, 24 * 3600, load)


# ------------------------------------------------------------------ chuẩn hoá chữ
def norm(text: str) -> str:
    """Bỏ dấu, chữ thường, ký tự lạ -> khoảng trắng. Giữ nguyên độ dài so với bản NFC để cắt lại chuỗi gốc."""
    t = unicodedata.normalize("NFC", str(text or "")).lower()
    out = []
    for ch in t:
        base = unicodedata.normalize("NFD", ch)
        base = "".join(c for c in base if unicodedata.category(c) != "Mn") or ch
        base = base.replace("đ", "d")[:1]
        out.append(base if re.match(r"[a-z0-9]", base) else " ")
    return "".join(out)


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _to_int(v: Any) -> Optional[int]:
    m = re.search(r"\d+", str(v or ""))
    return int(m.group(0)) if m else None


# ------------------------------------------------------------------ món hàng
_SIZE_RE = re.compile(r"(?:\bsize|\bsz|\bsai|\bcỡ|\bco)\s*:?\s*(2xl|xxl|xl|xs|s|m|l)\b|\((2xl|xxl|xl|xs|s|m|l)\)", re.I)
_QTY_RE = re.compile(r"^\s*(\d{1,2})\s*(?:x\s*)?(?:áo|ao|quần|quan|cái|cai|bộ|bo|món|mon)\b", re.I)
_CODE_RE = re.compile(r"(?<![A-Za-z0-9])(YL\d{1,2}|[RWBQ]\d{1,2}|\d{1,2})(?![A-Za-z0-9])", re.I)


def parse_items(danh_sach_mon: Any) -> List[Dict[str, Any]]:
    """["2 áo 46 size M", "quần Q4 size L", "áo B1 size L"] -> [{code, kind, size, qty, text, problem}]"""
    if isinstance(danh_sach_mon, str):
        danh_sach_mon = [danh_sach_mon]
    out: List[Dict[str, Any]] = []
    for raw in danh_sach_mon or []:
        s = str(raw or "").strip()
        if not s:
            continue
        sm = _SIZE_RE.search(s)
        size = (sm.group(1) or sm.group(2)).upper() if sm else None
        size = "XXL" if size == "2XL" else size
        rest = _SIZE_RE.sub(" ", s)
        qm = _QTY_RE.search(rest)
        qty = int(qm.group(1)) if qm else None
        if qm:
            rest = rest[:qm.start(1)] + " " + rest[qm.end(1):]
        kind = "quan" if re.search(r"\bqu[aầ]n\b|\bquan\b", s, re.I) else "ao"
        codes = [c.upper() for c in _CODE_RE.findall(rest)]
        if not codes:
            out.append({"code": None, "kind": kind, "size": size, "qty": qty or 1, "text": s,
                        "problem": "không rõ mã mẫu"})
            continue
        if len(codes) == 1:
            qtys = [qty or 1]
        else:
            qtys = [1] * len(codes)
        for c, q in zip(codes, qtys):
            k = "quan" if c.startswith("Q") else kind
            if k == "quan" and c.isdigit():
                c = f"Q{int(c)}"
            item = {"code": c, "kind": k, "size": size, "qty": q, "text": s, "problem": None}
            if len(codes) > 1 and qty and qty != len(codes):
                item["problem"] = f"ghi {qty} món nhưng có {len(codes)} mã"
            out.append(item)
    return out


def code_target(code: str, kind: str = "ao") -> Optional[Tuple[str, int]]:
    """'48' -> ('AG', 48), 'YL10' -> ('AYL', 10), 'Q4' -> ('QCB', 4), 'B2' -> ('AG', 49). Không biết -> None."""
    c = str(code or "").upper()
    custom = _custom_code_map().get(c) or DEFAULT_CODE_MAP.get(c)
    if custom:
        return custom
    m = re.fullmatch(r"(YL|R|W|B|Q)?(\d{1,2})", c)
    if not m:
        return None
    pre = m.group(1) or ("Q" if kind == "quan" else "")
    product = PREFIX_TO_PRODUCT.get(pre)
    return (product, int(m.group(2))) if product else None


def _fields(v: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for f in v.get("fields") or []:
        if isinstance(f, dict):
            out[_squash(norm(str(f.get("name") or "")))] = str(f.get("value") or "").strip()
    return out


def find_variation(variations: List[Dict[str, Any]], product: str, num: int, size: str) -> Optional[Dict[str, Any]]:
    product, size = product.upper(), size.upper()
    want_codes = {f"{product}{size}{num}", f"{product}{size}{num:02d}"}
    hits: List[Dict[str, Any]] = []
    for v in variations:
        pd = str((v.get("product") or {}).get("display_id") or "").upper()
        vd = str(v.get("display_id") or "").upper()
        f = _fields(v)
        mau = next((val for k, val in f.items() if k.startswith("mau")), None)
        sz = next((val for k, val in f.items() if k in ("size", "kich thuoc", "kich co", "co")), None)
        if pd == product and mau is not None and _to_int(mau) == num and sz and sz.upper() == size:
            hits.append(v)
        elif vd in want_codes:
            hits.append(v)
    if not hits:
        return None
    hits.sort(key=lambda v: (bool(v.get("is_hidden")), bool((v.get("product") or {}).get("is_hidden"))))
    return hits[0]


async def match_items(danh_sach_mon: Any) -> List[Dict[str, Any]]:
    items = parse_items(danh_sach_mon)
    if not items:
        return []
    variations = await get_variations()
    for it in items:
        if it["problem"] and not it["code"]:
            continue
        tgt = code_target(it["code"], it["kind"])
        if not tgt:
            it["problem"] = it["problem"] or (
                f"chưa biết áo bóng rổ {it['code']} anh ghi là mẫu nào trên POS" if str(it["code"]).startswith("B")
                else f"mã {it['code']} chưa biết ứng với sản phẩm nào trên POS")
            continue
        it["product_code"], it["mau"] = tgt
        if not it["size"]:
            it["problem"] = it["problem"] or "chưa có size"
            continue
        v = find_variation(variations, tgt[0], tgt[1], it["size"])
        if not v:
            if not any(str((x.get("product") or {}).get("display_id") or "").upper() == tgt[0] for x in variations):
                it["problem"] = f"POS chưa có sản phẩm {PRODUCT_LABEL.get(tgt[0], tgt[0])} (mã {tgt[0]})"
            else:
                it["problem"] = f"POS chưa có {tgt[0]} mẫu {tgt[1]} size {it['size']}"
            continue
        it["variation_id"] = v.get("id")
        it["product_id"] = v.get("product_id") or (v.get("product") or {}).get("id")
        it["variation_code"] = v.get("display_id") or ""
        it["product_name"] = (v.get("product") or {}).get("name") or PRODUCT_LABEL.get(tgt[0], tgt[0])
        try:
            it["retail_price"] = int(float(v.get("retail_price") or 0))
        except Exception:
            it["retail_price"] = 0
    return items


# ------------------------------------------------------------------ địa chỉ
_P_PREFIX = r"tinh|thanh pho|tp|t"
_D_PREFIX = r"quan|huyen|thi xa|thanh pho|tp|tx|q|h"
_C_PREFIX = r"phuong|xa|thi tran|tt|ph|p|x|f"
_STRIP = re.compile(r"^(?:tinh|thanh pho|tp|quan|huyen|thi xa|phuong|xa|thi tran)\s+")
PROVINCE_ALIASES = {
    "ho chi minh": ["hcm", "tphcm", "tp hcm", "sai gon", "saigon", "sg", "hochiminh"],
    "ha noi": ["hn", "hanoi"],
    "ba ria vung tau": ["vung tau", "brvt", "ba ria"],
    "thua thien hue": ["hue"],
    "hue": ["thua thien hue"],
    "da nang": ["danang"],
    "dak lak": ["daklak", "dac lac", "dak lac"],
    "dak nong": ["daknong"],
    "hai phong": ["haiphong"],
    "can tho": ["cantho"],
}


# Khách hay bỏ tỉnh: "180/14 Nguyễn Tri Phương p9/q5" (khách thật 10/12, kyle chọn P9 Q5 HCM).
# Quận số 1-12 hoặc tên quận chỉ HCM / Hà Nội mới có -> suy ra tỉnh, nhưng phải khớp được quận trong tỉnh đó.
_CITY_HINTS = [
    ("ho chi minh", re.compile(r"(?<![a-z0-9])(?:quan|q)\s*0*(?:1[0-2]|[1-9])(?![0-9])|(?<![a-z0-9])(?:go vap|binh thanh|"
                               r"phu nhuan|tan binh|thu duc|hoc mon|cu chi|binh chanh|nha be|can gio)(?![a-z0-9])")),
    ("ha noi", re.compile(r"(?<![a-z0-9])(?:cau giay|dong da|hai ba trung|hoan kiem|ba dinh|thanh xuan|hoang mai|"
                          r"long bien|tay ho|nam tu liem|bac tu liem|ha dong)(?![a-z0-9])")),
]


def _guess_city(t: str) -> Optional[str]:
    for core, pat in _CITY_HINTS:
        if pat.search(t):
            return core
    return None


def _core(name: str) -> str:
    return _STRIP.sub("", _squash(norm(name)))


def _occurrences(t: str, core: str, prefixes: str, taken: List[Tuple[int, int]]) -> List[Tuple[bool, int, int, int]]:
    """Các chỗ tên `core` xuất hiện trong chuỗi đã chuẩn hoá: (có chữ phường/quận..., độ dài tên, đầu, cuối)."""
    if not core:
        return []
    found = []
    if core.isdigit():
        pat = re.compile(rf"(?<![a-z0-9])(?:{prefixes})\s*0*{int(core)}(?![0-9])")
        for m in pat.finditer(t):
            found.append((True, len(core), m.start(), m.end()))
    else:
        body = r"\s+".join(re.escape(w) for w in core.split())
        pat = re.compile(rf"(?<![a-z0-9])(?:({prefixes})\s+)?{body}(?![a-z0-9])")
        for m in pat.finditer(t):
            found.append((bool(m.group(1)), len(core), m.start(), m.end()))
    return [f for f in found if not any(f[2] < b and a < f[3] for a, b in taken)]


def _best(t: str, rows: List[Dict[str, Any]], prefixes: str, taken: List[Tuple[int, int]],
          aliases: Optional[Dict[str, List[str]]] = None, before: Optional[int] = None,
          need_prefix_if_short: bool = True, rightmost: bool = False,
          prefixed_only: bool = False) -> Optional[Tuple[Dict[str, Any], int, int, bool]]:
    """Tên khớp tốt nhất. Tỉnh: lấy chỗ xuất hiện cuối chuỗi (tỉnh viết sau cùng, "TP Bắc Ninh, Bắc Ninh").
    Quận / phường: ưu tiên có chữ "quận", "phường"..., rồi tên dài hơn, rồi chỗ đứng sau."""
    best = None
    for r in rows:
        core = _core(str(r.get("name") or ""))
        names = [core] + list((aliases or {}).get(core, []))
        for nm in names:
            for pref, ln, a, b in _occurrences(t, nm, prefixes, taken):
                if before is not None and a >= before:
                    continue
                if need_prefix_if_short and not pref and len(nm) <= 3 and nm == core:
                    continue
                if prefixed_only and not pref:
                    continue
                score = (a, ln, pref) if rightmost else (pref, ln, a)
                if best is None or score > best[0]:
                    best = (score, r, a, b, pref)
    if not best:
        return None
    return best[1], best[2], best[3], best[4]


async def resolve_address(text: str) -> Dict[str, Any]:
    """Địa chỉ khách gõ -> mã tỉnh / quận / phường trên POS. Thiếu phần nào thì ghi vào 'missing'."""
    original = unicodedata.normalize("NFC", str(text or "")).strip()
    t = norm(original)
    res: Dict[str, Any] = {"input": original, "province_id": "", "district_id": "", "commune_id": "",
                           "province_name": "", "district_name": "", "commune_name": "", "format": "",
                           "missing": []}
    taken: List[Tuple[int, int]] = []
    old_provs = await _geo("/geo/provinces", {"country_code": 84})
    hit = _best(t, old_provs, _P_PREFIX, taken, PROVINCE_ALIASES, rightmost=True)
    new_prov = None
    if not hit:
        new_provs = await _geo("/geo/provinces", {"country_code": 84, "is_new": "true"})
        nh = _best(t, new_provs, _P_PREFIX, taken, PROVINCE_ALIASES, rightmost=True)
        guess = _guess_city(t) if not nh else None
        g = next((p for p in old_provs if _core(str(p.get("name") or "")) == guess), None) if guess else None
        if nh:
            new_prov, pa, pb, _ = nh
            prov = None
        elif g is not None:
            prov, pa, pb = g, len(t), len(t)
            res["guessed_province"] = True
        else:
            res["missing"] = ["tỉnh/thành", "quận/huyện", "phường/xã"]
            res["address"] = original
            res["full_address"] = original
            return res
    else:
        prov, pa, pb, _ = hit
    taken.append((pa, pb))
    spans = [pa]

    old_ok = None
    if prov is not None:
        districts = await _geo("/geo/districts", {"province_id": prov.get("id")})
        dh = _best(t, districts, _D_PREFIX, taken, before=pa)
        if dh:
            dist, da, db, _ = dh
            communes = await _geo("/geo/communes", {"province_id": prov.get("id"), "district_id": dist.get("id")})
            ch = _best(t, communes, _C_PREFIX, taken + [(da, db)], before=da)
            old_ok = (dist, da, db, ch)
    if res.get("guessed_province") and not old_ok:
        # đoán tỉnh mà không khớp quận nào trong tỉnh đó: không đoán nữa
        res.pop("guessed_province")
        res["missing"] = ["tỉnh/thành", "quận/huyện", "phường/xã"]
        res["address"] = original
        res["full_address"] = original
        return res

    if old_ok and old_ok[3]:
        dist, da, db, (comm, ca, cb, _) = old_ok
        res.update(format="old", province_id=str(prov.get("id")), district_id=str(dist.get("id")),
                   commune_id=str(comm.get("id")), province_name=prov.get("name", ""),
                   district_name=dist.get("name", ""), commune_name=comm.get("name", ""))
        spans += [da, ca]
    else:
        # Địa chỉ kiểu mới sau sáp nhập (phường/xã + tỉnh, không có quận) hoặc không khớp quận cũ
        new_id = str((new_prov or {}).get("id") or (prov or {}).get("new_id") or "")
        comm_new = None
        if new_id:
            try:
                communes_new = await _geo("/geo/communes", {"province_id": new_id, "is_new": "true"})
            except PancakeError:
                communes_new = []
            # đã khớp quận cũ mà không thấy phường cũ: chỉ nhận phường mới có chữ "phường/xã" (tránh nhầm tên đường)
            comm_new = _best(t, communes_new, _C_PREFIX, taken, before=pa, prefixed_only=bool(old_ok))
        if comm_new:
            comm, ca, cb, _ = comm_new
            pname = (new_prov or {}).get("name") or (prov or {}).get("name", "")
            res.update(format="new", province_id=new_id, commune_id=str(comm.get("id")),
                       province_name=pname, commune_name=comm.get("name", ""))
            spans.append(ca)
        elif old_ok:
            dist, da, db, _ = old_ok
            res.update(format="old", province_id=str(prov.get("id")), district_id=str(dist.get("id")),
                       province_name=prov.get("name", ""), district_name=dist.get("name", ""))
            res["missing"] = ["phường/xã"]
            spans.append(da)
        else:
            if prov is not None:
                res.update(format="old", province_id=str(prov.get("id")), province_name=prov.get("name", ""))
            else:
                res.update(format="new", province_id=new_id, province_name=(new_prov or {}).get("name", ""))
            res["missing"] = ["quận/huyện", "phường/xã"] if prov is not None else ["phường/xã"]

    street = original[:min(spans)].strip(" ,.-;/") if spans else ""
    # "xã Đại Tâm, Mỹ Xuyên, Sóc Trăng": không có số nhà / thôn ấp thì để trống, POS ghép từ mã phường/quận/tỉnh
    res["address"] = street if (street or res["commune_id"] or res["district_id"]) else original
    parts = [street] if street else []
    parts += [x for x in (res["commune_name"], res["district_name"], res["province_name"]) if x]
    res["full_address"] = ", ".join(parts) or original
    return res


# ------------------------------------------------------------------ dựng đơn
def combo_goods_price(n: int) -> int:
    """Tiền hàng theo combo (chưa ship): 1 món 150k, 2 món 300k, 3 món 400k, từ món 4 thêm 130k."""
    if n <= 0:
        return 0
    if n == 1:
        return 150000
    if n == 2:
        return 300000
    return 400000 + (n - 3) * 130000


def _note(order: Dict[str, Any]) -> str:
    bits = []
    sid = str(order.get("sender_id") or "").strip()
    if sid:
        try:
            from app.services.customer_service import get_customer_profile
            prof = get_customer_profile(sid) or {}
        except Exception:
            prof = {}
        h, w = prof.get("chieu_cao"), prof.get("can_nang")
        try:
            hf = float(h) if h not in (None, "") else None
            if hf:
                bits.append(f"cao 1m{int(round((hf - 1) * 100)):02d}" if hf < 3 else f"cao {int(hf)}cm")
        except Exception:
            pass
        try:
            if w not in (None, ""):
                bits.append(f"nặng {int(float(w))}kg")
        except Exception:
            pass
    ghi_chu = str(order.get("ghi_chu") or "").strip()
    if ghi_chu and not ghi_chu.startswith("[Chủ shop"):
        bits.append(ghi_chu)
    bits.append(f"Chatbot {order.get('id', '')}")
    return ". ".join(b for b in bits if b)


async def build_preview(order: Dict[str, Any]) -> Dict[str, Any]:
    """Dựng đơn POS từ đơn bot, KHÔNG gửi gì lên Pancake. ok=True khi mọi món đã khớp mã POS."""
    items = await match_items(order.get("danh_sach_mon") or [])
    addr_text = str(order.get("dia_chi") or "")
    try:
        addr = await resolve_address(addr_text)
    except PancakeError as e:
        addr = {"input": addr_text, "address": addr_text, "full_address": addr_text, "province_id": "",
                "district_id": "", "commune_id": "", "province_name": "", "district_name": "",
                "commune_name": "", "missing": ["tỉnh/thành", "quận/huyện", "phường/xã"], "error": e.vi()}
    problems = [f"{it['text']}: {it['problem']}" for it in items if it.get("problem")]
    if not items:
        problems.append("đơn chưa có món")
    good = [it for it in items if not it.get("problem")]
    n = sum(it["qty"] for it in good)
    goods = combo_goods_price(n)
    list_total = sum(it.get("retail_price", 0) * it["qty"] for it in good)
    discount = max(0, list_total - goods) if list_total else 0
    ship = 30000 if n == 1 else 0
    name = str(order.get("ten_khach_hang") or "").strip()
    if not name or name == "Khách hàng":
        name = str(order.get("so_dien_thoai") or "Khách chatbot")
    phone = re.sub(r"\D", "", str(order.get("so_dien_thoai") or ""))
    payload: Dict[str, Any] = {
        "bill_full_name": name,
        "bill_phone_number": phone,
        "items": [{"variation_id": it["variation_id"], "product_id": it["product_id"], "quantity": it["qty"],
                   "discount_each_product": 0} for it in good],
        "shipping_address": {k: v for k, v in {
            "full_name": name, "phone_number": phone,
            "address": addr.get("address") if "address" in addr else addr_text,
            "full_address": addr.get("full_address") or addr_text,
            "province_id": addr.get("province_id"),
            "district_id": addr.get("district_id"),
            "commune_id": addr.get("commune_id"),
            "country_code": "84",
        }.items() if v},
        "shipping_fee": ship,
        "is_free_shipping": n >= 2,
        "total_discount": discount,
        "note": _note(order),
        "status": 0,
    }
    wh = await get_warehouse_id()
    if wh:
        payload["warehouse_id"] = wh
    page_id = str(getattr(settings, "PANCAKE_PAGE_ID", "") or "").strip()
    sid = str(order.get("sender_id") or "").strip()
    if page_id and sid and sid.isdigit():
        payload["page_id"] = page_id
        payload["conversation_id"] = f"{page_id}_{sid}"
    return {"ok": not problems and n > 0, "items": items, "address": addr, "problems": problems,
            "qty": n, "goods": goods, "ship": ship, "discount": discount, "list_total": list_total,
            "cod": goods + ship, "payload": payload}


def _k(n: int) -> str:
    return f"{int(n) // 1000}k" if n % 1000 == 0 else f"{n:,}đ".replace(",", ".")


def format_preview(order: Dict[str, Any], pv: Dict[str, Any], header: Optional[str] = None) -> str:
    oid = html.escape(str(order.get("id", "")))
    lines = [header or f"📦 <b>XEM TRƯỚC ĐƠN PANCAKE</b> (đơn bot <code>{oid}</code>)"]
    for it in pv["items"]:
        q = f"{it['qty']} × " if it["qty"] > 1 else ""
        if it.get("problem"):
            lines.append(f"⚠️ {q}{html.escape(it['text'])}: {html.escape(it['problem'])}")
        else:
            lines.append(f"✅ {q}{html.escape(it['product_name'])} mẫu {it['mau']} size {it['size']}"
                         f" (<code>{html.escape(str(it.get('variation_code') or ''))}</code>)")
    a = pv["address"]
    where = ", ".join(x for x in (a.get("commune_name"), a.get("district_name"), a.get("province_name")) if x)
    if a.get("error"):
        lines.append(f"📍 Chưa dò được địa chỉ: {html.escape(a['error'])}")
    elif where and not a.get("missing"):
        guessed = " (khách không ghi tỉnh, em suy ra từ quận)" if a.get("guessed_province") else ""
        lines.append(f"📍 {html.escape(where)} ✅{guessed}")
    else:
        miss = ", ".join(a.get("missing") or [])
        lines.append(f"📍 {html.escape(where or a.get('input', ''))} ⚠️ chưa khớp {html.escape(miss)}, anh sửa trên POS giúp em")
    if pv["qty"]:
        ship = "freeship" if not pv["ship"] else f"ship {_k(pv['ship'])}"
        disc = f", giảm {_k(pv['discount'])}" if pv["discount"] else ""
        lines.append(f"💰 {pv['qty']} món {_k(pv['goods'])}, {ship}{disc} → thu hộ <b>{_k(pv['cod'])}</b>")
    if not pv["ok"]:
        lines.append("<i>Đơn chưa lên được Pancake vì còn món chưa khớp. Anh sửa trên POS hoặc tạo tay giúp em.</i>")
    return "\n".join(lines)


# ------------------------------------------------------------------ tạo đơn
_locks: Dict[str, asyncio.Lock] = {}
DUPLICATE_DAYS = 2


async def recent_pos_orders_by_phone(phone: str, days: int = DUPLICATE_DAYS) -> List[Dict[str, Any]]:
    """Đơn trên POS cùng SĐT tạo trong `days` ngày gần đây, chưa hủy / xoá (kyle hay lên tay trước, hoặc đơn đã
    tạo từ máy khác): bấm nút lên đơn lần nữa sẽ trùng."""
    want = re.sub(r"\D", "", str(phone or ""))[-9:]
    if len(want) < 9:
        return []
    data = await _request("GET", f"/shops/{settings.PANCAKE_SHOP_ID}/orders",
                          params={"search": want, "page_size": 30, "page_number": 1})
    rows = data.get("data") if isinstance(data.get("data"), list) else []
    since = time.time() - days * 86400
    out = []
    for o in rows:
        if not isinstance(o, dict) or _to_int(o.get("status")) in (6, 7):
            continue
        sa = o.get("shipping_address") or {}
        phones = re.sub(r"\D", "", str(o.get("bill_phone_number") or "")) + " " + re.sub(r"\D", "", str(sa.get("phone_number") or ""))
        if want not in phones:
            continue
        ins = str(o.get("inserted_at") or "")
        try:
            ts = calendar.timegm(time.strptime(ins[:19], "%Y-%m-%dT%H:%M:%S"))  # POS ghi giờ UTC
        except Exception:
            ts = time.time()
        if ts >= since:
            out.append(o)
    return out


async def old_phone_for_customer(name: str, psid: str) -> Dict[str, Any]:
    """SĐT ở đơn cũ trên POS của đúng khách Messenger này (kyle 22/12: "lấy sdt khách từ đơn cũ trên pos").
    Tìm theo tên Facebook, chỉ nhận đơn có conversation_id / customer.fb_id = "<page_id>_<PSID>" (đơn lên từ hộp thư
    Pancake), không đoán theo tên trùng. {} = không có."""
    name, psid = str(name or "").strip(), re.sub(r"\D", "", str(psid or ""))
    if not name or len(psid) < 6:
        return {}
    data = await _request("GET", f"/shops/{settings.PANCAKE_SHOP_ID}/orders",
                          params={"search": name, "page_size": 30, "page_number": 1})
    rows = data.get("data") if isinstance(data.get("data"), list) else []
    best: Dict[str, Any] = {}
    for o in rows:
        if not isinstance(o, dict) or _to_int(o.get("status")) in (6, 7):
            continue
        ids = [str(o.get("conversation_id") or ""), str((o.get("customer") or {}).get("fb_id") or "")]
        if not any(i == psid or i.endswith("_" + psid) for i in ids):
            continue
        sa = o.get("shipping_address") or {}
        phone = re.sub(r"\D", "", str(o.get("bill_phone_number") or sa.get("phone_number") or ""))
        if len(phone) < 9:
            continue
        ins = str(o.get("inserted_at") or "")
        if not best or ins > best["inserted_at"]:
            best = {"phone": phone, "order_id": o.get("id"), "inserted_at": ins,
                    "date": f"{ins[8:10]}/{ins[5:7]}/{ins[2:4]}" if len(ins) >= 10 else ""}
    return best


def _order_patch(order_id: str, **fields) -> None:
    """Ghi mã đơn POS vào orders.json để không tạo trùng."""
    import json
    from app.services.order_service import ORDERS_FILE
    try:
        with open(ORDERS_FILE, "r", encoding="utf-8") as f:
            orders = json.load(f)
        for o in orders:
            if str(o.get("id")) == str(order_id):
                o.update(fields)
        with open(ORDERS_FILE, "w", encoding="utf-8") as f:
            json.dump(orders, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"[Pancake] Không ghi được mã đơn POS vào orders.json: {e}")


async def create_order(order_id: str) -> Dict[str, Any]:
    """Tạo đơn trên POS cho đơn bot `order_id` (1 lần duy nhất). Trả {ok, pancake_id, text}."""
    from app.services.order_service import get_order_by_id
    lock = _locks.setdefault(str(order_id), asyncio.Lock())
    async with lock:
        order = get_order_by_id(order_id)
        if not order:
            return {"ok": False, "text": f"Không tìm thấy đơn bot {order_id} (máy chủ vừa khởi động lại thì đơn cũ bị xoá)."}
        if order.get("pancake_order_id"):
            return {"ok": True, "already": True, "pancake_id": order["pancake_order_id"],
                    "text": f"Đơn này đã lên Pancake rồi: mã POS #{order['pancake_order_id']}."}
        if order.get("pancake_pending"):
            return {"ok": False, "text": "Lần trước gửi đơn này lên Pancake bị mất kết nối giữa chừng. "
                                         "Anh xem trên POS đã có đơn chưa rồi tạo tay giúp em, em không gửi lại để tránh trùng."}
        try:
            pv = await build_preview(order)
        except PancakeError as e:
            return {"ok": False, "text": f"Chưa đọc được Pancake: {e.vi()}."}
        if not pv["ok"]:
            return {"ok": False, "preview": pv, "text": "Còn món chưa khớp POS: " + "; ".join(pv["problems"])}
        try:
            dups = await recent_pos_orders_by_phone(order.get("so_dien_thoai"))
        except PancakeError as e:
            dups = []
            logger.warning(f"[Pancake] Không kiểm được đơn trùng SĐT: {e.vi()}")
        if dups:
            d0 = dups[0]
            return {"ok": False, "duplicate": True, "preview": pv,
                    "text": f"Trên POS đã có đơn #{html.escape(str(d0.get('id') or ''))} cùng SĐT "
                            f"(tạo {html.escape(str(d0.get('inserted_at') or '')[:16].replace('T', ' '))} giờ UTC). "
                            "Em không tạo thêm để tránh trùng, anh kiểm tra trên POS giúp em."}
        try:
            data = await _request("POST", f"/shops/{settings.PANCAKE_SHOP_ID}/orders", body=pv["payload"], timeout=30.0)
        except PancakeError as e:
            if e.unknown:
                _order_patch(order_id, pancake_pending=True)
            return {"ok": False, "preview": pv, "text": f"Pancake chưa nhận đơn: {e.vi()}."}
        made = data.get("data") if isinstance(data.get("data"), dict) else data
        pid = str(made.get("id") or made.get("system_id") or "")
        after = made.get("total_price_after_sub_discount")
        cod = made.get("cod")
        _order_patch(order_id, pancake_order_id=pid, pancake_created_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        warn = ""
        try:
            # POS thật (đơn test #7926 10/12): total_price_after_sub_discount = tiền hàng sau giảm + ship = thu hộ.
            if after is not None and int(after) != pv["cod"]:
                warn += f"\n⚠️ POS tính tổng {_k(int(after))}, bot tính {_k(pv['cod'])} (hàng {_k(pv['goods'])} + ship {_k(pv['ship'])}): anh kiểm tra lại giúp em."
            if cod is not None and int(cod) != pv["cod"]:
                warn += f"\n⚠️ POS ghi thu hộ {_k(int(cod))}, bot tính {_k(pv['cod'])}."
        except Exception:
            pass
        logger.info(f"[Pancake] Đã tạo đơn POS #{pid} cho đơn bot {order_id}")
        return {"ok": True, "pancake_id": pid, "preview": pv,
                "text": f"✅ Đã lên đơn Pancake mã <b>#{html.escape(pid)}</b> (trạng thái Mới), thu hộ {_k(pv['cod'])}.{warn}"}


def preview_keyboard(order_id: str, ok: bool) -> Dict[str, Any]:
    row = [{"text": "📦 Lên đơn Pancake", "callback_data": f"pos_ok_{order_id}"}] if ok else \
          [{"text": "🔄 Xem lại", "callback_data": f"pos_re_{order_id}"}]
    return {"inline_keyboard": [row]}


async def on_new_order(order: Dict[str, Any]) -> None:
    """Gọi sau khi báo đơn mới / đơn cập nhật lên Telegram."""
    if not enabled() or not order or not order.get("id"):
        return
    from app.services.telegram_service import send_telegram_message
    oid = str(order["id"])
    try:
        if order.get("pancake_order_id"):
            await send_telegram_message(
                f"ℹ️ Đơn <code>{html.escape(oid)}</code> đã lên Pancake (#{html.escape(str(order['pancake_order_id']))}) "
                f"trước khi khách đổi. Anh sửa đơn trên POS giúp em nha.")
            return
        pv = await build_preview(order)
        if mode() == "auto" and pv["ok"]:
            res = await create_order(oid)
            head = f"📦 <b>ĐƠN PANCAKE</b> (đơn bot <code>{html.escape(oid)}</code>)"
            await send_telegram_message(format_preview(order, res.get("preview") or pv, header=head) + "\n\n" + res["text"],
                                        reply_markup=None if res["ok"] else preview_keyboard(oid, pv["ok"]))
            return
        await send_telegram_message(format_preview(order, pv), reply_markup=preview_keyboard(oid, pv["ok"]))
    except PancakeError as e:
        await send_telegram_message(f"⚠️ Chưa xem trước được đơn Pancake cho <code>{html.escape(oid)}</code>: {html.escape(e.vi())}")
    except Exception as e:
        logger.error(f"[Pancake] Lỗi xem trước đơn {oid}: {type(e).__name__}")


def schedule_new_order(order: Dict[str, Any]) -> None:
    """Chạy nền để không làm chậm câu trả lời cho khách."""
    if not enabled() or not order:
        return
    try:
        asyncio.get_running_loop().create_task(on_new_order(dict(order)))
    except RuntimeError:
        pass
