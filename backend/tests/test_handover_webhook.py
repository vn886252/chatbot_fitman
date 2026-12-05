import sys
import os
import pytest
from unittest.mock import patch, AsyncMock
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.main import app
from app.routers import webhook as wh
from app.routers.webhook import _conversation_history
from app.services.handover_service import (
    _handover_state,
    _bot_sent_mids,
    record_bot_sent,
    is_bot_paused
)

client = TestClient(app)


def setup_function():
    _handover_state.clear()
    _bot_sent_mids.clear()
    wh._first_contact_at.clear()


@pytest.mark.asyncio
async def test_webhook_customer_requests_human():
    customer_id = "fb_customer_101"
    payload = {
        "object": "page",
        "entry": [{
            "messaging": [{
                "sender": {"id": customer_id},
                "recipient": {"id": "page_123"},
                "message": {
                    "mid": "mid.cust_001",
                    "text": "cho tôi gặp nhân viên tư vấn với"
                }
            }]
        }]
    }

    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert, \
         patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as mock_send:
        mock_alert.return_value = True
        mock_send.return_value = True

        res = client.post("/webhook", json=payload)
        assert res.status_code == 200
        assert res.json() == {"status": "EVENT_RECEIVED"}

        # 1. Bot phải gửi thông báo Telegram cho chủ shop
        mock_alert.assert_called_once()
        call_kwargs = mock_alert.call_args[1]
        assert call_kwargs["customer_id"] == customer_id
        assert call_kwargs["event_type"] == "customer_requested"

        # 2. Bot phải nhắn khách câu thông báo chờ nhân viên
        mock_send.assert_called_once()
        assert "nhân viên" in mock_send.call_args[0][1]

        # 3. Trạng thái khách phải chuyển sang paused
        paused, remaining = is_bot_paused(customer_id)
        assert paused is True
        assert remaining > 7100


@pytest.mark.asyncio
async def test_webhook_bot_stays_silent_when_paused():
    customer_id = "fb_customer_102"
    # Giả sử khách đã bị pause
    _handover_state[customer_id] = {
        "paused": True,
        "last_activity": 1000000000.0,
        "reason": "customer_requested"
    }
    # Set last_activity là gần đây (vừa mới pause)
    import time
    _handover_state[customer_id]["last_activity"] = time.time()

    payload = {
        "object": "page",
        "entry": [{
            "messaging": [{
                "sender": {"id": customer_id},
                "recipient": {"id": "page_123"},
                "message": {
                    "mid": "mid.cust_002",
                    "text": "alo shop ơi giá sao"
                }
            }]
        }]
    }

    with patch("app.routers.webhook.generate_response", new_callable=AsyncMock) as mock_llm, \
         patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as mock_send:

        res = client.post("/webhook", json=payload)
        assert res.status_code == 200

        # LLM và send_text_message tuyệt đối KHÔNG được gọi vì bot đang im lặng
        mock_llm.assert_not_called()
        mock_send.assert_not_called()


@pytest.mark.asyncio
async def test_webhook_human_echo_pauses_bot_and_alerts():
    customer_id = "fb_customer_103"
    _conversation_history[customer_id] = [{"role": "user", "content": "áo đen còn size L không shop"}]  # khách đã nhắn từ trước
    payload = {
        "object": "page",
        "entry": [{
            "messaging": [{
                "sender": {"id": "page_123"},
                "recipient": {"id": customer_id},
                "message": {
                    "is_echo": True,
                    "mid": "mid.human_page_inbox_001",
                    "text": "Chào anh, em là nhân viên Fitman đây ạ!"
                }
            }]
        }]
    }

    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert:
        mock_alert.return_value = True

        res = client.post("/webhook", json=payload)
        assert res.status_code == 200

        # Bot nhận diện người thật nhắn từ Inbox -> gửi Telegram alert
        mock_alert.assert_called_once()
        assert mock_alert.call_args[1]["event_type"] == "human_chatting"
        assert mock_alert.call_args[1]["customer_id"] == customer_id

        # Trạng thái bot với khách chuyển thành paused
        paused, _ = is_bot_paused(customer_id)
        assert paused is True


@pytest.mark.asyncio
async def test_webhook_bot_own_echo_is_ignored():
    customer_id = "fb_customer_104"
    bot_mid = "mid.bot_sent_001"
    record_bot_sent(bot_mid)

    payload = {
        "object": "page",
        "entry": [{
            "messaging": [{
                "sender": {"id": "page_123"},
                "recipient": {"id": customer_id},
                "message": {
                    "is_echo": True,
                    "mid": bot_mid,
                    "text": "Dạ đơn của anh là..."
                }
            }]
        }]
    }

    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert:
        res = client.post("/webhook", json=payload)
        assert res.status_code == 200

        # Vì là echo từ chính bot gửi -> không gửi alert, không pause người thật
        mock_alert.assert_not_called()


@pytest.mark.asyncio
async def test_webhook_human_echo_with_business_suite_app_id_pauses_bot():
    """Khi chủ shop nhắn từ Meta Business Suite web/mobile (có app_id), bot vẫn phải lập tức tạm dừng!"""
    customer_id = "fb_customer_business_suite_99"
    _conversation_history[customer_id] = [{"role": "user", "content": "ship về Đà Nẵng mấy ngày shop"}]
    payload = {
        "object": "page",
        "entry": [{
            "messaging": [{
                "sender": {"id": "page_123"},
                "recipient": {"id": customer_id},
                "message": {
                    "is_echo": True,
                    "mid": "mid.human_mbs_002",
                    "app_id": 256002347743983,  # Meta Business Suite internal app_id
                    "text": "Chào bạn, chủ shop đang trực tiếp chat đây ạ!"
                }
            }]
        }]
    }

    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert:
        mock_alert.return_value = True

        res = client.post("/webhook", json=payload)
        assert res.status_code == 200

        # Bot nhận diện người thật nhắn từ Business Suite -> gửi Telegram alert
        mock_alert.assert_called_once()
        assert mock_alert.call_args[1]["event_type"] == "human_chatting"
        assert mock_alert.call_args[1]["customer_id"] == customer_id

        # Trạng thái bot với khách chuyển thành paused
        paused, _ = is_bot_paused(customer_id)
        assert paused is True


@pytest.mark.asyncio
async def test_webhook_admin_intervention_during_generation_suppresses_reply():
    """Nếu admin vào nhắn trong lúc bot đang gọi LLM, bot phải hủy câu trả lời và giữ im lặng!"""
    customer_id = "fb_customer_intervention_88"

    # Giả lập LLM chạy chậm, trong lúc chạy admin nhắn tin làm pause_bot
    async def fake_llm(*args, **kwargs):
        from app.services.handover_service import pause_bot
        pause_bot(customer_id, reason="human_chatting")
        return {"reply_text": "Dạ em tư vấn cho anh...", "tool_calls_made": []}

    payload = {
        "object": "page",
        "entry": [{
            "messaging": [{
                "sender": {"id": customer_id},
                "recipient": {"id": "page_123"},
                "message": {
                    "text": "Tư vấn cho mình với",
                    "mid": "mid.cust_msg_001"
                }
            }]
        }]
    }

    with patch("app.routers.webhook.generate_response", side_effect=fake_llm), \
         patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as mock_send:
        res = client.post("/webhook", json=payload)
        assert res.status_code == 200
        # Bot tuyệt đối KHÔNG gửi tin nhắn đè lên tin của admin
        mock_send.assert_not_called()


def _echo(customer_id, mid, text):
    return {"object": "page", "entry": [{"messaging": [{
        "sender": {"id": "page_123"}, "recipient": {"id": customer_id},
        "message": {"is_echo": True, "mid": mid, "text": text}}]}]}


@pytest.mark.asyncio
async def test_ad_greeting_echo_right_after_first_message_does_not_pause():
    """Lời chào của mẫu quảng cáo (chủ shop tự viết, có giá + hỏi cao nặng) tới ngay sau tin đầu tiên của khách:
    bot không được tạm dừng, nếu không khách quảng cáo không ai trả lời."""
    customer_id = "fb_new_ad_customer_1"
    wh._conversation_history.pop(customer_id, None)
    wh._mark_first_contact(customer_id)  # khách vừa bấm "Tư vấn size cho mình"
    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert:
        res = client.post("/webhook", json=_echo(customer_id, "mid.greet_001",
                                                 "Áo bóng rổ 150k + 30k ship, 2 áo 300k freeship. Anh cao nặng bao nhiêu ạ?"))
        assert res.status_code == 200
        mock_alert.assert_not_called()
    paused, _ = is_bot_paused(customer_id)
    assert paused is False


@pytest.mark.asyncio
async def test_ad_greeting_echo_before_first_message_does_not_pause(monkeypatch):
    """Lời chào tới trước, vài giây sau khách mới nhắn tin đầu tiên: vẫn là lời chào, không dừng bot."""
    import asyncio
    monkeypatch.setattr(wh, "GREETING_ECHO_WINDOW", 0.2)
    customer_id = "fb_new_ad_customer_2"
    wh._conversation_history.pop(customer_id, None)
    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert:
        task = asyncio.create_task(wh._check_unknown_echo_later(customer_id, "Áo bóng rổ 150k + 30k ship ạ"))
        await asyncio.sleep(0.05)
        wh._mark_first_contact(customer_id)  # khách nhắn "Giá bao nhiêu?"
        await task
        mock_alert.assert_not_called()
    paused, _ = is_bot_paused(customer_id)
    assert paused is False


@pytest.mark.asyncio
async def test_admin_reply_to_old_customer_after_data_wipe_still_pauses(monkeypatch):
    """Sau khi deploy bot mất dữ liệu: chủ shop trả lời khách cũ (khách không nhắn gì thêm) thì bot vẫn phải dừng."""
    monkeypatch.setattr(wh, "GREETING_ECHO_WINDOW", 0.05)
    customer_id = "fb_old_customer_after_wipe"
    wh._conversation_history.pop(customer_id, None)
    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert, \
            patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"):
        await wh._check_unknown_echo_later(customer_id, "Dạ anh ơi đơn của anh mai giao nha")
        mock_alert.assert_called_once()
        assert mock_alert.call_args[1]["event_type"] == "human_chatting"
    paused, _ = is_bot_paused(customer_id)
    assert paused is True


@pytest.mark.asyncio
async def test_admin_reply_long_after_first_message_pauses():
    """Khách mới nhắn từ lâu (quá 20 giây) rồi chủ shop mới vào trả lời: người thật, dừng bot."""
    import time as _t
    customer_id = "fb_new_customer_admin_later"
    wh._conversation_history[customer_id] = [{"role": "user", "content": "Giá bao nhiêu?"}]
    wh._first_contact_at[customer_id] = _t.time() - 120
    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as mock_alert:
        res = client.post("/webhook", json=_echo(customer_id, "mid.admin_later_001", "Dạ anh cao nặng bao nhiêu ạ"))
        assert res.status_code == 200
        mock_alert.assert_called_once()
    paused, _ = is_bot_paused(customer_id)
    assert paused is True
