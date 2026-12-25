"""Tóm tắt hành trình khách trên web (phễu theo nguồn / quảng cáo).

Chỉ dùng thư viện chuẩn để bot marketing trên máy kyle nạp thẳng file này (marketing/web_journey.py)
mà không cần cài thêm gì. Đầu vào: danh sách sự kiện như dòng trong web_events.jsonl.
"""
from __future__ import annotations

import time
from collections import Counter, defaultdict
from typing import Any, Dict, Iterable, List

# Thứ tự các bước của phễu: vào web -> xem mẫu -> thêm giỏ -> bắt đầu đặt -> đặt xong
STEPS = ["visit", "product_view", "add_to_cart", "begin_checkout", "purchase"]
STEP_VI = {"visit": "Vào web", "product_view": "Xem mẫu", "add_to_cart": "Thêm giỏ",
           "begin_checkout": "Bắt đầu đặt", "purchase": "Đặt xong", "messenger_click": "Bấm Messenger"}
SECTION_VI = {"catalog": "Danh sách mẫu", "pricing-calc": "Bảng giá combo", "size-finder": "Tư vấn size",
              "fabric-specs": "Chất liệu", "feedbacks": "Feedback khách", "faq": "Hỏi đáp"}
PASSIVE = {"page_view", "leave", "scroll"}
SOCIAL = ("facebook.", "fb.", "instagram.", "messenger.", "m.me", "l.facebook", "lm.facebook")


def source_of(e: Dict[str, Any]) -> Dict[str, str]:
    """Nguồn của 1 lượt vào: quảng cáo (có utm/id quảng cáo), Facebook không rõ QC, tự nhiên, Google..."""
    src = e.get("src") or {}
    ref = (e.get("ref") or "").lower()
    if src.get("ad_id") or src.get("campaign_id") or src.get("utm_campaign"):
        camp = src.get("utm_campaign") or src.get("campaign_id") or "?"
        ad = src.get("utm_content") or src.get("ad_id") or "?"
        return {"kind": "ads", "label": f"QC {camp} / {ad}", "campaign": camp, "ad": ad,
                "ad_id": src.get("ad_id", ""), "adset_id": src.get("adset_id", ""),
                "campaign_id": src.get("campaign_id", "")}
    if src.get("fbclid"):
        return {"kind": "fb", "label": "Facebook (link có fbclid, không gắn QC)"}
    if any(s in ref for s in SOCIAL):
        return {"kind": "social", "label": "Facebook / Instagram (không phải QC)"}
    if "google." in ref or "bing." in ref or "coccoc." in ref:
        return {"kind": "search", "label": "Google / tìm kiếm"}
    if ref:
        return {"kind": "ref", "label": f"Trang khác: {ref}"}
    return {"kind": "direct", "label": "Gõ thẳng / không rõ"}


def _sessions(events: Iterable[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for e in sorted(events, key=lambda x: (x.get("st") or x.get("ts") or 0)):
        sid = e.get("sid") or ""
        if not sid:
            continue
        s = out.get(sid)
        if s is None:
            s = out[sid] = {"sid": sid, "vid": e.get("vid", ""), "start": e.get("st") or e.get("ts") or 0,
                            "src": source_of(e), "dev": e.get("dev", ""), "landing": e.get("landing") or e.get("path", ""),
                            "steps": set(), "views": [], "adds": [], "buys": [], "revenue": 0, "dur": 0,
                            "sections": set(), "scroll": 0, "messenger": False, "n_events": 0, "acts": 0}
        elif s["src"]["kind"] in ("direct", "ref") and source_of(e)["kind"] in ("ads", "fb", "social"):
            s["src"] = source_of(e)  # sự kiện sau mới đọc được nguồn (vd app.js lưu nguồn QC muộn hơn)
        s["n_events"] += 1
        ev = e.get("ev")
        if ev not in PASSIVE:
            s["acts"] += 1
        if ev == "page_view":
            s["steps"].add("visit")
        elif ev == "product_view":
            s["steps"].update(("visit", "product_view"))
            if e.get("pid"):
                s["views"].append(e["pid"])
        elif ev == "add_to_cart":
            s["steps"].update(("visit", "add_to_cart"))
            if e.get("pid"):
                s["adds"].append(e["pid"])
        elif ev == "begin_checkout":
            s["steps"].update(("visit", "begin_checkout"))
        elif ev == "purchase":
            s["steps"].update(("visit", "purchase"))
            s["revenue"] += int(e.get("val") or 0)
            s["buys"].extend(e.get("pids") or ([e["pid"]] if e.get("pid") else []))
        elif ev == "messenger_click":
            s["messenger"] = True
        elif ev == "section_view" and e.get("sec"):
            s["sections"].add(e["sec"])
        elif ev == "scroll":
            s["scroll"] = max(s["scroll"], int(e.get("pct") or 0))
        elif ev == "leave":
            s["dur"] += min(int(e.get("dur") or 0), 3600)
    return out


def _pct(a: int, b: int) -> float:
    return round(100.0 * a / b, 1) if b else 0.0


def _funnel(sessions: List[Dict[str, Any]]) -> Dict[str, Any]:
    n = len(sessions)
    row: Dict[str, Any] = {"sessions": n, "visitors": len({s["vid"] for s in sessions})}
    for i, st in enumerate(STEPS[1:], start=1):
        # Phễu tính "đi tới ít nhất bước này": khách bấm thêm giỏ thẳng ở lưới mẫu cũng tính là đã xem mẫu
        later = set(STEPS[i:])
        row[st] = sum(1 for s in sessions if s["steps"] & later)
    row["messenger_click"] = sum(1 for s in sessions if s["messenger"])
    row["revenue"] = sum(s["revenue"] for s in sessions)
    row["avg_dur"] = round(sum(s["dur"] for s in sessions) / n) if n else 0
    # Thoát ngay: không làm gì (không xem mẫu, không bấm, không kéo tới nửa trang) và ở lại dưới 15 giây
    row["bounce"] = sum(1 for s in sessions if not s["acts"] and s["scroll"] < 50 and s["dur"] < 15)
    row["bounce_pct"] = _pct(row["bounce"], n)
    row["conv_pct"] = _pct(row["purchase"], n)
    return row


def summary(events: Iterable[Dict[str, Any]], days: float = 7, now_ms: int | None = None) -> Dict[str, Any]:
    """Phễu tổng + theo nguồn + theo quảng cáo (ad_id để ghép với chi phí Meta), mẫu được xem/thêm/mua."""
    now_ms = now_ms or int(time.time() * 1000)
    since = now_ms - int(days * 86400000)
    seen, evs = set(), []
    for e in events:  # trình duyệt có thể gửi lại cùng sự kiện (id trùng): chỉ tính 1 lần
        if (e.get("st") or e.get("ts") or 0) < since or (e.get("id") and e["id"] in seen):
            continue
        seen.add(e.get("id"))
        evs.append(e)
    sess = list(_sessions(evs).values())
    by_src: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    by_ad: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for s in sess:
        by_src[s["src"]["label"]].append(s)
        if s["src"]["kind"] == "ads":
            by_ad[s["src"].get("ad_id") or s["src"]["ad"]].append(s)
    views, adds, buys = Counter(), Counter(), Counter()
    for s in sess:
        views.update(set(s["views"]))
        adds.update(set(s["adds"]))
        buys.update(s["buys"])
    products = [{"pid": p, "sessions_viewed": views[p], "sessions_added": adds[p], "bought": buys[p]}
                for p in sorted(set(views) | set(adds) | set(buys), key=lambda p: (-views[p], -adds[p], p))]
    sections = {sec: _pct(sum(1 for s in sess if sec in s["sections"]), len(sess)) for sec in SECTION_VI}
    ads = []
    for ad_key, ss in by_ad.items():
        first = ss[0]["src"]
        ads.append({"ad_id": first.get("ad_id", ""), "ad": first.get("ad", ad_key), "adset_id": first.get("adset_id", ""),
                    "campaign": first.get("campaign", ""), "campaign_id": first.get("campaign_id", ""), **_funnel(ss)})
    ads.sort(key=lambda r: (-r["sessions"], r["ad"]))
    sources = [{"source": k, **_funnel(v)} for k, v in by_src.items()]
    sources.sort(key=lambda r: (-r["sessions"], r["source"]))
    scroll = Counter(min(100, (s["scroll"] // 25) * 25) for s in sess)
    return {
        "days": days, "since_ms": since, "events": len(evs),
        "total": _funnel(sess),
        "sources": sources,
        "ads": ads,
        "products": products[:30],
        "sections": sections,
        "devices": dict(Counter(s["dev"] or "?" for s in sess)),
        "landing": dict(Counter(s["landing"] for s in sess).most_common(10)),
        "scroll": {str(k): scroll.get(k, 0) for k in (0, 25, 50, 75, 100)},
    }


def drop_offs(total: Dict[str, Any]) -> List[str]:
    """Câu nói khách rơi nhiều nhất ở bước nào (để biết nên sửa web chỗ nào)."""
    out = []
    prev_key, prev = "sessions", total.get("sessions", 0)
    for st in STEPS[1:]:
        cur = total.get(st, 0)
        if prev:
            out.append(f"{STEP_VI['visit' if prev_key == 'sessions' else prev_key]} → {STEP_VI[st]}: "
                       f"{cur}/{prev} ({_pct(cur, prev)}%)")
        prev_key, prev = st, cur
    return out


def text_report(s: Dict[str, Any], max_rows: int = 6) -> str:
    """Báo cáo ngắn tiếng Việt cho Telegram."""
    t = s["total"]
    days = s["days"]
    head = f"🧭 HÀNH TRÌNH KHÁCH TRÊN WEB ({'hôm nay' if days <= 1 else f'{int(days)} ngày'})"
    if not t["sessions"]:
        return head + "\nChưa có lượt vào web nào được ghi lại."
    lines = [head,
             f"{t['sessions']} lượt vào ({t['visitors']} người), thoát ngay {t['bounce_pct']}%, "
             f"ở lại TB {t['avg_dur']} giây",
             f"Xem mẫu {t['product_view']} • Thêm giỏ {t['add_to_cart']} • Bắt đầu đặt {t['begin_checkout']} • "
             f"Đặt xong {t['purchase']} ({t['conv_pct']}%) • Bấm Messenger {t['messenger_click']}"]
    if t["revenue"]:
        lines.append(f"Doanh thu đơn web: {t['revenue']:,}đ".replace(",", "."))
    lines.append("\nRơi ở đâu:")
    lines += ["• " + x for x in drop_offs(t)]
    lines.append("\nTheo nguồn:")
    for r in s["sources"][:max_rows]:
        lines.append(f"• {r['source']}: {r['sessions']} lượt, giỏ {r['add_to_cart']}, đơn {r['purchase']}, "
                     f"Messenger {r['messenger_click']}")
    if s["products"]:
        lines.append("\nMẫu được xem nhiều: " + ", ".join(
            f"{p['pid']} ({p['sessions_viewed']} xem/{p['sessions_added']} giỏ)" for p in s["products"][:5]))
    reach = [f"{SECTION_VI[k]} {v}%" for k, v in s["sections"].items() if v]
    if reach:
        lines.append("Kéo tới: " + ", ".join(reach))
    return "\n".join(lines)
