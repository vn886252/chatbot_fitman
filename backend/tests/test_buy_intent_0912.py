"""
Phòng Marketing 09/12, đọc 10 chat QC 06-07/12: khách nhắn "mình muốn mua hàng" thì bot (GPT) hỏi "ưng mẫu nào"
mà không gửi ảnh mẫu nào. Giờ code trả lời: chưa gửi ảnh thì gửi ảnh B1, B2 + 2 ảnh mẫu mới rồi hỏi mẫu + cao nặng;
gửi rồi thì hỏi mẫu trong ảnh ở trên; có giỏ rồi thì hỏi bước còn thiếu để lên đơn. Không hỏi GPT.
"""
import importlib.util
from pathlib import Path

import pytest

from app.services import human_reply as hr

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_buy", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

B_FIRST = ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]


@pytest.mark.parametrize("text", [
    "mình muốn mua hàng", "Tôi muốn mua hàng", "e ơi a muốn đặt hàng", "cho mình đặt áo", "muốn mua áo",
    "đặt hàng", "Shop ơi, mình muốn mua hàng", "mình muốn mua cho vợ", "chị muốn mua áo cho chồng", "cho em mua với", "em muốn order", "muốn đặt hàng được không",
])
def test_buy_intent_matches(text):
    assert hr.is_buy_intent(text.lower())


@pytest.mark.parametrize("text", [
    "mua 3 cái bao nhiêu", "đã đặt hàng rồi", "không mua nữa", "mua ở đâu",
    "mua trực tiếp được không", "mua lẻ được không", "muốn mua mẫu 4", "mua áo đen size L",
    "mình đặt hàng rồi mà chưa thấy", "mua 2 cái", "ko mua", "mình muốn tìm hiểu thêm",
])
def test_buy_intent_ignores_other_messages(text):
    assert not hr.is_buy_intent(text.lower())


def _turns(title, msgs):
    sim.AI_TURNS.clear()
    out = sim.simulate(False, [(title, msgs)])
    return [("\n".join(r), imgs) for _, r, imgs in out[0][1]]


@pytest.mark.parametrize("msgs", [
    ["mình muốn mua hàng"],
    ["[QC]⏎mình muốn mua hàng"],
    ["[META]Chào bạn! Bạn cần shop tư vấn gì ạ?", "mình muốn mua hàng"],
    ["e ơi a muốn đặt hàng"],
])
def test_first_buy_message_sends_photos_then_asks(msgs):
    reply, imgs = _turns(f"Muốn mua {' | '.join(msgs)} [09/12]", msgs)[-1]  # tiêu đề khác nhau = khách khác nhau
    assert imgs == B_FIRST
    assert "em gửi anh mẫu áo" in reply
    assert reply.rstrip().endswith("?") and "chiều cao cân nặng" in reply and "đen, trắng" in reply
    assert not sim.AI_TURNS


def test_buy_after_photos_points_to_photos_above():
    turns = _turns("Muốn mua sau ảnh [09/12]", ["Tư vấn size cho mình", "mình muốn mua hàng"])
    reply, imgs = turns[1]
    assert imgs == [] and "trong ảnh em gửi ở trên" in reply and "chiều cao cân nặng" in reply
    # có size rồi thì không xin cao nặng nữa
    turns = _turns("Muốn mua có size [09/12]", ["Giá bao nhiêu?", "1m72 70kg", "mình muốn mua hàng"])
    reply, imgs = turns[2]
    assert imgs == [] and "trong ảnh em gửi ở trên" in reply and "cân nặng" not in reply and "lên đơn" in reply
    assert not sim.AI_TURNS


def test_buy_with_cart_asks_missing_step():
    turns = _turns("Muốn mua có giỏ [09/12]", ["Giá bao nhiêu?", "1m75 72kg", "lấy áo trắng", "mình muốn đặt hàng"])
    reply, imgs = turns[3]
    assert imgs == [] and reply.startswith("Dạ em lên đơn cho anh liền nha.") and "sđt" in reply
    assert not sim.AI_TURNS


def test_ad_model_first_message_also_sends_photos():
    # "[QC] muốn mua mẫu này": trước đây nói "mẫu B1, B2" rồi hỏi cao nặng mà không gửi ảnh
    reply, imgs = _turns("Mẫu này [09/12]", ["[QC]⏎muốn mua mẫu này"])[0]
    assert imgs == B_FIRST and "B1, B2" in reply and reply.rstrip().endswith("?")


def test_buy_for_someone_else_asks_wearer_size():
    # RC 09/12 GPT thật: "chị muốn mua áo cho chồng" -> GPT hỏi "chị ưng mẫu nào" mà không gửi ảnh
    assert hr.is_buy_intent("chị muốn mua áo cho chồng") and hr.buys_for_other("chị muốn mua áo cho chồng")
    reply, imgs = _turns("Mua cho chồng [09/12]", ["chị muốn mua áo cho chồng"])[0]
    assert imgs == B_FIRST and "chị" in reply and "anh" not in reply.replace("anh nhà", "")
    assert "người mặc" in reply and reply.rstrip().endswith("?")
    assert not sim.AI_TURNS


def test_size_answer_skips_pants_when_only_shirt_chosen():
    # RC 09/12: "mẫu 4" rồi "1m70 65kg" -> "mặc áo M, quần M" dù khách không lấy quần
    turns = _turns("Chỉ áo [09/12]", ["mình muốn mua hàng", "mẫu 4", "1m70 65kg"])
    reply, _ = turns[2]
    assert "áo M" in reply and "quần" not in reply


def test_gpt_asking_model_without_photos_gets_photos(monkeypatch):
    # Lưới an toàn: câu lạ rơi xuống GPT, GPT hỏi "ưng mẫu nào" khi khách chưa thấy ảnh -> gửi ảnh, câu hỏi sau ảnh
    import app.services.llm_service as llm

    async def fake_llm(*a, **k):
        return {"reply_text": "Dạ áo mặc đi đám cưới cũng đẹp nha. Anh ưng mẫu nào để em tư vấn size ạ?",
                "tool_calls_made": [], "order_ok": False, "order_args": None, "suggested_images": [], "busy": False}

    monkeypatch.setattr(llm, "_ask_llm", fake_llm)
    sim.AI_TURNS.clear()
    out = sim.simulate(False, [("Đám cưới [09/12]", ["áo này mặc đi đám cưới được không"])])
    _, replies, imgs = out[0][1][0]
    assert imgs == B_FIRST
    assert replies[0] == "Dạ áo mặc đi đám cưới cũng đẹp nha."
    assert replies[-1] == "Anh ưng mẫu nào để em tư vấn size ạ?"
