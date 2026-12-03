"""Gắn nhãn quảng cáo vào cuộc chat trong hộp thư Page khi khách bấm quảng cáo tin nhắn."""
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings
from app.services import inbox_label_service as lbl


def _r(payload, status=200):
    r = MagicMock()
    r.status_code = status
    r.json.return_value = payload
    r.text = str(payload)
    return r


def test_label_text_is_short_and_has_ad_and_adset():
    assert lbl.build_ad_label("Video B1", "Nam 18-35") == "QC: Video B1 | Nam 18-35"
    assert lbl.build_ad_label("", "", fallback="Áo Bóng Rổ") == "QC: Áo Bóng Rổ"
    assert len(lbl.build_ad_label("x" * 80, "y" * 80)) <= 50
    assert lbl.build_ad_label("", "") == ""


@pytest.mark.asyncio
async def test_creates_label_once_then_attaches_to_customer(monkeypatch):
    monkeypatch.setattr(settings, "FB_PAGE_ACCESS_TOKEN", "page_tok")
    monkeypatch.setattr(lbl, "_LABEL_IDS", {})
    monkeypatch.setattr(lbl, "_LOADED", False)
    with patch("httpx.AsyncClient.get", new_callable=AsyncMock) as g, \
         patch("httpx.AsyncClient.post", new_callable=AsyncMock) as p:
        g.return_value = _r({"data": [{"id": "L_old", "page_label_name": "QC: cũ"}]})
        p.side_effect = [_r({"id": "L_new"}), _r({"success": True}), _r({"success": True})]
        assert await lbl.label_customer("psid_1", "QC: Video B1 | Nam") is True
        assert await lbl.label_customer("psid_2", "QC: Video B1 | Nam") is True
    urls = [c.args[0] for c in p.await_args_list]
    assert urls[0].endswith("/me/custom_labels")
    assert p.await_args_list[0].kwargs["json"] == {"page_label_name": "QC: Video B1 | Nam"}
    assert urls[1].endswith("/L_new/label") and p.await_args_list[1].kwargs["json"] == {"user": "psid_1"}
    # Lần 2 dùng lại nhãn đã tạo, không tạo trùng
    assert urls[2].endswith("/L_new/label") and len(urls) == 3
    assert g.await_count == 1


@pytest.mark.asyncio
async def test_label_errors_never_break_chat(monkeypatch):
    monkeypatch.setattr(settings, "FB_PAGE_ACCESS_TOKEN", "page_tok")
    monkeypatch.setattr(lbl, "_LABEL_IDS", {})
    monkeypatch.setattr(lbl, "_LOADED", True)
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as p:
        p.return_value = _r({"error": {"message": "Page Contact Terms not accepted"}}, status=400)
        assert await lbl.label_customer("psid_1", "QC: X") is False


def test_ad_click_labels_conversation_and_alert_shows_ad_and_adset(monkeypatch):
    from starlette.testclient import TestClient
    from app.main import app
    from app.services import meta_ads_service as ads
    from app.services.customer_service import get_customer_profile
    monkeypatch.setattr(settings, "FB_AD_ACCOUNT_ID", "1")
    monkeypatch.setattr(settings, "FB_ADS_ACCESS_TOKEN", "t")

    async def fake_lookup(ad_id):
        return {"ad_id": ad_id, "ad_name": "Video B1", "adset_name": "Nam 18-35", "campaign_name": "Bóng rổ T12",
                "adset_id": "s1", "campaign_id": "c1"}
    monkeypatch.setattr(ads, "lookup_ad", fake_lookup)

    payload = {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [{
        "sender": {"id": "psid_ad_1"}, "recipient": {"id": "page"}, "timestamp": 1,
        "message": {"mid": "mid_ad_1", "text": "Tôi quan tâm đến sản phẩm này",
                    "referral": {"source": "ADS", "type": "OPEN_THREAD", "ad_id": "120001",
                                 "ads_context_data": {"ad_title": "Áo bóng rổ"}}}}]}]}
    with patch("app.routers.webhook.label_customer", new_callable=AsyncMock, return_value=True) as mock_label, \
         patch("app.services.telegram_service.send_ad_referral_alert", new_callable=AsyncMock) as mock_alert, \
         patch("app.routers.webhook.send_text_message", new_callable=AsyncMock), \
         patch("app.routers.webhook.send_image_message", new_callable=AsyncMock), \
         patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"), \
         patch("app.routers.webhook.generate_response", new_callable=AsyncMock):
        assert TestClient(app).post("/webhook", json=payload).status_code == 200
    mock_label.assert_awaited_once_with("psid_ad_1", "QC: Video B1 | Nam 18-35")
    kw = mock_alert.await_args.kwargs
    assert kw["ad_name"] == "Video B1" and kw["adset_name"] == "Nam 18-35" and kw["meta_campaign_name"] == "Bóng rổ T12"
    prof = get_customer_profile("psid_ad_1")
    assert prof["ad_id"] == "120001" and prof["ad_name"] == "Video B1" and prof["adset_name"] == "Nam 18-35"
