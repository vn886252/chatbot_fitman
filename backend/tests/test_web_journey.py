"""Hành trình khách trên web (kyle 25/12): ghi sự kiện, đơn web ghi purchase, xuất cho máy shop, phễu."""
import json
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from app import journey, journey_report
from app.config import settings
from app.main import app
from app.storage import data_file

client = TestClient(app)
UA_PHONE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
            "Mobile/15E148 [FBAN/FBIOS;FBAV/500.0]")


@pytest.fixture(autouse=True)
def fresh_log(monkeypatch):
    for name in (journey.EVENTS_FILE, journey.OLD_FILE):
        p = data_file(name)
        if p.exists():
            p.unlink()
    journey._seen.clear()
    journey._rate.clear()
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "mk-test")
    yield


def batch(events, **kw):
    body = {"v": 1, "vid": "vis-abcdef12", "sid": "ses-abcdef12", "landing": "/", "ref": "", "dev": "m",
            "src": {"utm_source": "facebook", "utm_campaign": "Bong ro", "utm_content": "Video B1",
                    "campaign_id": "c1", "adset_id": "s1", "ad_id": "a1", "fbclid": "IwAR1abc"},
            "fbc": "fb.1.1766700000000.IwAR1abcdefgh", "fbp": "", "events": events}
    body.update(kw)
    return body


def ev(i, name, **kw):
    return {"id": f"evt-{i:06d}", "ev": name, "ts": 1766700000000 + i, "path": "/", **kw}


def post(body, ua=UA_PHONE):
    return client.post("/api/track", content=json.dumps(body), headers={"Content-Type": "text/plain", "User-Agent": ua})


def test_track_saves_clean_events_without_personal_data():
    r = post(batch([ev(1, "page_view", title="FITMAN"), ev(2, "product_view", pid="CBUM_09", val=150000),
                    ev(3, "add_to_cart", pid="CBUM_09"), ev(4, "hack", pid="x"),
                    {"id": "bad id!", "ev": "scroll", "pct": 50}, ev(5, "scroll", pct=999),
                    ev(6, "search", q="áo đen " * 20), ev(7, "add_to_cart", pid="<script>")]))
    assert r.status_code == 204
    rows = journey.read_events()
    assert [e["ev"] for e in rows] == ["page_view", "product_view", "add_to_cart", "scroll", "search", "add_to_cart"]
    assert rows[0]["app"] == "fb" and rows[0]["dev"] == "m"
    assert rows[0]["src"]["ad_id"] == "a1" and rows[0]["fbc"].startswith("fb.1.")
    assert rows[3]["pct"] == 100
    assert len(rows[4]["q"]) <= 40
    assert "pid" not in rows[5]
    sts = [e["st"] for e in rows]
    assert sts == sorted(sts) and len(set(sts)) == len(sts)
    raw = data_file(journey.EVENTS_FILE).read_text(encoding="utf-8")
    assert "ip" not in json.loads(raw.splitlines()[0])


def test_bots_bad_ids_and_repeats_are_ignored():
    assert post(batch([ev(1, "page_view")]), ua="Mozilla/5.0 (compatible; Googlebot/2.1)").status_code == 204
    assert post(batch([ev(1, "page_view")]), ua="Mozilla/5.0 HeadlessChrome/140").status_code == 204
    assert post(batch([ev(1, "page_view")], vid="x")).status_code == 204
    assert journey.read_events() == []
    post(batch([ev(1, "page_view")]))
    post(batch([ev(1, "page_view")]))  # trình duyệt gửi lại cùng id
    assert len(journey.read_events()) == 1
    assert client.post("/api/track", content="{not json", headers={"User-Agent": UA_PHONE}).status_code == 400
    assert client.post("/api/track", content="x" * 40000, headers={"User-Agent": UA_PHONE}).status_code == 413


def test_rate_limit_per_ip(monkeypatch):
    monkeypatch.setattr(journey, "RATE_MAX_EVENTS", 5)
    assert post(batch([ev(i, "scroll", pct=25) for i in range(4)])).status_code == 204
    assert post(batch([ev(i, "scroll", pct=25) for i in range(10, 14)])).status_code == 429


def test_export_needs_password_and_pages_by_st():
    post(batch([ev(i, "page_view") for i in range(5)]))
    assert client.get("/api/track/export").status_code == 401
    assert client.get("/api/track/export", headers={"X-Admin-Password": "sai"}).status_code == 401
    h = {"X-Admin-Password": "mk-test"}
    first = client.get("/api/track/export", params={"limit": 3}, headers=h).json()
    assert len(first["events"]) == 3 and first["more"] is True
    rest = client.get("/api/track/export", params={"since": first["next"]}, headers=h).json()
    assert len(rest["events"]) == 2 and rest["more"] is False
    assert {e["id"] for e in first["events"]} | {e["id"] for e in rest["events"]} == {f"evt-{i:06d}" for i in range(5)}


def test_export_locked_without_admin_password(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "")
    assert client.get("/api/track/export", headers={"X-Admin-Password": "x"}).status_code == 403


def test_web_order_records_purchase_in_the_same_session():
    post(batch([ev(1, "page_view"), ev(2, "add_to_cart", pid="B1"), ev(3, "begin_checkout", val=180000, n=1)]))
    with patch("app.services.telegram_service.send_new_order_notification", new_callable=AsyncMock):
        r = client.post("/api/quick-order", headers={"User-Agent": UA_PHONE}, json={
            "customer_name": "Nguyễn Văn Test", "customer_phone": "0901234567",
            "shipping_address": "12 Lê Lợi, Quận 1, TP.HCM", "total_amount": 1,
            "items": [{"id": "B1", "name": "x", "qty": 2, "size": "L"}],
            "ad_source": {"utm_campaign": "Bong ro", "ad_id": "a1"},
            "journey": {"vid": "vis-abcdef12", "sid": "ses-abcdef12", "fbc": "fb.1.1766700000000.IwAR1abcdefgh"}})
    data = r.json()
    assert data["success"] is True
    buys = [e for e in journey.read_events() if e["ev"] == "purchase"]
    assert len(buys) == 1
    b = buys[0]
    assert b["order_id"] == data["order_id"] and b["val"] == 300000 and b["n"] == 2 and b["pids"] == ["B1"]
    assert b["sid"] == "ses-abcdef12" and b["src"]["ad_id"] == "a1"
    assert "0901234567" not in json.dumps(b, ensure_ascii=False) and "Lê Lợi" not in json.dumps(b, ensure_ascii=False)
    s = client.get("/api/admin/journey/summary", headers={"X-Admin-Password": "mk-test"}).json()
    t = s["total"]
    assert (t["sessions"], t["add_to_cart"], t["begin_checkout"], t["purchase"], t["revenue"]) == (1, 1, 1, 1, 300000)
    assert s["ads"][0]["ad_id"] == "a1" and s["ads"][0]["purchase"] == 1
    assert "Đặt xong 1" in s["text"]
    data_file("orders.json").unlink(missing_ok=True)


def test_summary_funnel_sources_sections_and_advice_text():
    now = 1766700000000
    evs = []

    def add(sid, ev_name, i, src=None, ref="", **kw):
        evs.append({"id": f"{sid}-{i}", "ev": ev_name, "st": now - 1000 + i, "vid": "v" + sid, "sid": sid,
                    "src": src or {}, "ref": ref, "dev": "m", "landing": "/", **kw})

    ad = {"utm_campaign": "Bong ro", "utm_content": "Video B1", "ad_id": "a1"}
    add("s1", "page_view", 1, ad)
    add("s1", "add_to_cart", 2, ad, pid="B1")            # thêm giỏ thẳng ở lưới (không mở ảnh) vẫn tính đã xem mẫu
    add("s1", "section_view", 3, ad, sec="feedbacks")
    add("s2", "page_view", 4, ref="google.com")
    add("s2", "product_view", 5, ref="google.com", pid="R4")
    add("s3", "page_view", 6, ref="l.facebook.com")
    add("s3", "messenger_click", 7, ref="l.facebook.com", pid="R4")
    add("s4", "page_view", 8)
    add("s4", "scroll", 9, pct=25)
    s = journey_report.summary(evs, days=1, now_ms=now)
    t = s["total"]
    assert (t["sessions"], t["product_view"], t["add_to_cart"], t["purchase"], t["messenger_click"]) == (4, 2, 1, 0, 1)
    labels = {r["source"] for r in s["sources"]}
    assert {"QC Bong ro / Video B1", "Google / tìm kiếm", "Facebook / Instagram (không phải QC)", "Gõ thẳng / không rõ"} == labels
    assert s["sections"]["feedbacks"] == 25.0
    assert s["products"][0]["pid"] == "R4"
    drops = journey_report.drop_offs(t)
    assert drops[0].startswith("Vào web → Xem mẫu: 2/4")
    txt = journey_report.text_report(s)
    assert "4 lượt vào" in txt and "Rơi ở đâu" in txt
    assert "Shopee" not in txt and "TikTok" not in txt
    old = journey_report.summary(evs, days=1, now_ms=now + 3 * 86400000)
    assert old["total"]["sessions"] == 0


def test_pages_load_journey_script():
    assert "/static/js/journey.js" in client.get("/").text
    assert "/static/js/journey.js" in client.get("/thank-you.html").text
    from app import seo
    prod = seo.product_page({"id": "CBUM_09", "name": "Áo CBUM 09", "image": "/static/x.jpg", "price": 150000})
    assert 'data-pid="CBUM_09"' in prod and "/static/js/journey.js" in prod
    page = client.get("/admin/journey")
    assert page.status_code == 200 and "noindex" in page.text
