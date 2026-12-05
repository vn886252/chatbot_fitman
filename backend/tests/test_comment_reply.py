"""Bình luận trên bài / quảng cáo: bot tự trả lời công khai + nhắn riêng, ẩn SĐT, báo Telegram. Facebook giả."""
import asyncio
import json

import pytest

from app.config import settings
from app.services import comment_service as cs

PAGE = "133003717437791"
POST = f"{PAGE}_1523986613084734"


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.text = data, status, json.dumps(data)

    def json(self):
        return self._d


@pytest.fixture
def fb(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setattr(settings, "FB_PAGE_ACCESS_TOKEN", "PAGE_TOK")
    monkeypatch.setattr(settings, "COMMENT_AUTO_REPLY", True)
    monkeypatch.setattr(settings, "COMMENT_PUBLIC_REPLY", True)
    monkeypatch.setattr(settings, "COMMENT_HIDE_PHONE", True)
    monkeypatch.setattr(settings, "COMMENT_REPLY_DELAY_MIN", 0.0)
    monkeypatch.setattr(settings, "COMMENT_REPLY_DELAY_MAX", 0.0)
    calls = {"fb": [], "tg": []}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, params=None, json=None, data=None):
            path = url.split("/v", 1)[1].split("/", 1)[1]
            calls["fb"].append({"path": path, "json": json, "data": data, "token": params["access_token"]})
            if path.endswith("/messages"):
                return FakeResp({"recipient_id": "PSID_1", "message_id": "m_1"})
            return FakeResp({"success": True, "id": "c_reply"})

    monkeypatch.setattr(cs.httpx, "AsyncClient", FakeClient)

    async def fake_tg(text, *a, **k):
        calls["tg"].append(text)
        return True

    import app.services.telegram_service as ts
    monkeypatch.setattr(ts, "send_telegram_message", fake_tg)
    return calls


def _val(msg, cid="111_222", sender="9001", parent=None, verb="add", item="comment"):
    return {"item": item, "verb": verb, "comment_id": cid, "post_id": POST, "parent_id": parent or POST,
            "from": {"id": sender, "name": "Khách A"}, "message": msg, "created_time": 1764900000}


def run(v):
    return asyncio.run(cs.handle_feed_change(PAGE, v))


def test_price_question_gets_public_and_private_reply(fb):
    assert run(_val("giá sao shop ơi")) == "ask"
    paths = [c["path"] for c in fb["fb"]]
    assert paths == ["111_222/comments", f"{PAGE}/messages"]
    assert fb["fb"][0]["data"]["message"] in cs.PUBLIC_REPLIES
    pm = fb["fb"][1]["json"]
    assert pm["recipient"] == {"comment_id": "111_222"}
    assert "150k + 30k ship" in pm["message"]["text"] and pm["message"]["text"].rstrip().endswith("?")
    assert all(c["token"] == "PAGE_TOK" for c in fb["fb"])
    # Tin nhắn riêng được ghi là bot gửi -> echo quay về KHÔNG làm dừng bot
    from app.services.handover_service import is_bot_sent, is_recent_bot_outgoing
    assert is_bot_sent("m_1") and is_recent_bot_outgoing("PSID_1", pm["message"]["text"])
    # Hồ sơ khách ghi nguồn bình luận
    from app.services.customer_service import get_customer_profile
    prof = get_customer_profile("PSID_1")
    assert prof["source"] == "binh_luan" and prof["post_id"] == POST
    assert "Bình luận mới" in fb["tg"][-1] and "đã nhắn riêng" in fb["tg"][-1]


def test_same_comment_twice_is_ignored(fb):
    run(_val("ib"))
    n = len(fb["fb"])
    assert run(_val("ib")) == "skip:duplicate"
    assert len(fb["fb"]) == n


def test_public_reply_once_per_customer_per_post(fb):
    run(_val("ib", cid="111_1"))
    run(_val("còn màu trắng ko", cid="111_2"))
    pub = [c for c in fb["fb"] if c["path"].endswith("/comments")]
    priv = [c for c in fb["fb"] if c["path"].endswith("/messages")]
    assert len(pub) == 1 and len(priv) == 2


def test_phone_comment_is_hidden_and_alerted(fb):
    assert run(_val("lấy 1 áo đen size L 0901.234.567")) == "phone"
    paths = [c["path"] for c in fb["fb"]]
    assert paths[0] == "111_222" and fb["fb"][0]["data"] == {"is_hidden": "true"}
    assert "111_222/comments" in paths and f"{PAGE}/messages" in paths
    priv = [c for c in fb["fb"] if c["path"].endswith("/messages")][0]
    assert "địa chỉ" in priv["json"]["message"]["text"]
    assert "SĐT" in fb["tg"][-1] and "đã ẩn bình luận" in fb["tg"][-1]


def test_negative_only_alerts_owner(fb):
    assert run(_val("hàng dỏm, lừa đảo")) == "negative"
    assert fb["fb"] == []
    assert "cần anh xử lý" in fb["tg"][-1]


@pytest.mark.parametrize("msg", ["Minh Tuấn", "Trang Nguyễn", "Hùng ơi xem nè"])
def test_friend_tags_are_ignored(fb, msg):
    assert run(_val(msg)) == "tag"
    assert fb["fb"] == [] and fb["tg"] == []


@pytest.mark.parametrize("value,expect", [
    (dict(sender=PAGE), "skip:page_itself"),
    (dict(parent="111_999"), "skip:thread_reply"),
    (dict(verb="edited"), "skip:not_new_comment"),
    (dict(item="reaction"), "skip:not_new_comment"),
])
def test_skips(fb, value, expect):
    assert run(_val("giá?", **value)) == expect
    assert fb["fb"] == []


def test_kill_switch(fb, monkeypatch):
    monkeypatch.setattr(settings, "COMMENT_AUTO_REPLY", False)
    assert run(_val("giá?")) == "skip:off"
    assert fb["fb"] == []


def test_private_only_mode(fb, monkeypatch):
    monkeypatch.setattr(settings, "COMMENT_PUBLIC_REPLY", False)
    run(_val("size L còn ko"))
    assert [c["path"] for c in fb["fb"]] == [f"{PAGE}/messages"]


def test_private_reply_fails_gracefully(fb, monkeypatch):
    """Meta's 'Bình luận để nhắn tin' đã nhắn trước -> Facebook từ chối nhắn riêng lần 2: không lỗi, vẫn báo Telegram."""
    orig = cs._post

    async def failing(path, **kw):
        if path.endswith("/messages"):
            raise RuntimeError("(#10900) Activity already replied to")
        return await orig(path, **kw)
    monkeypatch.setattr(cs, "_post", failing)
    assert run(_val("ib")) == "ask"
    assert "nhắn riêng KHÔNG được" in fb["tg"][-1]


def test_webhook_routes_feed_changes(fb, monkeypatch):
    """Webhook nhận entry.changes field=feed -> chạy xử lý bình luận, không đụng tới luồng Messenger."""
    from app.routers import webhook
    seen = []

    async def fake_handle(page_id, value):
        seen.append((page_id, value["message"]))
        return "ask"
    monkeypatch.setattr(cs, "handle_feed_change", fake_handle)

    async def go():
        await webhook.process_webhook_data({"object": "page", "entry": [
            {"id": PAGE, "time": 1, "changes": [{"field": "feed", "value": _val("giá bn")}]}]})
        await asyncio.gather(*list(webhook._comment_tasks))
    asyncio.run(go())
    assert seen == [(PAGE, "giá bn")]
