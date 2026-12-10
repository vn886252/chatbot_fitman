"""Khách cũ nhắn lại (kyle 10/12, khách Phú Gym). Kyle chọn: bot trả lời ngay + báo Telegram (notify, mặc định).
Chế độ wait (chờ chủ shop 15 phút) vẫn giữ để bật bằng biến môi trường. Facebook giả, không gọi mạng."""
import asyncio
import importlib.util
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.config import settings
from app.services import returning_service as rs

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_kc", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)


def _fb(times, status=200):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/me/conversations") and request.url.params.get("user_id")
        if status != 200:
            return httpx.Response(status, json={"error": {"code": 10, "message": "no permission"}})
        return httpx.Response(200, json={"data": [{"message_count": 360, "messages": {
            "data": [{"created_time": t} for t in times]}}]})
    return httpx.MockTransport(handler)


TODAY = time.strftime("%Y-%m-%dT%H:%M:%S+0000", time.gmtime())
OLD = ["2025-01-09T08:01:31+0000", "2024-11-13T09:14:46+0000"]


@pytest.fixture
def fb(monkeypatch):
    monkeypatch.setattr(settings, "FB_PAGE_ACCESS_TOKEN", "page-tok")
    monkeypatch.setattr(settings, "RETURNING_CUSTOMER_MODE", "wait")
    rs._state.clear()
    yield monkeypatch
    rs._state.clear()
    monkeypatch.setattr(rs, "_transport", None)


def test_old_customer_is_held_and_new_customer_is_not(fb):
    fb.setattr(rs, "_transport", _fb([TODAY] + OLD))
    assert asyncio.run(rs.check("p_old", has_history=False)) == ("hold", True)
    assert asyncio.run(rs.check("p_old", has_history=False)) == ("hold", False)  # báo Telegram 1 lần
    fb.setattr(rs, "_transport", _fb([TODAY, TODAY]))
    assert asyncio.run(rs.check("p_new", has_history=False)) == ("normal", False)
    # bot đã có lịch sử chat với khách: không tra
    assert asyncio.run(rs.check("p_hist", has_history=True)) == ("normal", False)


def test_facebook_refuses_then_bot_answers_as_usual(fb):
    fb.setattr(rs, "_transport", _fb(OLD, status=400))
    assert asyncio.run(rs.check("p_err", has_history=False)) == ("normal", False)
    fb.setattr(settings, "FB_PAGE_ACCESS_TOKEN", "")
    assert asyncio.run(rs.check("p_notoken", has_history=False)) == ("normal", False)


def test_notify_and_off_modes(fb):
    fb.setattr(rs, "_transport", _fb(OLD))
    fb.setattr(settings, "RETURNING_CUSTOMER_MODE", "notify")
    assert asyncio.run(rs.check("p_notify", has_history=False)) == ("normal", True)
    fb.setattr(settings, "RETURNING_CUSTOMER_MODE", "off")
    assert asyncio.run(rs.check("p_off", has_history=False)) == ("normal", False)


def test_release_after_wait_replays_held_messages(fb):
    fb.setattr(rs, "_transport", _fb(OLD))
    asyncio.run(rs.check("p_rel", has_history=False))
    rs.add_pending("p_rel", "Nay có mẫu áo nào mới k e")
    rs.add_pending("p_rel", "80 kg")
    from app.routers import webhook as wh
    seen = []

    async def fake_process(data):
        seen.append(data)
    fb.setattr(wh, "process_webhook_data", fake_process)
    assert asyncio.run(rs.release_due()) == 0  # chưa đủ 15 phút
    rs._state["p_rel"]["since"] -= 16 * 60
    assert asyncio.run(rs.release_due()) == 1
    msg = seen[0]["entry"][0]["messaging"][0]["message"]
    assert "mẫu áo nào mới" in msg["text"] and "80 kg" in msg["text"]
    assert asyncio.run(rs.check("p_rel", has_history=True)) == ("normal", False)  # sau đó bot trả lời bình thường


def test_owner_replied_during_wait_bot_stays_quiet(fb):
    fb.setattr(rs, "_transport", _fb(OLD))
    asyncio.run(rs.check("p_owner", has_history=False))
    rs.add_pending("p_owner", "Nay có mẫu áo nào mới k e")
    from app.services.handover_service import record_human_message
    record_human_message("p_owner")  # kyle nhắn khách trong lúc chờ
    from app.routers import webhook as wh
    called = AsyncMock()
    fb.setattr(wh, "process_webhook_data", called)
    rs._state["p_owner"]["since"] -= 16 * 60
    assert asyncio.run(rs.release_due()) == 0
    called.assert_not_called()


def test_webhook_holds_first_message_and_alerts_owner(fb):
    """Đường webhook thật: khách cũ nhắn "Nay có mẫu áo nào mới k e" -> bot chưa trả lời, Telegram báo khách cũ."""
    fb.setattr(rs, "_transport", _fb(OLD))
    with patch.object(rs, "alert", new_callable=AsyncMock) as alert:
        out = sim.simulate(False, [("Khách cũ Phú Gym 10/12 chờ chủ shop", ["Nay có mẫu áo nào mới k e", "80 kg"])])
    turns = out[0][1]
    assert all(not bots for _, bots, _ in turns), turns  # chưa trả lời trong lúc chờ
    assert alert.await_count == 1 and "mẫu áo nào mới" in alert.await_args.args[2]
    psid = next(k for k in rs._state if k.startswith("sim_"))
    assert rs._state[psid]["texts"] == ["Nay có mẫu áo nào mới k e", "80 kg"]


def test_alert_text_and_buttons(fb, monkeypatch):
    fb.setattr(rs, "_transport", _fb(OLD))
    asyncio.run(rs.check("p_alert", has_history=False))
    sent = {}

    async def fake_send(text, parse_mode="HTML", reply_markup=None, chat_id=None):
        sent.update(text=text, kb=reply_markup)
        return True
    from app.services import telegram_service
    monkeypatch.setattr(telegram_service, "send_telegram_message", fake_send)
    asyncio.run(rs.alert("p_alert", "Phú Gym", "Nay có mẫu áo nào mới k e"))
    assert "KHÁCH CŨ" in sent["text"] and "Phú Gym" in sent["text"] and "360 tin" in sent["text"]
    assert "15 phút" in sent["text"]
    datas = [b.get("callback_data") for row in sent["kb"]["inline_keyboard"] for b in row]
    assert "kc_bot_p_alert" in datas and "pause_user_p_alert" in datas


def test_default_mode_is_notify_bot_answers_and_alerts(fb):
    """Kyle 10/12 chọn "Bot trả lời ngay, báo anh": khách cũ hỏi mẫu mới -> bot trả lời luôn, Telegram báo khách cũ 1 lần."""
    fb.setattr(settings, "RETURNING_CUSTOMER_MODE", "notify")
    fb.setattr(rs, "_transport", _fb(OLD))
    with patch.object(rs, "alert", new_callable=AsyncMock) as alert:
        out = sim.simulate(False, [("Khách cũ Phú Gym 10/12 bot trả lời ngay", ["Nay có mẫu áo nào mới k e", "80 kg",
                                                                                "Bt a hay maecj xl"])])
    r = dict((u, "\n".join(b)) for u, b, _ in out[0][1])
    assert r["Nay có mẫu áo nào mới k e"].startswith("Dạ mẫu mới bên em")
    assert "XL" in r["Bt a hay maecj xl"] and "chật" not in r["Bt a hay maecj xl"]
    assert alert.await_count == 1


def test_config_default_notify():
    from app.config import Settings
    assert Settings.model_fields["RETURNING_CUSTOMER_MODE"].default == "notify"
