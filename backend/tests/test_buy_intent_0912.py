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


def test_gift_question_says_yes_and_asks_wearer():
    # RC 09/12: "mình mua tặng sinh nhật bạn được không" -> bot báo bảng giảm giá combo (hiểu "tặng" là khuyến mãi)
    assert hr.is_buy_intent("mình mua tặng sinh nhật bạn được không") and hr.buys_for_other("mua làm quà được ko shop")
    assert "discount" not in hr.faq_topics("mình mua tặng sinh nhật bạn được không")
    assert "discount" in hr.faq_topics("có tặng gì không shop")
    reply, imgs = _turns("Quà sinh nhật [09/12]", ["mình mua tặng sinh nhật bạn được không"])[0]
    assert reply.startswith("Dạ được anh") and "người mặc" in reply and imgs == B_FIRST
    assert "combo" not in reply and not sim.AI_TURNS


def test_printed_model_question_is_not_custom_print():
    # RC 09/12: "shop có mẫu nào in chữ to không" -> "báo chủ shop tư vấn in theo yêu cầu" (sai: khách hỏi mẫu có sẵn)
    assert hr.special_reply("shop có mẫu nào in chữ to không") is None
    assert hr.special_reply("shop có in tên theo yêu cầu không") is not None
    assert hr.special_reply("in logo team được không") is not None


def test_gpt_order_claim_removed_when_order_not_placed():
    # simulate K1 "Ko e": GPT "Giờ em chốt đơn cho anh nha" khi chưa có size
    out = hr.drop_fake_order_claim("Dạ đơn hàng sẽ giao trong 1-4 ngày ạ. Giờ em chốt đơn cho anh nha, "
                                   "cho em xin cao nặng của người mặc để em chọn size cho chuẩn ạ?")
    assert "chốt đơn" not in out and out.endswith("Cho em xin cao nặng của người mặc để em chọn size cho chuẩn ạ?")
    out = hr.drop_fake_order_claim("Dạ giao 1-4 ngày anh nha. Em chốt đơn với áo 1, 2, 3 và quần Q2, Q6 nha. "
                                   "Anh cho em xin cao nặng để em chọn size nha?")
    assert "Q2" not in out and out.endswith("Anh cho em xin cao nặng để em chọn size nha?")
    assert hr.drop_fake_order_claim("Dạ em chốt đơn cho anh nha.") == ""

    # RC 09/12 lần 3: câu trả lời chính không được mất theo
    keep = "Dạ em giao hàng tận nơi, anh nhận hàng rồi mới trả tiền nha, anh gửi em sđt địa chỉ để em lên đơn luôn ạ?"
    assert not hr.has_fake_order_claim(keep) and hr.drop_fake_order_claim(keep) == keep
    keep2 = "Dạ em giao tận nơi nha. Anh gửi em sđt để em chốt đơn nha?"
    assert not hr.has_fake_order_claim(keep2)
    out = hr.drop_fake_order_claim("Dạ em giao tận nơi, nhận hàng rồi trả tiền nha. Em chốt đơn cho anh luôn nha.")
    assert out == "Dạ em giao tận nơi, nhận hàng rồi trả tiền nha."


def test_gpt_old_address_removed_when_customer_never_sent_one(monkeypatch):
    # 04/12 K1, GPT thật 09/12 (2 lần): "Anh có muốn giao về địa chỉ cũ không ạ?" khi khách chưa gửi địa chỉ nào
    import app.services.llm_service as llm

    async def fake_llm(*a, **k):
        return {"reply_text": "Dạ thông tin giao hàng là địa chỉ và số điện thoại nhận hàng của anh ạ. "
                              "Anh có muốn giao về địa chỉ cũ không ạ?",
                "tool_calls_made": [], "order_ok": False, "order_args": None, "suggested_images": [], "busy": False}

    monkeypatch.setattr(llm, "_ask_llm", fake_llm)
    # ("Thông tin giao hàng là gì e" giờ do code trả lời, nên dùng câu khác rơi xuống GPT)
    out = sim.simulate(False, [("Địa chỉ cũ [09/12]", ["người nhận khác người đặt được không e"])])
    reply = "\n".join(out[0][1][0][1])
    assert "cũ" not in reply and "địa chỉ và số điện thoại nhận hàng" in reply
    assert reply.rstrip().endswith("?")
