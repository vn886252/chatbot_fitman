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
    assert "áo 1, 6 và quần Q4" in reply
    assert "400k" in reply
    assert "6 món" not in reply and "790" not in reply
    assert reply.rstrip().endswith("?")
    assert res["suggested_images"] == []
    # Khách chọn mã: code đếm và trả lời luôn, không hỏi AI (AI hay đếm sai)
    mock_post.assert_not_called()


@pytest.mark.asyncio
async def test_selection_first_time_also_no_images():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ anh chọn mẫu 1 ạ, anh ưng mẫu nào nữa không ạ?")
        res = await generate_response([], "lấy mẫu 1")
    assert res["suggested_images"] == []
    assert "áo 1" in res["reply_text"] and "150k + 30k ship" in res["reply_text"]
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
    assert "mẫu 46 còn đủ size" in res["reply_text"]


# ---- Lỗi kyle báo lần 2 (2026-12-03) ----

@pytest.mark.parametrize("text,ao,quan,khong_ro,thieu", [
    ("lấy anh 2 mẫu bóng rổ trắng đen. quần 4", ["B2", "B1"], ["Q4"], [], 0),
    ("a m8 80kg", [], [], [], 0),
    ("lấy 2 áo quần 4", [], ["Q4"], [], 2),
    ("2 áo 1 quần mẫu 46 47 q4", ["46", "47"], ["Q4"], [], 0),
    ("lấy mẫu M8", [], [], ["M8"], 0),
    # Chủ shop không có mã M1, M2 (04/12); R9 có trong ảnh mẫu mới
    ("lấy m1 với q2", [], ["Q2"], ["M1"], 0),
    ("lấy r9 với q2", ["R9"], ["Q2"], [], 0),
])
def test_parse_quantities_names_and_unknown_codes(text, ao, quan, khong_ro, thieu):
    from app.tools.business_rules import mon_con_thieu
    chon = phan_tich_ma_chon(text)
    assert chon["ao"] == ao
    assert chon["quan"] == quan
    assert chon["khong_ro"] == khong_ro
    assert mon_con_thieu(chon) == thieu


@pytest.mark.asyncio
async def test_basketball_white_black_plus_short_is_three_items():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ anh chọn quần Q4, 180k ạ")
        res = await generate_response(list(ALREADY_SENT), "lấy anh 2 mẫu bóng rổ trắng đen. quần 4")
    r = res["reply_text"]
    assert "áo B2, B1 và quần Q4" in r and "400k" in r
    assert r.rstrip().endswith("?")


@pytest.mark.asyncio
async def test_says_two_shirts_but_no_codes_asks_which_models():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ anh chọn quần Q4, 180k ạ")
        res = await generate_response(list(ALREADY_SENT), "lấy 2 áo với quần 4")
    r = res["reply_text"]
    assert "quần Q4" in r and "2 áo" in r and "mẫu số mấy" in r
    assert "180k" not in r
    assert r.rstrip().endswith("?")


@pytest.mark.asyncio
async def test_unknown_code_is_not_invented():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ anh chọn áo M8, 180k ạ")
        res = await generate_response(list(ALREADY_SENT), "lấy mẫu M8")
    r = res["reply_text"]
    assert "không có mẫu M8" in r and "180k" not in r
    assert r.rstrip().endswith("?")


@pytest.mark.asyncio
async def test_m8_80kg_after_asking_size_is_height_weight():
    from app.services.llm_service import generate_response
    history = ALREADY_SENT + [
        {"role": "user", "content": "quần 4"},
        {"role": "assistant", "content": "Dạ anh chọn quần Q4, 180k ạ. Anh cho em xin chiều cao cân nặng để chọn size nha?"},
    ]
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ anh chọn áo M8, 180k đã gồm ship ạ")
        res = await generate_response(history, "a m8 80kg")
    r = res["reply_text"]
    assert "M8" not in r
    assert "1m80" in r and "80kg" in r and "áo L" in r
    assert r.rstrip().endswith("?")
    assert res["suggested_images"] == []


@pytest.mark.asyncio
async def test_cart_adds_up_across_messages_and_resets_on_change():
    from app.services.llm_service import generate_response
    sid = "psid_cart_test"
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock) as mock_post:
        mock_post.return_value = _llm("Dạ ok ạ")
        r1 = await generate_response(list(ALREADY_SENT), "quần 4", sender_id=sid)
        assert "quần Q4" in r1["reply_text"] and "150k + 30k ship" in r1["reply_text"]
        r2 = await generate_response(list(ALREADY_SENT), "thêm áo 46", sender_id=sid)
        assert "áo 46 và quần Q4" in r2["reply_text"] and "300k" in r2["reply_text"]
        # Sau đó khách gửi số đo: bot nhắc đúng giỏ và xin SĐT
        r3 = await generate_response(list(ALREADY_SENT), "1m75 70kg", sender_id=sid)
        assert "áo 46 và quần Q4" in r3["reply_text"] and "sđt" in r3["reply_text"]
        r4 = await generate_response(list(ALREADY_SENT), "đổi lấy áo 30 thôi", sender_id=sid)
        assert "áo 30" in r4["reply_text"] and "Q4" not in r4["reply_text"] and "150k + 30k ship" in r4["reply_text"]


def test_get_started_sends_welcome_with_question_and_is_not_an_ad():
    from starlette.testclient import TestClient
    from app.main import app
    from app.config import settings
    from app.services.customer_service import get_customer_profile
    payload = {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [{
        "sender": {"id": "psid_start_1"}, "recipient": {"id": "page"}, "timestamp": 1,
        "postback": {"title": "Bắt đầu", "payload": "GET_STARTED"}}]}]}
    with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as mock_text, \
         patch("app.routers.webhook.send_image_message", new_callable=AsyncMock) as mock_img, \
         patch("app.routers.webhook.generate_response", new_callable=AsyncMock) as mock_llm:
        res = TestClient(app).post("/webhook", json=payload)
    assert res.status_code == 200
    mock_llm.assert_not_called()
    # lời chào, 2 ảnh, rồi câu hỏi cao nặng kèm nút chọn cân nặng (kyle 09/12: nút chọn size khỏi gõ)
    head, tail = settings.WELCOME_TEXT.split("\n", 1)
    assert [c.args for c in mock_text.await_args_list] == [("psid_start_1", head), ("psid_start_1", tail)]
    assert len(mock_text.await_args_list[1].kwargs["quick_replies"]) == 5
    assert settings.WELCOME_TEXT.rstrip().endswith("?")
    assert "cao nặng" in settings.WELCOME_TEXT
    assert mock_img.await_count == 2
    prof = get_customer_profile("psid_start_1") or {}
    assert not prof.get("ad_ref") and prof.get("source") != "facebook_ads"


def test_typed_bat_dau_text_also_gets_welcome():
    from starlette.testclient import TestClient
    from app.main import app
    from app.config import settings
    payload = {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [{
        "sender": {"id": "psid_start_2"}, "recipient": {"id": "page"}, "timestamp": 1,
        "message": {"mid": "mid_start_2", "text": "Bắt đầu"}}]}]}
    with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as mock_text, \
         patch("app.routers.webhook.send_image_message", new_callable=AsyncMock), \
         patch("app.routers.webhook.generate_response", new_callable=AsyncMock) as mock_llm:
        TestClient(app).post("/webhook", json=payload)
    mock_llm.assert_not_called()
    assert "\n".join(c.args[1] for c in mock_text.await_args_list) == settings.WELCOME_TEXT
