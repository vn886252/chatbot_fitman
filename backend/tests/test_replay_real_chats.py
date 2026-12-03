"""
Chạy lại NGUYÊN đoạn chat thật kyle test trên Messenger (2026-12-03), từng tin một, qua webhook thật:
lịch sử chat, hồ sơ khách, giỏ hàng được giữ giữa các tin như trên server.
AI giả lập cư xử giống GPT thật trong ảnh chụp: tự gọi tao_don_hang khi khách nói "lấy" (bị chặn vì chưa có SĐT),
tự nói sai tổng tiền, tự hứa gửi ảnh.
"""
import json
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from starlette.testclient import TestClient

from app.main import app

client = TestClient(app)


def _resp(message):
    r = MagicMock()
    r.raise_for_status = MagicMock()
    r.status_code = 200
    r.json.return_value = {"choices": [{"message": message}]}
    return r


class FakeGPT:
    """Trả lời theo tin nhắn cuối của khách, bắt chước đúng các câu sai trong ảnh chụp của kyle."""

    def __init__(self, script):
        self.script = script  # {tin khách: (tool_call hoặc None, câu trả lời)}

    def handler(self):
        async def _post(url, json=None, headers=None, **kw):
            return await self.reply(url, json)
        return _post

    async def reply(self, url, json):
        msgs = json["messages"]
        last_user = [m for m in msgs if m.get("role") == "user"][-1]["content"]
        tool, answer = self.script[last_user]
        already_called = msgs[-1].get("role") == "tool"
        if tool and not already_called and "tools" in json:
            name, args = tool
            return _resp({"role": "assistant", "content": None, "tool_calls": [{
                "id": "call_1", "type": "function",
                "function": {"name": name, "arguments": __import__("json").dumps(args, ensure_ascii=False)}}]})
        return _resp({"role": "assistant", "content": answer})


class Chat:
    def __init__(self, psid):
        self.psid = psid
        self.n = 0

    def send(self, text):
        self.n += 1
        payload = {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [{
            "sender": {"id": self.psid}, "recipient": {"id": "page"}, "timestamp": self.n,
            "message": {"mid": f"{self.psid}_{self.n}", "text": text}}]}]}
        with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as t, \
             patch("app.routers.webhook.send_image_message", new_callable=AsyncMock) as i, \
             patch("app.routers.webhook.send_image_grid", new_callable=AsyncMock) as g, \
             patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách hàng"):
            assert client.post("/webhook", json=payload).status_code == 200
        texts = [c.args[1] for c in t.await_args_list]
        images = [c.args[1] for c in i.await_args_list] + [x for c in g.await_args_list for x in c.args[1]]
        return "\n".join(texts), images


WRONG_ORDER = ("tao_don_hang", {"danh_sach_mon": ["2 áo bóng rổ"], "so_luong": 2, "tong_tien": 400000,
                                "so_dien_thoai": "", "dia_chi": ""})


def test_chat_1_quan_q6_q7_plus_two_basketball_is_four_items_530k():
    gpt = FakeGPT({
        "lấy a thêm q6 q7": (WRONG_ORDER, "Dạ anh chọn quần Q6, quần Q7, 300k freeship ạ."),
        "2 áo bóng rổ nữa e": (WRONG_ORDER, "Dạ anh lấy thêm 2 áo bóng rổ, tổng 400k ạ."),
        "bóng rổ đen trăng": (WRONG_ORDER, "Dạ anh lấy 2 áo bóng rổ màu đen và trắng, tổng là 400k freeship ạ. "
                                           "Anh cho em xin SĐT và địa chỉ cụ thể để chốt đơn nha?"),
    })
    chat = Chat("replay_chat_1")
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=gpt.handler()):
        r1, img1 = chat.send("lấy a thêm q6 q7")
        assert "quần Q6, quần Q7" in r1 and "300k" in r1 and img1 == []

        r2, img2 = chat.send("2 áo bóng rổ nữa e")
        # Chỉ có 2 mẫu bóng rổ (B1 đen, B2 trắng) -> lấy cả 2, cộng với 2 quần đã chọn
        assert "áo B1, áo B2, quần Q6, quần Q7 = 4 món" in r2 and "530k" in r2, r2
        assert img2 == []

        r3, img3 = chat.send("bóng rổ đen trăng")
        assert "4 món" in r3 and "530k" in r3 and "400k" not in r3, r3
        assert r3.rstrip().endswith("?")


def test_chat_2_size_then_basketball_and_asks_for_shorts_then_complains_no_photos():
    gpt = FakeGPT({
        "a m6 80kg": (None, "Dạ anh chọn áo M6, 180k ạ."),
        "lấy a bóng rổ trắng đen đi e, có quần ko e": (
            ("tim_anh_san_pham", {"ma_san_pham_hoac_tu_khoa": "bóng rổ"}),
            "Dạ em gửi anh mẫu áo bóng rổ trắng đen và quần đi kèm ạ, anh ưng mẫu nào?"),
        "k thấy hình e": (None, "Dạ em gửi anh 2 mẫu mới nhất ạ, anh ưng mẫu nào?"),
    })
    chat = Chat("replay_chat_2")
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=gpt.handler()):
        r1, img1 = chat.send("a m6 80kg")
        assert "M6" not in r1 and "1m60" in r1 and "80kg" in r1, r1

        r2, img2 = chat.send("lấy a bóng rổ trắng đen đi e, có quần ko e")
        assert "áo B2, áo B1" in r2 and "300k" in r2, r2
        # Khách hỏi có quần không -> bot nói gửi ảnh quần và PHẢI gửi ảnh quần thật
        assert "quần" in r2 and len(img2) >= 1, (r2, img2)
        assert all("nhom_3" in x or "nhom_5" in x for x in img2), img2

        r3, img3 = chat.send("k thấy hình e")
        # Gửi lại đúng ảnh lần trước, không lặp câu
        assert img3 == img2, img3
        assert r3.count("Em gửi") + r3.count("em gửi") == 1, r3


def test_bot_never_says_it_sends_photos_without_sending_them():
    gpt = FakeGPT({
        "áo chất gì vậy": (None, "Dạ áo cotton 260GSM ạ, em gửi anh xem thêm mẫu nha?"),
        "ok": (None, "Dạ em gửi anh mẫu mới ạ, anh ưng mẫu nào?"),
    })
    chat = Chat("replay_chat_3")
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=gpt.handler()):
        for msg in ["áo chất gì vậy", "ok"]:
            r, imgs = chat.send(msg)
            if "gửi anh" in r.lower():
                assert imgs, f"Bot nói gửi ảnh mà không gửi: {r}"
