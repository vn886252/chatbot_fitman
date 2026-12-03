"""
Lỗi kyle báo 2026-12-03:
- Khách nhắn "mẫu 1 mẫu 6 quần mẫu 4" (3 món) mà bot báo 6 món, 790k.
- Tin nào bot cũng gửi kèm ảnh.
"""
import os
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.tools.business_rules import phan_tich_ma_chon, mo_ta_ma_chon


def _llm(content):
    r = MagicMock()
    r.raise_for_status = MagicMock()
    r.json.return_value = {"choices": [{"message": {"role": "assistant", "content": content}}]}
    return r


ALREADY_SENT = [
    {"role": "user", "content": "shop ơi cho xem mẫu"},
    {"role": "assistant", "content": "Dạ em gửi anh 2 mẫu mới nhất, anh ưng mẫu nào ạ?"},
]


@pytest.mark.parametrize("text,ao,quan", [
    ("mẫu 1 mẫu 6 quần mẫu 4", ["1", "6"], ["Q4"]),
    ("mẫu 1 6 quần 4", ["1", "6"], ["Q4"]),
    ("lấy áo 30 31 quần 124", ["30", "31"], ["Q1", "Q2", "Q4"]),
    ("áo W1, B2 và q6", ["W1", "B2"], ["Q6"]),
    ("nặng 70kg cao 1m70", [], []),
    ("lấy 2 áo", [], []),
])
def test_parse_selected_codes(text, ao, quan):
    chon = phan_tich_ma_chon(text)
    assert chon["ao"] == ao
    assert chon["quan"] == quan
    assert chon["so_luong"] == len(ao) + len(quan)


def test_describe_codes():
    assert mo_ta_ma_chon(phan_tich_ma_chon("mẫu 1 mẫu 6 quần mẫu 4")) == "áo 1, áo 6, quần Q4"


@pytest.mark.asyncio
async def test_kyle_case_three_items_not_six_and_no_images():
    from app.services.llm_service import generate_response
    wrong = ("Dạ anh đã chọn:\n- 6 món: 3 món từ mẫu 1, 3 món từ mẫu 4\nTổng 790.000đ\n"
             "Dưới đây là mẫu mà anh đã chọn:")
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm(wrong)
        res = await generate_response(list(ALREADY_SENT), "mẫu 1 mẫu 6 quần mẫu 4")
    reply = res["reply_text"]
    assert "áo 1, áo 6, quần Q4" in reply
    assert "3 món" in reply and "400k" in reply
    assert "6 món" not in reply and "790" not in reply
    assert reply.rstrip().endswith("?")
    assert res["suggested_images"] == []
    # AI cũng được báo đúng số món trước khi trả lời
    sent = mock_post.call_args[1]["json"]["messages"]
    assert any("3 món" in str(m.get("content")) and m["role"] == "system" for m in sent)


@pytest.mark.asyncio
async def test_selection_first_time_also_no_images():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ anh chọn mẫu 1 ạ, anh ưng mẫu nào nữa không ạ?")
        res = await generate_response([], "lấy mẫu 1")
    assert res["suggested_images"] == []
    assert "áo 1" in res["reply_text"] and "180k" in res["reply_text"]
    assert res["reply_text"].rstrip().endswith("?")


@pytest.mark.asyncio
async def test_two_items_price():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ 2 món 360k ạ")
        res = await generate_response(list(ALREADY_SENT), "áo 30 với quần 4")
    assert "300k" in res["reply_text"] and "360k" not in res["reply_text"]


@pytest.mark.asyncio
async def test_no_images_on_normal_chat_after_photos_sent():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ áo chất cotton co giãn 4 chiều ạ, anh ưng mẫu nào ạ?")
        res = await generate_response(list(ALREADY_SENT), "áo chất gì vậy shop")
    assert res["suggested_images"] == []
    assert res["reply_text"].rstrip().endswith("?")


@pytest.mark.asyncio
async def test_images_still_sent_when_customer_asks_to_see():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ em gửi anh xem thêm các mẫu khác bên em nha!")
        res = await generate_response(list(ALREADY_SENT), "còn mẫu nào nữa shop ơi")
    assert len(res["suggested_images"]) >= 2


@pytest.mark.asyncio
async def test_availability_question_is_not_a_selection():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ mẫu 46 còn đủ size ạ, anh cao nặng bao nhiêu ạ?")
        res = await generate_response(list(ALREADY_SENT), "mẫu 46 còn không shop")
    assert "còn đủ size" in res["reply_text"]
