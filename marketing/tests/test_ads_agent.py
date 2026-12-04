"""Test bot quảng cáo với Meta + Telegram GIẢ (không gọi mạng thật)."""
import sys
import json
import asyncio
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ads_agent as aa  # noqa: E402
import fanpage_agent as fa  # noqa: E402
from test_fanpage_agent import FakeBot, FakeResp, Obj, _update  # noqa: E402

ADSETS = [
    {"id": "AS1", "name": "bong ro 22-40m", "status": "ACTIVE", "effective_status": "ACTIVE",
     "daily_budget": "150000", "campaign": {"id": "C1", "name": "1410 test ao bong ro"}},
    {"id": "AS2", "name": "gia lai 19-25m", "status": "ACTIVE", "effective_status": "ACTIVE",
     "campaign": {"id": "C2", "name": "c thuy", "daily_budget": "200000"}},  # CBO
    {"id": "AS3", "name": "nhom cu", "status": "PAUSED", "effective_status": "PAUSED",
     "daily_budget": "100000", "campaign": {"id": "C3", "name": "cu"}},  # tắt, không chi -> ẩn
    {"id": "AS4", "name": "da tat hom nay", "status": "PAUSED", "effective_status": "PAUSED",
     "daily_budget": "100000", "campaign": {"id": "C4", "name": "x"}},
]
INSIGHTS = [
    {"adset_id": "AS1", "spend": "240000", "impressions": "8000", "reach": "4000", "frequency": "2.0",
     "ctr": "3.5", "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "15"},
                               {"action_type": "onsite_conversion.purchase", "value": "2"}],
     "action_values": [{"action_type": "onsite_conversion.purchase", "value": "932000"}]},
    {"adset_id": "AS2", "spend": "300000", "frequency": "3.4", "ctr": "2.1",
     "actions": [{"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "8"}]},
    {"adset_id": "AS4", "spend": "50000", "actions": []},
]


@pytest.fixture
def meta(tmp_path, monkeypatch):
    monkeypatch.setattr(aa, "STATE_PATH", tmp_path / "ads.json")
    monkeypatch.setattr(fa, "STATE_PATH", tmp_path / "fp.json")
    monkeypatch.setattr(fa, "FANPAGE_ADMIN_CHAT_ID", "")
    monkeypatch.setattr(aa, "FB_AD_ACCOUNT_ID", "123")
    monkeypatch.setattr(aa, "FB_ADS_ACCESS_TOKEN", "TOK")
    aa._currency_cache.clear()
    aa.pending.clear()
    calls = {"get": [], "post": []}

    def fake_get(url, params=None, timeout=None):
        calls["get"].append((url, params))
        assert params["access_token"] == "TOK"
        if url.endswith("/act_123"):
            return FakeResp({"currency": "VND"})
        if url.endswith("/act_123/adsets"):
            return FakeResp({"data": ADSETS})
        if url.endswith("/act_123/insights"):
            return FakeResp({"data": INSIGHTS})
        raise AssertionError(url)

    def fake_post(url, data=None, timeout=None):
        calls["post"].append((url.rsplit("/", 1)[1], {k: v for k, v in data.items() if k != "access_token"}))
        return FakeResp({"success": True})

    monkeypatch.setattr(aa.requests, "get", fake_get)
    monkeypatch.setattr(aa.requests, "post", fake_post)
    return calls


def test_fetch_report_and_format(meta):
    rows = aa.fetch_report("adset", "last_7d")
    assert [r["id"] for r in rows] == ["AS2", "AS1", "AS4"]  # đang chạy trước, chi nhiều trước; AS3 ẩn
    as1 = next(r for r in rows if r["id"] == "AS1")
    assert as1["chats"] == 15 and as1["buys"] == 2 and as1["cost_per_buy"] == 120000 and as1["roas"] == 3.88
    assert as1["budget"] == 150000 and as1["budget_owner"] == "AS1"
    as2 = next(r for r in rows if r["id"] == "AS2")
    assert as2["budget_owner"] == "C2" and as2["budget_owner_level"] == "campaign"
    text = aa.format_report(rows, "adset", "7 ngày qua", "last_7d")
    assert "Chi 590k · 23 tin nhắn · 2 đơn" in text
    assert "✅ Chi phí/đơn 120k dưới mốc hoà vốn 165k" in text
    assert "⚠️ Đã chi 300k chưa có đơn nào" in text
    assert "38k/tin nhắn, đắt hơn mốc 30k" in text
    assert "Tần suất 3.4" in text
    assert "(cả chiến dịch)" in text
    ins_call = [p for u, p in meta["get"] if u.endswith("/insights")][0]
    assert ins_call["level"] == "adset" and ins_call["date_preset"] == "last_7d"


def test_parse_money_and_limits():
    assert aa.parse_money("150k") == 150000
    assert aa.parse_money("1tr") == 1_000_000
    assert aa.parse_money("200.000") == 200000
    with pytest.raises(ValueError):
        aa.parse_money("abc")
    with pytest.raises(ValueError):
        aa.check_budget(10_000_000)
    with pytest.raises(ValueError):
        aa.check_budget(5000)


def test_telegram_report_then_pause_needs_confirm(meta):
    bot = FakeBot()
    asyncio.run(aa._report_cmd("adset")(_update(bot), Obj(bot=bot, args=["7ngay"])))
    report = [s for s in bot.sent if s[0] == "text" and "QUẢNG CÁO 7 NGÀY QUA" in s[1]][0]
    kb = report[2]["reply_markup"].inline_keyboard
    assert kb[0][0].callback_data == "ads_off:1"
    assert kb[2][0].callback_data == "ads_on:3"
    # /tat 1 -> chỉ hỏi xác nhận, chưa gửi Meta
    asyncio.run(aa.cmd_tat(_update(bot), Obj(bot=bot, args=["1"])))
    assert not meta["post"]
    confirm = bot.sent[-1]
    assert "TẮT gia lai 19-25m" in confirm[1]
    ok = confirm[2]["reply_markup"].inline_keyboard[0][0].callback_data
    from telegram.ext import ApplicationHandlerStop
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(aa.on_button(_update(bot, data=ok), Obj(bot=bot)))
    assert meta["post"] == [("AS2", {"status": "PAUSED"})]
    assert "✅ Đã làm" in bot.sent[-1][1]
    assert aa.load_state()["changes"][-1]["id"] == "AS2"


def test_budget_buttons_and_command(meta):
    from telegram.ext import ApplicationHandlerStop
    bot = FakeBot()
    asyncio.run(aa._report_cmd("adset")(_update(bot), Obj(bot=bot, args=[])))
    # +20% nhóm 2 (AS1 150k) -> 180k
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(aa.on_button(_update(bot, data="ads_bud:2:20"), Obj(bot=bot)))
    assert "150k → 180k" in bot.sent[-1][1]
    ok = bot.sent[-1][2]["reply_markup"].inline_keyboard[0][0].callback_data
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(aa.on_button(_update(bot, data=ok), Obj(bot=bot)))
    assert meta["post"][-1] == ("AS1", {"daily_budget": "180000"})
    # nhóm 1 dùng ngân sách chiến dịch -> sửa C2
    asyncio.run(aa.cmd_ngansach(_update(bot), Obj(bot=bot, args=["1", "250k"])))
    assert "ngân sách cả chiến dịch" in bot.sent[-1][1]
    no = bot.sent[-1][2]["reply_markup"].inline_keyboard[0][1].callback_data
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(aa.on_button(_update(bot, data=no), Obj(bot=bot)))
    assert len(meta["post"]) == 1  # huỷ thì không gửi
    # quá mức tối đa
    asyncio.run(aa.cmd_ngansach(_update(bot), Obj(bot=bot, args=["1", "5tr"])))
    assert "Vượt mức tối đa" in bot.sent[-1][1]


def test_stranger_cannot_change(meta):
    from telegram.ext import ApplicationHandlerStop
    bot = FakeBot()
    asyncio.run(aa._report_cmd("adset")(_update(bot), Obj(bot=bot, args=[])))  # chủ = chat 42
    asyncio.run(aa.cmd_tat(_update(bot), Obj(bot=bot, args=["1"])))
    ok = bot.sent[-1][2]["reply_markup"].inline_keyboard[0][0].callback_data
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(aa.on_button(_update(bot, chat_id=999, data=ok), Obj(bot=bot)))
    assert not meta["post"]


def test_meta_permission_error(meta, monkeypatch):
    monkeypatch.setattr(aa.requests, "post", lambda url, data=None, timeout=None: FakeResp(
        {"error": {"message": "(#200) Requires ads_management permission", "code": 200}}, 403))
    with pytest.raises(aa.MetaError) as e:
        aa.apply_change({"kind": "status", "id": "AS1", "name": "x", "value": "PAUSED"})
    assert "ads_management" in str(e.value)


def test_scheduled_report(meta):
    bot = FakeBot()
    asyncio.run(aa.cmd_qc_tudong(_update(bot), Obj(bot=bot, args=["21:30"])))
    st = aa.load_state()
    assert st["auto"]["times"] == ["21:30"] and st["auto"]["chat_id"] == 42
    assert fa.due_slots(st["auto"], datetime(2026, 12, 5, 21, 31)) == ["21:30"]


def test_register_with_fanpage():
    from telegram.ext import ApplicationBuilder
    app = ApplicationBuilder().token("1:TEST").build()
    fa.register(app)
    aa.register(app)
    cmds = {c for h in app.handlers[-1] for c in getattr(h, "commands", [])}
    assert {"baiviet", "qc", "qc_mau", "tat", "bat", "ngansach", "qc_tudong"} <= cmds
