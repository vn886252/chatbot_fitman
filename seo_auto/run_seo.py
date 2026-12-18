#!/usr/bin/env python3
"""Chương trình tự động SEO cho website FITMAN.

Mỗi lần chạy:
  1. Đánh thức web trên Render (bản free ngủ khi không có ai vào).
  2. Đọc sitemap.xml để lấy toàn bộ trang (trang chủ + trang từng mẫu).
  3. Chấm từng trang bằng page_checks.py của bộ Claude SEO (47 bài kiểm tra:
     title, mô tả, H1, canonical, ảnh, link, JSON-LD, Open Graph...).
  4. Đo tốc độ trang chủ trên điện thoại bằng Google PageSpeed (pagespeed_check.py).
  5. So với lần chạy trước: lỗi mới, lỗi đã hết, trang mới, trang đổi nội dung.
  6. Báo trang mới/đổi cho Bing, Yandex, Naver... qua IndexNow (indexnow_submit.py).
  7. Viết báo cáo tiếng Việt (report.md, report.json) và gửi Telegram nếu có token.

Không sửa code web, chỉ đọc web và báo cáo. Chạy tay:
    python seo_auto/run_seo.py --tools /đường/dẫn/claude-seo/scripts
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests

DEFAULT_SITE = "https://chatbot-fitman.onrender.com"
# Khoá IndexNow phải giống INDEXNOW_KEY trong backend/app/seo.py (web phục vụ /<khoá>.txt)
INDEXNOW_KEY = "b7cb2db1f631814d71bf18de15a4c690"
UA = "FITMAN-SEO-Auto/1.0 (+kiem tra SEO cua chinh shop)"
VN_TZ = timezone(timedelta(hours=7))
SEVERITY_ORDER = ["Critical", "High", "Medium", "Low"]
SEVERITY_VN = {"Critical": "Nghiêm trọng", "High": "Cao", "Medium": "Vừa", "Low": "Thấp"}
SEVERITY_WEIGHT = {"Critical": 25, "High": 10, "Medium": 3, "Low": 1}

# Tên dễ hiểu cho các lỗi hay gặp (id của page_checks.py)
FINDING_VN = {
    "missing-title": "Thiếu tiêu đề trang",
    "title-too-long": "Tiêu đề dài quá 60 ký tự, Google có thể cắt bớt",
    "title-too-short": "Tiêu đề ngắn dưới 30 ký tự",
    "missing-meta-description": "Thiếu mô tả (meta description)",
    "meta-description-too-long": "Mô tả dài quá 160 ký tự, Google có thể cắt bớt",
    "duplicate-meta-tags": "Thẻ tiêu đề/mô tả/canonical bị lặp",
    "missing-h1": "Thiếu tiêu đề H1",
    "multiple-h1": "Có nhiều hơn 1 thẻ H1",
    "heading-level-skip": "Tiêu đề nhảy cấp (vd H2 sang H4)",
    "missing-canonical": "Thiếu thẻ canonical",
    "canonical-points-elsewhere": "Canonical trỏ sang địa chỉ khác",
    "og-url-differs-from-canonical": "og:url khác canonical",
    "noindex": "Trang đang chặn Google index",
    "noindex-header": "Máy chủ đang chặn Google index trang này",
    "nofollow": "Trang chặn Google đi theo link",
    "missing-viewport": "Thiếu thẻ viewport, điện thoại hiện bị thu nhỏ",
    "missing-lang": "Thiếu khai báo ngôn ngữ trang",
    "placeholder-text": "Còn chữ mẫu (lorem ipsum) trên trang",
    "images-missing-alt": "Ảnh thiếu chữ mô tả (alt)",
    "control-images-missing-alt": "Ảnh trong nút/link thiếu chữ mô tả",
    "decorative-images-missing-alt": "Ảnh trang trí thiếu alt=\"\"",
    "images-missing-dimensions": "Ảnh thiếu kích thước, trang dễ bị giật khi tải",
    "first-image-lazy-loaded": "Ảnh đầu trang tải chậm (lazy), làm trang hiện chậm",
    "links-without-text": "Link không có chữ",
    "generic-anchor-text": "Link ghi chung chung kiểu \"bấm vào đây\"",
    "links-to-http": "Có link http:// không an toàn",
    "mixed-content": "Trang https tải file qua http",
    "deep-dom": "Mã trang lồng quá sâu, trình duyệt vẽ chậm",
    "wide-dom-node": "Một khối có quá nhiều phần tử con",
    "missing-open-graph": "Thiếu thẻ chia sẻ Facebook (Open Graph)",
    "missing-og-image": "Thiếu ảnh khi chia sẻ link lên Facebook",
    "invalid-jsonld": "Dữ liệu cho Google (JSON-LD) bị lỗi",
    "title-not-reflected-in-content": "Chữ trong tiêu đề không có trên trang",
    "description-not-reflected-in-content": "Chữ trong mô tả không có trên trang",
    "thin-content": "Trang ít chữ (dưới 200 từ)",
    "url-too-long": "Địa chỉ trang dài quá 100 ký tự",
}


def log(msg: str) -> None:
    print(msg, flush=True)


def now_vn() -> str:
    return datetime.now(VN_TZ).strftime("%d/%m/%Y %H:%M")


def wake_site(site: str, max_wait: int = 240) -> bool:
    """Render free ngủ sau 15 phút: gọi /ping tới khi web trả lời."""
    deadline = time.time() + max_wait
    while time.time() < deadline:
        try:
            r = requests.get(site + "/ping", timeout=60, headers={"User-Agent": UA})
            if r.status_code < 500:
                return True
        except requests.RequestException:
            pass
        time.sleep(10)
    return False


def sitemap_urls(site: str) -> List[str]:
    try:
        r = requests.get(site + "/sitemap.xml", timeout=60, headers={"User-Agent": UA})
        r.raise_for_status()
        root = ET.fromstring(r.content)
        ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        urls = [e.text.strip() for e in root.iter(ns + "loc") if e.text]
        return urls or [site + "/"]
    except Exception as e:  # noqa: BLE001
        log(f"Không đọc được sitemap.xml: {e}")
        return [site + "/"]


def run_tool(tools: Path, script: str, args: List[str], timeout: int = 180,
             stdin: Optional[str] = None) -> Dict[str, Any]:
    cmd = [sys.executable, str(tools / script), *args]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, input=stdin)
    except subprocess.TimeoutExpired:
        return {"error": f"{script} chạy quá {timeout}s"}
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"error": (p.stderr or p.stdout or "").strip()[-400:] or f"{script} không trả JSON"}


def check_page(tools: Path, url: str) -> Dict[str, Any]:
    t0 = time.time()
    try:
        r = requests.get(url, timeout=60, headers={"User-Agent": UA})
    except requests.RequestException as e:
        return {"url": url, "error": f"không tải được: {e}"}
    ms = int((time.time() - t0) * 1000)
    page = {"url": url, "status": r.status_code, "ms": ms,
            "hash": hashlib.sha256(r.content).hexdigest()[:16]}
    if r.status_code != 200:
        page["error"] = f"trả về mã {r.status_code}"
        return page
    with tempfile.TemporaryDirectory() as tmp:
        html_path = Path(tmp) / "page.html"
        html_path.write_bytes(r.content)
        hdr_path = Path(tmp) / "headers.json"
        hdr_path.write_text(json.dumps(dict(r.headers)), encoding="utf-8")
        res = run_tool(tools, "page_checks.py",
                       ["--file", str(html_path), "--base-url", url, "--headers-json", str(hdr_path)])
    if res.get("error"):
        page["error"] = res["error"]
        return page
    page["findings"] = [
        {"id": f.get("id"), "severity": f.get("severity", "Low"), "message": f.get("message", "")}
        for f in res.get("findings", [])
    ]
    page["title"] = (res.get("facts") or {}).get("title", "")
    return page


def pagespeed(tools: Path, url: str) -> Dict[str, Any]:
    args = [url, "--strategy", "mobile", "--psi-only", "--json"]
    key = os.environ.get("PAGESPEED_API_KEY", "").strip()
    if key:  # không có key thì dùng chung lượt miễn phí của Google, hay bị hết lượt
        args.append("--api-key-stdin")
    res = run_tool(tools, "pagespeed_check.py", args, timeout=240, stdin=key or None)
    psi = (res.get("psi") or {}).get("mobile") or {}
    if res.get("error") and not psi:
        return {"error": str(res["error"])[:300]}
    out: Dict[str, Any] = {}
    names = {"performance": "Tốc độ", "seo": "SEO", "accessibility": "Dễ dùng", "best-practices": "Chuẩn kỹ thuật"}
    for k, v in (psi.get("lighthouse_scores") or {}).items():
        if isinstance(v, (int, float)):
            out[names.get(k, k)] = v
    lcp = (psi.get("lab_metrics") or {}).get("largest-contentful-paint")
    if lcp:
        out["lcp"] = lcp.get("display", "")
    if psi.get("error"):
        out["error"] = str(psi["error"])[:300]
    out["opportunities"] = [o.get("title", "") for o in (psi.get("opportunities") or [])[:3]]
    return out


def indexnow(tools: Path, site: str, urls: List[str]) -> Dict[str, Any]:
    if not urls:
        return {"skipped": "không có trang mới hoặc đổi nội dung"}
    host = urlparse(site).hostname or ""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
        f.write("\n".join(urls))
        urls_file = f.name
    try:
        return run_tool(tools, "indexnow_submit.py",
                        ["--host", host, "--key", INDEXNOW_KEY,
                         "--key-location", f"{site}/{INDEXNOW_KEY}.txt",
                         "--urls-file", urls_file, "--json"])
    finally:
        os.unlink(urls_file)


def aggregate(pages: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    issues: Dict[str, Dict[str, Any]] = {}
    for p in pages:
        for f in p.get("findings", []):
            it = issues.setdefault(f["id"], {"severity": f["severity"], "message": f["message"], "pages": []})
            it["pages"].append(p["url"])
        if p.get("error"):
            it = issues.setdefault("page-error", {"severity": "High", "message": "Trang lỗi", "pages": []})
            it["pages"].append(p["url"])
    return issues


def score(issues: Dict[str, Dict[str, Any]], n_pages: int) -> int:
    lost = 0.0
    for it in issues.values():
        share = len(it["pages"]) / max(1, n_pages)
        lost += SEVERITY_WEIGHT.get(it["severity"], 1) * (0.5 + 0.5 * share)
    return max(0, round(100 - lost))


def short_path(url: str, site: str) -> str:
    return url.replace(site, "") or "/"


def build_report(site: str, pages, issues, sc, prev, psi, idx, new_urls, changed_urls) -> str:
    prev_issues = set((prev or {}).get("issues", {}).keys())
    cur = set(issues.keys())
    lines = [f"📈 BÁO CÁO SEO FITMAN • {now_vn()}",
             f"Web: {site}",
             f"Điểm SEO trên trang: {sc}/100" + (f" (lần trước {prev['score']})" if prev and "score" in prev else ""),
             f"Số trang đã kiểm tra: {len(pages)}"]
    slow = [p for p in pages if p.get("ms", 0) > 3000]
    if psi:
        if psi.get("error") and len(psi) <= 2:
            lines.append(f"Tốc độ (Google PageSpeed, điện thoại): chưa đo được ({psi['error'][:120]})")
        else:
            parts = [f"{k} {v}" for k, v in psi.items() if k not in ("error", "opportunities", "lcp")]
            if psi.get("lcp"):
                parts.append(f"LCP {psi['lcp']}")
            lines.append("Tốc độ trang chủ trên điện thoại: " + (", ".join(parts) or "không có số liệu"))
            if psi.get("opportunities"):
                lines.append("  Gợi ý tăng tốc: " + "; ".join(o for o in psi["opportunities"] if o))
    if slow:
        lines.append(f"Trang tải chậm hơn 3 giây: {len(slow)}")

    new_issue_ids = cur - prev_issues if prev else set()
    fixed_ids = prev_issues - cur if prev else set()
    if issues:
        lines.append("")
        lines.append("Lỗi cần xem:")
        for sev in SEVERITY_ORDER:
            for iid, it in sorted(issues.items()):
                if it["severity"] != sev:
                    continue
                name = FINDING_VN.get(iid, it["message"][:110])
                mark = " 🆕" if iid in new_issue_ids else ""
                sample = ", ".join(short_path(u, site) for u in it["pages"][:2])
                more = f" và {len(it['pages']) - 2} trang khác" if len(it["pages"]) > 2 else ""
                lines.append(f"• [{SEVERITY_VN.get(sev, sev)}] {name}: {len(it['pages'])} trang ({sample}{more}){mark}")
    else:
        lines.append("Không thấy lỗi SEO nào trên trang. 👍")
    if fixed_ids:
        lines.append("Đã hết lỗi so với lần trước: " + ", ".join(FINDING_VN.get(i, i) for i in sorted(fixed_ids)))
    if new_urls:
        lines.append(f"Trang mới: {len(new_urls)} (" + ", ".join(short_path(u, site) for u in new_urls[:3]) + ("..." if len(new_urls) > 3 else "") + ")")
    if changed_urls:
        lines.append(f"Trang đổi nội dung: {len(changed_urls)}")
    if idx:
        if idx.get("skipped"):
            lines.append("IndexNow (Bing, Yandex...): " + idx["skipped"])
        elif idx.get("ok"):
            lines.append(f"Đã báo {idx.get('submitted', '?')} trang mới/đổi cho Bing, Yandex... qua IndexNow ✅")
        else:
            err = idx.get("error") or (idx.get("verify") or {}).get("error") or "không rõ"
            lines.append(f"IndexNow chưa gửi được: {str(err)[:160]}")
    return "\n".join(lines)


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        log("Chưa có TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID: không gửi Telegram.")
        return False
    ok = True
    for i in range(0, len(text), 3800):
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              json={"chat_id": chat, "text": text[i:i + 3800],
                                    "disable_web_page_preview": True}, timeout=30)
            ok = ok and r.ok
        except requests.RequestException:
            ok = False
    log("Đã gửi Telegram." if ok else "Gửi Telegram lỗi.")
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description="Tự động kiểm tra SEO website FITMAN")
    ap.add_argument("--site", default=(os.environ.get("SITE_URL") or DEFAULT_SITE).rstrip("/"))
    ap.add_argument("--tools", required=True, help="Thư mục scripts của bộ Claude SEO")
    ap.add_argument("--state", default="seo_state/state.json", help="Kết quả lần trước để so sánh")
    ap.add_argument("--out", default="seo_report")
    ap.add_argument("--max-pages", type=int, default=200)
    ap.add_argument("--no-pagespeed", action="store_true")
    ap.add_argument("--no-indexnow", action="store_true")
    ap.add_argument("--no-telegram", action="store_true")
    ap.add_argument("--no-wake", action="store_true")
    args = ap.parse_args()

    site = args.site.rstrip("/")
    tools = Path(args.tools).resolve()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    state_path = Path(args.state)
    prev = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else None

    if not args.no_wake:
        log(f"Đánh thức {site} ...")
        if not wake_site(site):
            msg = f"⚠️ SEO FITMAN {now_vn()}: web {site} không trả lời sau 4 phút, chưa kiểm tra được."
            log(msg)
            if not args.no_telegram:
                send_telegram(msg)
            return 1

    urls = sitemap_urls(site)[: args.max_pages]
    log(f"Kiểm tra {len(urls)} trang ...")
    pages = []
    for i, u in enumerate(urls, 1):
        pages.append(check_page(tools, u))
        if i % 10 == 0:
            log(f"  {i}/{len(urls)}")

    issues = aggregate(pages)
    sc = score(issues, len(pages))
    psi = {} if args.no_pagespeed else pagespeed(tools, site + "/")

    prev_hashes = (prev or {}).get("hashes", {})
    hashes = {p["url"]: p.get("hash") for p in pages if p.get("hash")}
    new_urls = [u for u in hashes if prev is not None and u not in prev_hashes]
    changed_urls = [u for u in hashes if u in prev_hashes and prev_hashes[u] != hashes[u]]
    # Lần chạy đầu: báo tất cả trang cho IndexNow một lần
    to_ping = list(hashes) if prev is None else new_urls + changed_urls
    idx = {} if args.no_indexnow else indexnow(tools, site, to_ping)

    report = build_report(site, pages, issues, sc, prev, psi, idx, new_urls, changed_urls)
    (out / "report.md").write_text(report + "\n", encoding="utf-8")
    (out / "report.json").write_text(json.dumps(
        {"site": site, "time": now_vn(), "score": sc, "pages": pages, "issues": issues,
         "pagespeed": psi, "indexnow": idx}, ensure_ascii=False, indent=2), encoding="utf-8")
    saved_hashes = dict(hashes)
    if to_ping and not args.no_indexnow and not idx.get("ok"):
        # IndexNow chưa nhận: giữ hash cũ để lần sau báo lại các trang này
        for u in to_ping:
            if u in prev_hashes:
                saved_hashes[u] = prev_hashes[u]
            else:
                saved_hashes.pop(u, None)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"score": sc, "issues": {k: len(v["pages"]) for k, v in issues.items()},
                                      "hashes": saved_hashes, "time": now_vn()}, ensure_ascii=False), encoding="utf-8")
    log("\n" + report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("```\n" + report + "\n```\n")
    if not args.no_telegram:
        send_telegram(report)
    return 0


if __name__ == "__main__":
    sys.exit(main())
