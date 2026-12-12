"""
Chat thật 12/12 (khách mua áo B2, số nhà / SĐT đã đổi). kyle: "khách hỏi feedback nó ko hiểu nó bịa chuyện hoài,
sau này khi ko hiểu vấn đề thì nhắn t qua telegram".
- "Sang tuần giao h hành chính giùm mình nha b" + "Tp hcm": ghi chú cho shipper, không ghép vào địa chỉ.
- Địa chỉ kiểu mới "phường đức nhuận": chỉ hỏi thêm tỉnh/thành, không hỏi quận/huyện.
- "Cho mình xin ảnh thực tế": áo bóng rổ thì nói như kyle nhắn tay (mới lên hàng, chưa có feedback, kiểm tra hàng,
  không giống hình cứ hoàn); không gửi lại album; hỏi lần nữa / mẫu khác thì báo chủ shop qua Telegram.
- Khách gửi ảnh + "Đây b", rồi "Ảnh b gửi đó": bot không thấy ảnh nên không đoán, báo chủ shop.
Cả đoạn chat chạy qua webhook thật (scripts/replay_chat_1212.py).
"""
import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services import human_reply as hr

_dir = Path(__file__).resolve().parent.parent / "scripts"
_spec = importlib.util.spec_from_file_location("simulate_customers_1212", _dir / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

CHAT = "K 1212 Khanh An"
FEEDBACK = "K 1212b feedback"
CHATS = [
    (CHAT, ["Xin giá đi b", "Tư vấn mình size cho 1m8 82kg thích mặc thoải mái", "Trắng b",
            "12 phan đăng lưu phường đức nhuận ⏎ 0901234567", "Sang tuần giao h hành chính giùm mình nha b ⏎ Tp hcm",
            "Cho mình xin ảnh thực tế đi b", "[ẢNH] ⏎ Đây b", "Đây b ⏎ Ảnh b gửi đó", "Gửi ảnh thực tế đi b"]),
    (FEEDBACK, ["Giá bao nhiêu", "1m75 70kg", "có feedback không shop", "cho xin ít feedback khách mặc đi"]),
    ("K 1212c mẫu khác", ["Giá bao nhiêu", "1m75 70kg", "lấy mẫu 46", "mẫu 46 có feedback không shop"]),
]


@pytest.fixture(scope="module")
def chats():
    sim.ALERTS.clear()
    sim.AI_TURNS.clear()
    out = {}
    for idx, (title, turns) in enumerate(sim.simulate(False, CHATS), 1):
        out[title] = [(t, "\n".join(r), imgs, sim.ALERTS.get((idx, n), []), (idx, n) in sim.AI_TURNS)
                      for n, (t, r, imgs) in enumerate(turns, 1)]
    return out


def _turn(chats, title, text):
    for t, r, imgs, alerts, ai in chats[title]:
        if t == text:
            return r, imgs, alerts, ai
    raise KeyError(text)


def test_no_automatic_issues_and_no_gpt(chats):
    problems = []
    for title, turns in chats.items():
        prev = ()
        for text, reply, imgs, _alerts, ai in turns:
            assert not ai, f"{title} / {text}: câu này phải do code trả lời, không để GPT đoán"
            for i in sim.find_issues(text, reply.split("\n") if reply else [], imgs, prev):
                problems.append(f"{title} / '{text}': {i}")
            prev = tuple(reply.split("\n"))
    assert not problems, "\n".join(problems)


def test_new_style_ward_only_asks_province(chats):
    reply, _, _, _ = _turn(chats, CHAT, "12 phan đăng lưu phường đức nhuận ⏎ 0901234567")
    assert "tỉnh/thành phố" in reply and "quận/huyện" not in reply


def test_delivery_time_is_a_note_not_address(chats):
    reply, _, _, _ = _turn(chats, CHAT, "Sang tuần giao h hành chính giùm mình nha b ⏎ Tp hcm")
    assert "giao 12 phan đăng lưu phường đức nhuận, Tp hcm, sđt 0901234567" in reply
    assert "Ghi chú cho shipper: Sang tuần giao giờ hành chính." in reply
    assert "giùm mình" not in reply and "?" not in reply


def test_real_photo_request_uses_kyle_words_not_album(chats):
    reply, imgs, alerts, _ = _turn(chats, CHAT, "Cho mình xin ảnh thực tế đi b")
    assert "chưa có feedback" in reply and "kiểm tra hàng" in reply and "cứ hoàn" in reply
    assert imgs == [] and "50 mẫu" not in reply and "em gửi anh" not in reply
    assert "?" not in reply  # đơn đã chốt: không hỏi thêm
    reply, imgs, alerts, _ = _turn(chats, CHAT, "Gửi ảnh thực tế đi b")
    assert "báo chủ shop" in reply and imgs == [] and alerts == ["bot_unsure"]


def test_customer_photo_with_deictic_text_is_not_guessed(chats):
    reply, imgs, alerts, _ = _turn(chats, CHAT, "[ẢNH] ⏎ Đây b")
    assert reply.startswith("Dạ em nhận được ảnh rồi") and "chủ shop" in reply and "không có mẫu" not in reply
    assert "180k" not in reply
    assert "?" not in reply and alerts == ["customer_sent_image"]
    reply, imgs, alerts, _ = _turn(chats, CHAT, "Đây b ⏎ Ảnh b gửi đó")
    assert "báo chủ shop" in reply and imgs == [] and alerts == ["bot_unsure"]


def test_feedback_question_before_order(chats):
    reply, imgs, alerts, _ = _turn(chats, FEEDBACK, "có feedback không shop")
    assert "chưa có feedback" in reply and reply.rstrip().endswith("?") and alerts == []
    reply, imgs, alerts, _ = _turn(chats, FEEDBACK, "cho xin ít feedback khách mặc đi")
    assert "báo chủ shop" in reply and alerts == ["bot_unsure"]
    # mẫu khác áo bóng rổ: shop có thể có ảnh khách, bot không tự nói "chưa có", hỏi chủ shop
    reply, imgs, alerts, _ = _turn(chats, "K 1212c mẫu khác", "mẫu 46 có feedback không shop")
    assert "chủ shop" in reply and "chưa có feedback" not in reply and alerts == ["bot_unsure"]


def test_split_delivery_note_keeps_addresses():
    assert hr.split_delivery_note("12 lê lợi q1 giao giờ hành chính nha") == ("12 lê lợi q1", "giao giờ hành chính")
    assert hr.split_delivery_note("ship sau 5h chiều nha shop") == ("", "ship sau 5h chiều")
    for keep in ("36 Nguyễn Văn Cừ\nP Tân Mai\nBiên Hoà Đồng Nai", "giao P Tân Mai", "tuần sau mình lấy nha",
                 "giao giờ hành chính được không shop"):
        assert hr.split_delivery_note(keep) == (keep, ""), keep


def test_gpt_promising_real_photos_without_images_asks_owner():
    from app.services.llm_service import generate_response
    hist = [{"role": "assistant", "content": "Dạ em nhận được ảnh rồi nha anh, em kiểm tra mẫu này rồi báo anh liền ạ."},
            {"role": "user", "content": "[Khách gửi ảnh mẫu]"}]
    for gpt in ("Dạ em gửi anh ảnh thực tế của áo B2 màu trắng đây ạ.",
                "Dạ bên em không có mẫu này anh ạ, anh xem mẫu khác nha?"):
        ask = AsyncMock(return_value=sim._resp({"role": "assistant", "content": gpt}))
        with patch("httpx.AsyncClient.post", ask):
            res = asyncio.run(generate_response([dict(m) for m in hist], "ủa vậy là sao b, áo kia đẹp hơn mà"))
        assert ask.await_count, "câu này phải hỏi GPT"
        assert res["need_owner"] is True and "chủ shop" in res["reply_text"], res["reply_text"]
        assert not res.get("suggested_images"), res


def test_styling_and_overseas_questions_go_to_owner():
    # GPT thật 12/12 tự nói "áo 46 với quần Q4 phối với nhau rất đẹp", "bên em chỉ giao hàng trong nước"
    for q in ("áo 46 với quần 4 phối với nhau đẹp ko", "hello, do you ship to Singapore?", "có ship nước ngoài không shop"):
        assert hr.answer_policy_question(q.lower()) == hr.OWNER_REPLY, q
    for q in ("giao toàn quốc không shop", "ship ra hà nội mất mấy ngày"):
        assert hr.answer_policy_question(q.lower()) != hr.OWNER_REPLY, q
