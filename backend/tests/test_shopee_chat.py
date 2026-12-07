"""
Chat Shopee qua hộp thư Pancake (kyle 07/12: "a muốn e kết nối với shopee để trả lời khách bên đó luôn").
Pancake giả (httpx.MockTransport): không gọi pages.fm, OpenAI, Telegram thật.
"""
import asyncio
import json
import time
from datetime import datetime, timezone
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.config import settings
from app.services import pancake_chat_service as pc
from app.services import shopee_reply as sr

PAGE = "spo_123456"


def _iso(ago_s: float) -> str:
    return datetime.fromtimestamp(time.time() - ago_s, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")


# ---------------------------------------------------------------- câu trả lời cho khách Shopee
def _reply(text, history=None, gpt=""):
    with patch.object(sr, "_ask_gpt", new=AsyncMock(return_value=gpt)):
        return asyncio.run(sr.shopee_reply(text, history or []))


@pytest.mark.parametrize("text,want", [
    ("1m75 70kg", "size M"),
    ("170 65", "size M"),
    ("m82 95kg", "size XL"),
    ("Shop ơi", "cao nặng"),
    ("vải gì vậy shop", "cotton 100%"),
    ("áo dài bao nhiêu", "70cm"),
    ("còn size L không", "còn đủ size"),
])
def test_common_questions_answered_by_code(text, want):
    res = _reply(text)
    assert want in res["reply"] and res["by"] == "code", res
    assert res["reply"].rstrip().endswith("?")


def test_over_105kg_has_no_size():
    res = _reply("1m80 110kg")
    assert "chật" in res["reply"] and "size XL là vừa" not in res["reply"]


def test_shopee_rules_no_phone_address_facebook_or_price():
    texts = ["giá bao nhiêu shop", "ship mấy ngày", "có cod không", "có freeship không", "đổi size được không",
             "1m70 65kg", "mua 2 cái có giảm không", "Shop ơi"]
    for t in texts:
        r = _reply(t)["reply"].lower()
        for bad in ("sđt", "địa chỉ", "facebook", "zalo", "150k", "30k", "300k", "400k", "130k", "lên đơn"):
            assert bad not in r, (t, bad, r)


def test_size_uses_height_from_earlier_message():
    res = _reply("nặng 80kg", history=[{"role": "user", "content": "mình cao 1m80"},
                                        {"role": "assistant", "content": sr.ASK_MEASURE}])
    assert "1m80 80kg" in res["reply"] and "size L" in res["reply"]


def test_bad_gpt_reply_goes_to_owner():
    res = _reply("áo này phối với quần gì đẹp", gpt="Dạ anh inbox fanpage em gửi số 0901234567 nha")
    assert res["reply"] == sr.OWNER_REPLY and res["need_owner"]
    res = _reply("áo này phối với quần gì đẹp", gpt="Dạ áo đen phối quần short xám hoặc đen đều đẹp anh ạ.")
    assert res["by"] == "gpt" and "quần short" in res["reply"] and res["reply"].rstrip().endswith("?")
    res = _reply("áo này phối với quần gì đẹp", gpt="Dạ áo này 149k thôi anh")
    assert res["reply"] == sr.OWNER_REPLY  # GPT tự nói giá: không gửi


def test_owner_questions_flagged():
    for t in ("áo có bị phai màu không", "đơn của mình sao chưa giao"):
        assert _reply(t)["need_owner"], t


# ---------------------------------------------------------------- Pancake giả
class FakePancake:
    def __init__(self):
        self.messages = {}      # conv_id -> [msg]
        self.convs = []
        self.sent = []

    def add_conv(self, cid, msgs):
        self.convs.append({"id": cid, "type": "INBOX", "page_id": PAGE, "customer_id": f"cus_{cid}",
                           "customers": [{"id": f"cus_{cid}", "name": f"Khách {cid}"}]})
        self.messages[cid] = msgs

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        assert request.url.host == "pages.fm"
        if path == "/api/v1/pages":
            return httpx.Response(200, json={"pages": [{"id": "1234567890", "name": "FITMAN FB"},
                                                       {"id": PAGE, "name": "FITMAN Shopee", "platform": "shopee"}]})
        if path.endswith("/generate_page_access_token"):
            return httpx.Response(200, json={"success": True, "page_access_token": "pat_test"})
        if path == f"/api/public_api/v2/pages/{PAGE}/conversations":
            assert request.url.params["page_access_token"] == "pat_test"
            return httpx.Response(200, json={"success": True, "conversations": self.convs})
        if path.startswith(f"/api/public_api/v1/pages/{PAGE}/conversations/") and path.endswith("/messages"):
            cid = path.split("/")[-2]
            return httpx.Response(200, json={"success": True, "messages": self.messages[cid]})
        if request.method == "POST" and path.startswith(f"/api/v1/pages/{PAGE}/conversations/"):
            cid = path.split("/")[-2]
            body = json.loads(request.content)
            assert body["action"] == "reply_inbox" and request.url.params["access_token"] == "user_tok"
            mid = f"bot_{len(self.sent)}"
            self.sent.append((cid, body["message"]))
            self.messages[cid].append({"id": mid, "from": {"id": PAGE, "name": "FITMAN"}, "message": body["message"],
                                       "inserted_at": _iso(0)})
            return httpx.Response(200, json={"success": True, "id": mid})
        return httpx.Response(404, json={"success": False})


def _cus(cid, mid, text, ago):
    return {"id": mid, "from": {"id": f"cus_{cid}", "name": f"Khách {cid}"}, "message": text, "inserted_at": _iso(ago)}


@pytest.fixture
def fake(tmp_path):
    fp = FakePancake()
    pc._page_tokens.clear()
    pc._state.update({"convs": {}, "sent_ids": []})
    with patch.object(settings, "PANCAKE_CHAT_TOKEN", "user_tok"), \
            patch.object(settings, "PANCAKE_CHAT_PAGE_IDS", ""), \
            patch.object(settings, "MESSAGE_GATHER_SECONDS", 6.0), \
            patch.object(sr, "_ask_gpt", new=AsyncMock(return_value="")), \
            patch("app.services.telegram_service.send_telegram_message", new=AsyncMock(return_value=True)) as tg:
        fp.tg = tg
        yield fp


def _poll(fp):
    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fp.handler)) as c:
            return await pc.poll_once(c)
    return asyncio.run(run())


def test_customer_message_gets_one_reply(fake):
    fake.add_conv("c1", [_cus("c1", "m1", "Shop ơi", 40), _cus("c1", "m2", "1m75 70kg mặc size gì", 30)])
    assert _poll(fake) == 1
    cid, text = fake.sent[0]
    assert cid == "c1" and "1m75 70kg" in text and "size M" in text  # 2 tin gộp thành 1 lần trả lời
    assert _poll(fake) == 0 and len(fake.sent) == 1                  # không trả lời lại


def test_only_shopee_page_is_used(fake):
    assert asyncio.run(_ids(fake)) == [PAGE]


async def _ids(fp):
    async with httpx.AsyncClient(transport=httpx.MockTransport(fp.handler)) as c:
        return await pc.shopee_page_ids(c)


def test_waits_while_customer_is_typing(fake):
    fake.add_conv("c2", [_cus("c2", "m1", "cho hỏi", 2)])
    assert _poll(fake) == 0 and not fake.sent


def test_old_messages_not_answered_when_bot_starts(fake):
    fake.add_conv("c3", [_cus("c3", "m1", "còn hàng không", 3600)])
    assert _poll(fake) == 0 and not fake.sent
    fake.messages["c3"].append(_cus("c3", "m2", "1m70 65kg", 20))
    assert _poll(fake) == 1 and "size M" in fake.sent[-1][1]


def test_staff_reply_pauses_bot(fake):
    fake.add_conv("c4", [_cus("c4", "m1", "Shop ơi", 300),
                         {"id": "s1", "from": {"id": PAGE}, "message": "Dạ shop nghe ạ", "inserted_at": _iso(200)}])
    assert _poll(fake) == 0
    fake.messages["c4"].append(_cus("c4", "m2", "1m70 65kg", 20))
    assert _poll(fake) == 0 and not fake.sent  # nhân viên đang chat: bot im


def test_owner_question_alerts_telegram(fake):
    fake.add_conv("c5", [_cus("c5", "m1", "áo có bị phai màu không shop", 20)])
    assert _poll(fake) == 1
    assert fake.sent[0][1] == sr.OWNER_REPLY and fake.tg.await_count == 1
    assert "SHOPEE" in fake.tg.await_args.args[0]


def test_disabled_by_default():
    assert settings.SHOPEE_CHAT_ENABLED is False
    with patch.object(settings, "SHOPEE_CHAT_ENABLED", False):
        asyncio.run(pc.poll_loop())  # tắt thì thoát ngay, không gọi Pancake
