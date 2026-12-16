import base64
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from starlette.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings
from app.main import app
from app.services import meta_ads_service as ads

client = TestClient(app)


@pytest.fixture
def admin(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "secret123")
    monkeypatch.setattr(settings, "FB_AD_ACCOUNT_ID", "1234")
    monkeypatch.setattr(settings, "FB_ADS_ACCESS_TOKEN", "tok")
    return {"X-Admin-Password": "secret123"}


def _resp(payload, status=200):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    return r


def test_admin_locked_without_password(monkeypatch):
    monkeypatch.setattr(settings, "ADMIN_PASSWORD", "")
    res = client.get("/api/admin/ads/status", headers={"X-Admin-Password": "anything"})
    assert res.status_code == 403


def test_admin_wrong_password(admin):
    res = client.get("/api/admin/ads/status", headers={"X-Admin-Password": "wrong"})
    assert res.status_code == 401


def test_admin_status_ok(admin):
    res = client.get("/api/admin/ads/status", headers=admin)
    assert res.status_code == 200
    assert res.json()["configured"] is True


def test_admin_page_served():
    res = client.get("/admin/ads")
    assert res.status_code == 200


def test_list_campaigns_parses_insights(admin):
    payload = {"data": [{
        "id": "c1", "name": "Mẫu 46", "status": "ACTIVE", "effective_status": "ACTIVE",
        "daily_budget": "200000",
        "insights": {"data": [{
            "spend": "150000", "impressions": "12000", "reach": "9000", "clicks": "300",
            "ctr": "2.5", "cpc": "500",
            "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "30"}]
        }]}
    }]}
    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = _resp(payload)
        res = client.get("/api/admin/ads/campaigns?date_preset=today", headers=admin)
    assert res.status_code == 200
    c = res.json()["campaigns"][0]
    assert c["daily_budget"] == 200000
    assert c["insights"]["spend"] == 150000
    assert c["insights"]["messages"] == 30
    assert c["insights"]["cost_per_message"] == 5000
    assert mock_get.call_args[0][0].endswith("/act_1234/campaigns")
    assert settings.FB_GRAPH_VERSION in mock_get.call_args[0][0]


def test_invalid_date_preset_rejected(admin):
    res = client.get("/api/admin/ads/campaigns?date_preset=hack", headers=admin)
    assert res.status_code == 400


def test_pause_campaign(admin):
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _resp({"success": True})
        res = client.post("/api/admin/ads/objects/c1/status", headers=admin, json={"status": "paused"})
    assert res.status_code == 200
    assert mock_post.call_args[1]["data"]["status"] == "PAUSED"


def test_budget_too_small_rejected(admin):
    res = client.post("/api/admin/ads/objects/c1/budget", headers=admin, json={"daily_budget": 1000})
    assert res.status_code == 400


def test_meta_error_message_passed_through(admin):
    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = _resp({"error": {"message": "Invalid OAuth access token."}}, status=400)
        res = client.get("/api/admin/ads/overview", headers=admin)
    assert res.status_code == 400
    assert "OAuth" in res.json()["detail"]


@pytest.mark.asyncio
async def test_sync_spend_replaces_manual_for_same_day(admin, tmp_path, monkeypatch):
    from app.services import ad_service
    spend_file = tmp_path / "ad_spend.json"
    spend_file.write_text(json.dumps([
        {"id": "m1", "date": "2026-12-01", "amount": 999999, "post_id": "", "campaign_id": "", "note": "nhập tay"},
        {"id": "m2", "date": "2026-11-01", "amount": 50000, "post_id": "", "campaign_id": "", "note": "nhập tay"},
    ]), encoding="utf-8")
    monkeypatch.setattr(ad_service, "AD_SPEND_FILE", str(spend_file))

    async def fake_daily(since, until):
        return {"2026-12-01": 120000, "2026-12-02": 80000}

    monkeypatch.setattr(ads, "fetch_daily_spend", fake_daily)
    await ads.sync_spend_to_reports(days=3)
    # Ngày 01/12 chỉ tính số từ Meta (120k), bỏ số nhập tay; ngày 01/11 vẫn giữ số nhập tay
    assert ad_service.get_ad_spend_total("2026-12-01", "2026-12-02") == 200000
    assert ad_service.get_ad_spend_total("2026-11-01", "2026-11-01") == 50000
    # Đồng bộ lần 2 không cộng trùng
    await ads.sync_spend_to_reports(days=3)
    assert ad_service.get_ad_spend_total("2026-12-01", "2026-12-02") == 200000


def test_custom_order_saves_uploaded_artwork_and_sends_to_telegram():
    png = base64.b64encode(b"\x89PNG\r\n\x1a\nfakepng").decode()
    payload = {
        "ten_khach_hang": "Khách test",
        "so_dien_thoai": "0901234567",
        "dia_chi": "12 Nguyễn Huệ, Quận 1, TP.HCM",
        "anh_in_base64": f"data:image/png;base64,{png}",
    }
    with patch("app.services.telegram_service.send_new_order_notification", new_callable=AsyncMock) as mock_noti, \
         patch("app.services.telegram_service.send_telegram_photo_file", new_callable=AsyncMock) as mock_photo:
        res = client.post("/api/custom-order", json=payload)
    data = res.json()
    assert data["success"] is True
    mock_noti.assert_called_once()
    mock_photo.assert_called_once()
    saved_path = mock_photo.call_args[0][0]
    assert os.path.isfile(saved_path)
    order = mock_noti.call_args[0][0]
    assert order["custom_details"]["anh_in_url"].startswith("/media/custom/")
    # Ảnh phải xem được qua đường dẫn /media
    assert client.get(order["custom_details"]["anh_in_url"]).status_code == 200


def test_custom_order_rejects_non_image_upload():
    payload = {
        "so_dien_thoai": "0901234567",
        "dia_chi": "12 Nguyễn Huệ, Quận 1",
        "anh_in_base64": "data:text/html;base64," + base64.b64encode(b"<script>").decode(),
    }
    res = client.post("/api/custom-order", json=payload)
    assert res.json()["success"] is False


def test_quick_order_from_web_ad_is_attributed_per_campaign_and_ad(admin, tmp_path, monkeypatch):
    """Đơn web có nguồn ads + đơn Messenger từ ads -> ghép đúng chiến dịch, quảng cáo, CPA, ROAS."""
    from app.services import order_service
    orders_file = tmp_path / "orders.json"
    orders_file.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(order_service, "ORDERS_FILE", orders_file)

    web_src = {"utm_source": "facebook", "utm_campaign": "Mẫu 46 47", "utm_content": "Video 46",
               "campaign_id": "c1", "adset_id": "s1", "ad_id": "a1", "first_seen": "2026-12-03T00:00:00Z"}
    with patch("app.services.telegram_service.send_new_order_notification", new_callable=AsyncMock):
        r = client.post("/api/quick-order", json={
            "customer_name": "Trần Hoàng Phúc", "customer_phone": "0901234567",
            "shipping_address": "12 Lê Lợi, Quận 1, TP.HCM", "total_amount": 400000,
            "items": [{"id": "B1", "name": "Áo 46", "qty": 3}], "ad_source": web_src})
        assert r.json()["success"] is True
        # Đơn không đến từ ads
        client.post("/api/quick-order", json={
            "customer_name": "Chị Lan", "customer_phone": "0912345678",
            "shipping_address": "34 Hai Bà Trưng, Quận 3", "total_amount": 180000,
            "items": [{"id": "R7", "name": "Áo 30", "qty": 1}], "ad_source": {"utm_source": ""}})

    saved = json.loads(orders_file.read_text(encoding="utf-8"))
    assert saved[0]["ad_source"]["channel"] == "website"
    assert saved[0]["ad_source"]["ad_id"] == "a1"
    assert "ad_source" not in saved[1]

    # Thêm 1 đơn Messenger đến từ quảng cáo a2 (chỉ biết ad_id)
    saved.append({"id": "ORD-M", "date": saved[0]["date"], "created_at": saved[0]["created_at"],
                  "ten_khach_hang": "Lê Minh Khang", "so_dien_thoai": "0987654321", "tong_tien": 300000,
                  "danh_sach_mon": ["2 áo"], "ad_source": {"channel": "messenger", "campaign": "Mẫu 46", "ad_id": "a2"}})
    orders_file.write_text(json.dumps(saved, ensure_ascii=False), encoding="utf-8")

    async def fake_insights(since, until):
        return [
            {"campaign_id": "c1", "campaign_name": "Mẫu 46 47", "adset_id": "s1", "adset_name": "Nam 18-35",
             "ad_id": "a1", "ad_name": "Video 46", "spend": 100000, "impressions": 1000, "clicks": 50, "messages": 0},
            {"campaign_id": "c1", "campaign_name": "Mẫu 46 47", "adset_id": "s1", "adset_name": "Nam 18-35",
             "ad_id": "a2", "ad_name": "Ảnh 46", "spend": 200000, "impressions": 3000, "clicks": 80, "messages": 20},
            {"campaign_id": "c2", "campaign_name": "Basketball", "adset_id": "s2", "adset_name": "All",
             "ad_id": "a3", "ad_name": "Bóng rổ", "spend": 150000, "impressions": 2000, "clicks": 40, "messages": 10},
        ]
    monkeypatch.setattr(ads, "fetch_ad_insights", fake_insights)

    res = client.get("/api/admin/ads/attribution?period=today", headers=admin)
    assert res.status_code == 200
    d = res.json()
    assert d["totals"]["orders"] == 3
    assert d["totals"]["ad_orders"] == 2
    assert d["totals"]["ad_revenue"] == 700000
    assert d["totals"]["ad_spend"] == 450000
    camps = {c["campaign_name"]: c for c in d["campaigns"]}
    assert camps["Mẫu 46 47"]["orders"] == 2
    assert camps["Mẫu 46 47"]["revenue"] == 700000
    assert camps["Mẫu 46 47"]["cpa"] == 150000
    assert camps["Basketball"]["orders"] == 0 and camps["Basketball"]["roas"] == 0
    ads_rows = {a["ad_id"]: a for a in d["ads"]}
    assert ads_rows["a1"]["orders"] == 1 and ads_rows["a1"]["revenue"] == 400000
    assert ads_rows["a2"]["orders"] == 1 and ads_rows["a2"]["close_rate"] == 5.0
    customers = {o["customer"]: o for o in d["orders"]}
    assert customers["Trần Hoàng Phúc"]["channel"] == "website"
    assert customers["Trần Hoàng Phúc"]["ad_name"] == "Video 46"
    assert customers["Lê Minh Khang"]["channel"] == "messenger"


@pytest.mark.asyncio
async def test_meta_purchases_from_inbox_orders_are_read_per_ad(admin, monkeypatch):
    """Đơn kyle tạo trong hộp thư Meta Business Suite -> Meta báo lượt mua theo từng quảng cáo."""
    payload = {"data": [{
        "campaign_id": "c1", "campaign_name": "Bóng rổ", "adset_id": "s1", "adset_name": "Nam",
        "ad_id": "a1", "ad_name": "Video B1", "spend": "200000", "impressions": "5000", "clicks": "90",
        "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "20"},
                    {"action_type": "onsite_conversion.purchase", "value": "4"}],
        "action_values": [{"action_type": "onsite_conversion.purchase", "value": "1600000"}],
    }]}
    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as mock_get:
        mock_get.return_value = _resp(payload)
        rows = await ads.fetch_ad_insights("2026-12-01", "2026-12-03")
    assert "action_values" in mock_get.call_args[1]["params"]["fields"]
    assert rows[0]["meta_purchases"] == 4 and rows[0]["meta_purchase_value"] == 1600000

    async def fake_insights(since, until):
        return rows
    monkeypatch.setattr(ads, "fetch_ad_insights", fake_insights)
    d = client.get("/api/admin/ads/attribution?period=today", headers=admin).json()
    a = {x["ad_id"]: x for x in d["ads"]}["a1"]
    assert a["meta_purchases"] == 4 and a["meta_cpa"] == 50000
    assert d["totals"]["meta_purchases"] == 4
