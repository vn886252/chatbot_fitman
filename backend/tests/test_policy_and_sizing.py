import pytest

from app.config import settings
import sys
import os

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.tools.business_rules import tinh_size
from app.prompts.system_prompt import get_system_prompt

def test_system_prompt_policies():
    prompt = get_system_prompt()
    # Kiểm tra hàng và đổi size tận nhà
    assert "ĐƯỢC KIỂM TRA HÀNG TRƯỚC KHI NHẬN" in prompt or "kiểm tra hàng" in prompt.lower()
    assert "ĐỔI TẬN NHÀ" in prompt or "đổi tận nhà" in prompt.lower()
    # Không cho mặc thử tại shop / không ghé shop
    assert "KHÔNG BAO GIỜ nói \"ghé shop thử đồ\"" in prompt

def test_system_prompt_size_rules():
    prompt = get_system_prompt()
    assert "S, M, L, XL" in prompt
    assert "55kg - 105kg" in prompt
    assert "KHÔNG có 2XL" in prompt  # kyle 05/12: 2XL rất ít hàng, coi như không có
    assert "XL" in prompt and "Dạ có ạ" in prompt

def test_tinh_size_100kg_xl():
    res = tinh_size(100, None, "áo")
    assert res["size"] == "Áo XL"
    assert "100" in res["ly_do"]

def test_system_prompt_availability_rule():
    prompt = get_system_prompt()
    assert "LUÔN CÒN HÀNG" in prompt
    assert "KHÔNG gọi tim_anh_san_pham" in prompt

B_FIRST_NAMES = ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]


def test_system_prompt_initial_two_models_rule():
    prompt = get_system_prompt()
    assert 'tim_anh_san_pham("mẫu mới")' in prompt
    assert "còn mẫu nào nữa" in prompt


def test_system_prompt_is_short_and_demands_brevity():
    """Prompt phải ngắn và nhắc luật nhắn ngắn ở đầu và cuối."""
    prompt = get_system_prompt()
    assert len(prompt) < 6000
    assert "TỐI ĐA 2 câu" in prompt
    assert prompt.strip().splitlines()[-1].startswith("NHẮC LẠI") or "NHẮC LẠI" in prompt[-600:]


def test_enforce_brevity_trims_long_reply():
    from app.services.llm_service import enforce_brevity
    long_reply = (
        "Dạ áo bên em là cotton 100% 260GSM ạ. Form oversize rộng rãi tôn dáng. "
        "Vải thấm hút mồ hôi cực tốt. Mặc đi tập hay đi chơi đều đẹp! "
        "Anh cho em xin chiều cao cân nặng để chọn size nha?"
    )
    out = enforce_brevity(long_reply)
    assert out == "Dạ áo bên em là cotton 100% 260GSM ạ. Anh cho em xin chiều cao cân nặng để chọn size nha?"


def test_enforce_brevity_keeps_order_summary_and_price_list():
    from app.services.llm_service import enforce_brevity
    order = "Dạ em chốt đơn:\n1 áo 46 (L), 1 quần Q1 (L)\nTổng *300k* freeship. Em cảm ơn anh! 💪"
    assert enforce_brevity(order) == order
    price = "Dạ áo quần đồng giá ạ:\n1 món 180k (gồm ship)\n2 món 300k freeship\n3 món 400k freeship"
    assert enforce_brevity(price) == price


@pytest.mark.asyncio
async def test_price_quote_split():
    from app.services.llm_service import generate_response
    from unittest.mock import patch, MagicMock
    
    mock_llm_response = {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": (
                    "Dạ bên em đồng giá cả áo và quần, ưu đãi theo combo nha anh:\n"
                    "1 món: 180k (ship 30k)\n"
                    "2 món: 300k freeship\n"
                    "3 món: 400k freeship\n"
                    "Từ món thứ 4 trở đi chỉ 130k/món thôi ạ! 🔥\n\n"
                    "Anh có muốn chọn mẫu nào không ạ?"
                )
            }
        }]
    }
    with patch("httpx.AsyncClient.post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_llm_response
        mock_post.return_value = mock_resp
        # Khách mới (từ quảng cáo áo bóng rổ) hỏi giá: báo đủ bậc giá (mỗi bậc 1 dòng) + ảnh B1 B2 + 2 ảnh mẫu mới
        # + hỏi cao nặng (kyle 06/12: tin đầu phải có ảnh)
        res = await generate_response([], "áo này giá sao shop")
        assert "150k + 30k ship" in res["reply_text"] and "180k" not in res["reply_text"]
        # tin đầu gọn 4 dòng, mỗi dòng 1 bậc (kyle 09/12 chọn "Sửa bot rồi bật lại QC": tin đầu gọn)
        from app.services import human_reply as hr
        assert res["reply_text"] == hr.PRICE_FIRST and len(res["reply_text"].split("\n")) == 4
        assert "\n3 áo 400k freeship\n" in res["reply_text"] and "Từ áo thứ 4 chỉ thêm 130k/áo" in res["reply_text"]
        assert "Anh có muốn chọn mẫu nào không ạ?" not in res["reply_text"]
        assert [i.rsplit("/", 1)[-1] for i in res["suggested_images"]] == B_FIRST_NAMES
        assert "cao nặng" in res["follow_up_text"] and res["follow_up_text"].endswith("?")
        # Kiểu tin đầu "đủ": bảng giá + ảnh đen B1, trắng B2 + 2 ảnh mẫu mới
        with patch.object(settings, "AD_FIRST_REPLY_SHORT", False):
            res = await generate_response([], "áo này giá sao shop")
        assert "áo bóng rổ" in res["reply_text"] and "130k" in res["reply_text"]
        assert [os.path.basename(x) for x in res["suggested_images"]] == ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]
        # Câu hỏi giá do code trả lời theo bảng giá, không cần hỏi AI
        mock_post.assert_not_called()

        # Khách đã xem mẫu khác (không phải khách quảng cáo bóng rổ): bảng giá chung, giá 1 món nói như quảng cáo
        history = [{"role": "user", "content": "hi"},
                   {"role": "assistant", "content": "Dạ chào anh, em gửi 2 mẫu mới nhất ạ, bên em còn hơn 50 mẫu khác nữa 🔥"}]
        res = await generate_response(history, "áo này giá sao shop")
        assert "đồng giá cả áo và quần" in res["reply_text"]
        assert "1 món: 150k + 30k ship" in res["reply_text"] and "gồm ship" not in res["reply_text"]
        assert res["follow_up_text"].endswith("?")
        mock_post.assert_not_called()


@pytest.mark.asyncio
async def test_ask_model_choice_attaches_images_when_not_sent_yet():
    """Khi bot hỏi khách chọn mẫu mà chưa gửi ảnh lần nào -> PHẢI gửi ảnh."""
    from app.services.llm_service import generate_response
    from unittest.mock import patch, MagicMock

    mock_llm_response = {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": "Dạ, bên em miễn phí vận chuyển cho đơn từ 2 món trở lên, còn 1 món thì ship 30k nhé anh! Anh có muốn xem mẫu để chọn thêm món không ạ? 💪"
            }
        }]
    }
    with patch("httpx.AsyncClient.post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_llm_response
        mock_post.return_value = mock_resp

        res = await generate_response(
            messages=[],
            user_message="Có freeship cho đơn hàng dưới 300k không?",
            sender_id="test_customer_choice_1"
        )
        # Khách quảng cáo áo bóng rổ (chat thật 04/12, Khách 3): không nói "2 mẫu mới nhất"; tin đầu trả lời + ảnh B1 B2
        # + 2 ảnh mẫu mới + xin cao nặng (kyle 06/12)
        assert [i.rsplit("/", 1)[-1] for i in res["suggested_images"]] == B_FIRST_NAMES
        assert "2 mẫu mới nhất" not in res["reply_text"]
        # Câu freeship trả lời theo chính sách cố định, giá nói giống quảng cáo, không theo AI
        assert "150k + 30k ship" in res["reply_text"] and "gồm ship" not in res["reply_text"]
        assert "miễn phí vận chuyển" not in res["reply_text"]
        assert res["follow_up_text"].endswith("?")
        mock_post.assert_not_called()


@pytest.mark.asyncio
async def test_ask_model_choice_does_not_attach_images_when_already_sent():
    """Khi bot đã từng gửi ảnh sản phẩm cho khách -> không gửi lặp lại ảnh."""
    from app.services.llm_service import generate_response
    from unittest.mock import patch, MagicMock

    # Giả lập lịch sử đã có tin nhắn gửi mẫu
    history = [
        {"role": "user", "content": "cho xem mẫu"},
        {"role": "assistant", "content": "Em gửi anh xem 2 mẫu mới nhất bên em nha, anh xem qua ưng mẫu nào nhắn em nhé! 💪"}
    ]
    mock_llm_response = {
        "choices": [{
            "message": {
                "role": "assistant",
                "content": "Dạ áo này chất thun lạnh co giãn 4 chiều anh nha! Anh đã chọn được mẫu nào chưa ạ? 💪"
            }
        }]
    }
    with patch("httpx.AsyncClient.post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_llm_response
        mock_post.return_value = mock_resp

        res = await generate_response(
            messages=history,
            user_message="chất vải gì vậy em",
            sender_id="test_customer_choice_2"
        )
        # Vì đã gửi ảnh trước đó nên không tự động đính kèm thêm ảnh
        assert len(res["suggested_images"]) == 0
        # AI bịa "thun lạnh co giãn 4 chiều" -> code trả lời đúng chất vải thật
        assert "cotton 100%" in res["reply_text"] and "thun lạnh" not in res["reply_text"]
        assert res["reply_text"].rstrip().endswith("?")



def test_enforce_brevity_without_question_keeps_first_sentence():
    from app.services.llm_service import enforce_brevity
    out = enforce_brevity("Dạ vải cotton 260GSM ạ. Mặc rất mát. Form chuẩn đẹp.")
    assert out == "Dạ vải cotton 260GSM ạ."


@pytest.mark.parametrize("llm_text,user_msg", [
    ("Dạ áo bên em là cotton 100% 260GSM thoáng mát ạ! 💪", "vải gì shop"),
    ("Dạ bên em được kiểm tra hàng trước khi thanh toán nha anh.", "có được kiểm tra hàng không"),
    ("Dạ em ghi nhận rồi ạ. Bên em giao toàn quốc nha. Ship 2-3 ngày ạ.", "ok e"),  # "ship bao lâu" giờ trả lời cố định: hỏi lại chủ shop
])
@pytest.mark.asyncio
async def test_every_reply_ends_with_question(llm_text, user_msg):
    """Chủ shop yêu cầu: mọi tin nhắn của bot đều kết thúc bằng câu hỏi tương tác."""
    from app.services.llm_service import generate_response
    from unittest.mock import patch, MagicMock
    mock_llm_response = {"choices": [{"message": {"role": "assistant", "content": llm_text}}]}
    with patch("httpx.AsyncClient.post") as mock_post:
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = mock_llm_response
        mock_post.return_value = mock_resp
        res = await generate_response([], user_msg)
    reply = res["reply_text"].strip()
    # Tin cuối khách đọc (câu hỏi gửi sau ảnh mẫu, nếu có) phải là câu hỏi
    last = (res.get("follow_up_text") or "").strip() or reply
    assert "?" in last.splitlines()[-1]
    # Vẫn ngắn: tối đa 2 dòng / 2 câu
    assert len(reply.splitlines()) <= 2
