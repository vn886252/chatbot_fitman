"""Ghi hành trình khách trên web (static/js/journey.js gửi về) + xuất cho máy chủ shop + trang báo cáo.

- POST /api/track: nhận 1 lô sự kiện, kiểm từng trường (chỉ nhận tên sự kiện / khoá đã biết, cắt chuỗi),
  không ghi IP, tên, SĐT hay địa chỉ. Ghi nối dòng vào DATA_DIR/web_events.jsonl.
- Đơn web: server tự ghi sự kiện purchase lúc tạo đơn (record_purchase), không tin trình duyệt.
- GET /api/track/export?since=<st>: cho bot trên máy kyle kéo về (cần X-Admin-Password).
- GET /api/admin/journey/summary?days=7: phễu cho trang /admin/journey.
Render xoá file mỗi lần deploy: bot trên máy kéo 15 phút/lần nên mất tối đa 15 phút cuối.
"""
from __future__ import annotations

import hmac
import json
import logging
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import Response

from app import journey_report
from app.config import settings
from app.storage import data_file

logger = logging.getLogger(__name__)
router = APIRouter(tags=["journey"])

EVENTS_FILE = "web_events.jsonl"
OLD_FILE = "web_events.old.jsonl"
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_BODY = 32 * 1024
MAX_EVENTS_PER_BATCH = 40
RATE_WINDOW_S = 600
RATE_MAX_EVENTS = 600

CLIENT_EVENTS = {"page_view", "section_view", "scroll", "product_view", "add_to_cart", "cart_open",
                 "begin_checkout", "messenger_click", "call_click", "add_click", "tab_click", "search",
                 "size_finder", "leave"}
SRC_KEYS = ("utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
            "campaign_id", "adset_id", "ad_id", "fbclid")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")
PID_RE = re.compile(r"^[A-Za-z0-9_-]{1,40}$")
SEC_RE = re.compile(r"^[a-z0-9-]{1,30}$")
FBC_RE = re.compile(r"^fb\.\d\.\d{10,16}\.[A-Za-z0-9_-]{8,500}$")
FBP_RE = re.compile(r"^fb\.\d\.\d{10,16}\.\d{5,25}$")
BOT_UA = re.compile(r"bot|crawl|spider|slurp|headless|lighthouse|facebookexternalhit|pagespeed|pingdom|uptime|"
                    r"curl|wget|python-|httpx|go-http|java/|axios|node-fetch|monitor", re.I)

_lock = threading.Lock()
_last_st = 0
_seen: "OrderedDict[str, None]" = OrderedDict()
_rate: Dict[str, deque] = {}


def _s(v: Any, n: int) -> str:
    if v is None:
        return ""
    return str(v).replace("\n", " ").replace("\r", " ").strip()[:n]


def _int(v: Any, lo: int, hi: int) -> Optional[int]:
    try:
        x = int(float(v))
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, x))


def _app_of(ua: str) -> str:
    """Trình duyệt trong app (Facebook/Instagram không gửi referrer nên đây là dấu hiệu khách từ FB)."""
    if "FBAN" in ua or "FBAV" in ua or "FB_IAB" in ua:
        return "fb"
    if "Instagram" in ua:
        return "ig"
    if "Zalo" in ua:
        return "zalo"
    if "TikTok" in ua or "musical_ly" in ua or "BytedanceWebview" in ua:
        return "tt"
    return ""


def _next_st() -> int:
    """Thời điểm server, tăng dần, không trùng: bot kéo về theo since=st không sót không lặp."""
    global _last_st
    now = int(time.time() * 1000)
    _last_st = max(now, _last_st + 1)
    return _last_st


def _rate_ok(ip: str, n: int) -> bool:
    now = time.time()
    q = _rate.setdefault(ip, deque())
    while q and q[0] < now - RATE_WINDOW_S:
        q.popleft()
    if len(q) + n > RATE_MAX_EVENTS:
        return False
    q.extend([now] * n)
    if len(_rate) > 5000:  # dọn IP cũ
        for k in [k for k, v in _rate.items() if not v or v[-1] < now - RATE_WINDOW_S][:2000]:
            _rate.pop(k, None)
    return True


def _remember(eid: str) -> bool:
    """False nếu id đã thấy (trình duyệt gửi lại)."""
    if eid in _seen:
        return False
    _seen[eid] = None
    if len(_seen) > 50000:
        for _ in range(10000):
            _seen.popitem(last=False)
    return True


def _clean_src(src: Any) -> Dict[str, str]:
    if not isinstance(src, dict):
        return {}
    out = {}
    for k in SRC_KEYS:
        v = _s(src.get(k), 150)
        if v:
            out[k] = v
    return out


def clean_batch(body: Any, ua: str = "") -> List[Dict[str, Any]]:
    """Kiểm lô sự kiện từ trình duyệt, trả các dòng sẽ ghi (chưa có st)."""
    if not isinstance(body, dict):
        return []
    vid, sid = _s(body.get("vid"), 64), _s(body.get("sid"), 64)
    if not ID_RE.match(vid) or not ID_RE.match(sid):
        return []
    fbc, fbp = _s(body.get("fbc"), 600), _s(body.get("fbp"), 60)
    base = {
        "vid": vid, "sid": sid,
        "landing": _s(body.get("landing"), 150),
        "ref": _s(body.get("ref"), 100).lower(),
        "dev": _s(body.get("dev"), 1) if _s(body.get("dev"), 1) in ("m", "d", "t") else "",
        "app": _app_of(ua),
        "src": _clean_src(body.get("src")),
        "fbc": fbc if FBC_RE.match(fbc) else "",
        "fbp": fbp if FBP_RE.match(fbp) else "",
    }
    events = body.get("events")
    if not isinstance(events, list):
        return []
    out = []
    for e in events[:MAX_EVENTS_PER_BATCH]:
        if not isinstance(e, dict):
            continue
        ev, eid = _s(e.get("ev"), 30), _s(e.get("id"), 64)
        if ev not in CLIENT_EVENTS or not ID_RE.match(eid):
            continue
        row: Dict[str, Any] = {"id": eid, "ev": ev, "ts": _int(e.get("ts"), 0, 10 ** 13) or 0,
                               "path": _s(e.get("path"), 150), **base}
        pid = _s(e.get("pid"), 40)
        if pid and PID_RE.match(pid):
            row["pid"] = pid
        if isinstance(e.get("pids"), list):
            pids = [_s(p, 40) for p in e["pids"][:20]]
            row["pids"] = [p for p in pids if PID_RE.match(p)]
        for k, lo, hi in (("val", 0, 100_000_000), ("n", 0, 1000), ("pct", 0, 100), ("dur", 0, 86400)):
            if e.get(k) is not None:
                x = _int(e.get(k), lo, hi)
                if x is not None:
                    row[k] = x
        sec = _s(e.get("sec"), 30)
        if sec and SEC_RE.match(sec):
            row["sec"] = sec
        for k, n in (("q", 40), ("where", 60), ("title", 80)):
            v = _s(e.get(k), n)
            if v:
                row[k] = v
        out.append(row)
    return out


def _append(rows: List[Dict[str, Any]]) -> int:
    if not rows:
        return 0
    path = data_file(EVENTS_FILE)
    written = 0
    with _lock:
        try:
            if path.exists() and path.stat().st_size > MAX_FILE_BYTES:
                path.replace(data_file(OLD_FILE))
        except OSError:
            pass
        lines = []
        for r in rows:
            if not _remember(r["id"]):
                continue
            r["st"] = _next_st()
            lines.append(json.dumps(r, ensure_ascii=False, separators=(",", ":")))
        if lines:
            with open(path, "a", encoding="utf-8") as f:
                f.write("\n".join(lines) + "\n")
            written = len(lines)
    return written


def read_events(since: int = 0) -> List[Dict[str, Any]]:
    out = []
    for name in (OLD_FILE, EVENTS_FILE):
        p = data_file(name)
        if not p.exists():
            continue
        with open(p, "r", encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if (e.get("st") or 0) > since:
                    out.append(e)
    out.sort(key=lambda e: e.get("st") or 0)
    return out


def record_purchase(journey: Optional[Dict[str, Any]], order: Dict[str, Any],
                    ad_source: Optional[Dict[str, Any]] = None, ua: str = "") -> None:
    """Đơn web vừa tạo -> sự kiện purchase (giá, số món do server tính), nối vào phiên của khách."""
    try:
        oid = _s(order.get("id"), 60)
        if not oid:
            return
        j = journey if isinstance(journey, dict) else {}
        vid, sid = _s(j.get("vid"), 64), _s(j.get("sid"), 64)
        fbc, fbp = _s(j.get("fbc"), 600), _s(j.get("fbp"), 60)
        pids = [str(i.get("id")) for i in (order.get("items_detail") or []) if i.get("id")]
        row = {
            "id": "p-" + re.sub(r"[^A-Za-z0-9_-]", "", oid)[:60], "ev": "purchase",
            "ts": int(time.time() * 1000), "path": "/api/quick-order",
            "vid": vid if ID_RE.match(vid) else "", "sid": sid if ID_RE.match(sid) else "",
            "landing": "", "ref": "", "dev": "", "app": _app_of(ua),
            "src": _clean_src(ad_source), "fbc": fbc if FBC_RE.match(fbc) else "",
            "fbp": fbp if FBP_RE.match(fbp) else "",
            "order_id": oid, "val": int(order.get("tong_tien") or 0),
            "n": int(order.get("so_luong") or len(pids)), "pids": pids[:20],
        }
        _append([row])
    except Exception:
        logger.warning("Không ghi được sự kiện purchase", exc_info=True)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "?"


@router.post("/api/track")
async def track(request: Request):
    ua = request.headers.get("user-agent", "")
    if not ua or BOT_UA.search(ua):
        return Response(status_code=204)
    raw = await request.body()
    if len(raw) > MAX_BODY:
        raise HTTPException(status_code=413, detail="too large")
    try:
        body = json.loads(raw.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="bad json")
    rows = clean_batch(body, ua)
    if rows and not _rate_ok(_client_ip(request), len(rows)):
        raise HTTPException(status_code=429, detail="slow down")
    _append(rows)
    return Response(status_code=204)


def _require_admin(password: Optional[str]) -> None:
    expected = settings.ADMIN_PASSWORD or ""
    if not expected:
        raise HTTPException(status_code=403, detail="Chưa đặt ADMIN_PASSWORD trên Render nên trang này đang khoá.")
    if not password or not hmac.compare_digest(password, expected):
        raise HTTPException(status_code=401, detail="Sai mật khẩu.")


@router.get("/api/track/export")
async def export(since: int = 0, limit: int = 5000, x_admin_password: Optional[str] = Header(None)):
    _require_admin(x_admin_password)
    limit = max(1, min(int(limit), 20000))
    evs = read_events(since)
    page = evs[:limit]
    return {"events": page, "next": page[-1]["st"] if page else since, "more": len(evs) > limit,
            "server_ms": int(time.time() * 1000)}


@router.get("/api/admin/journey/summary")
async def summary(days: float = 7, x_admin_password: Optional[str] = Header(None)):
    _require_admin(x_admin_password)
    days = max(0.04, min(float(days), 90))
    evs = read_events()
    s = journey_report.summary(evs, days=days)
    s["first_event_ms"] = evs[0].get("st") if evs else None  # Render xoá file khi deploy: số liệu tính từ lúc này
    s["drops"] = journey_report.drop_offs(s["total"])
    s["text"] = journey_report.text_report(s)
    return s
