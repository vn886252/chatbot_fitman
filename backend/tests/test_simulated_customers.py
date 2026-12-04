"""
10+ khách giả lập nhắn Page như người thật (scripts/simulate_customers.py), chạy qua đúng webhook.
AI giả cố tình mắc lỗi GPT hay mắc (gọi tạo đơn bừa, nói sai giá, hứa gửi ảnh) để chắc chắn code tự chặn được.
"""
import importlib.util
import json
import os
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "simulate_customers", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

EXTRA = [
    ("Gửi hết trong 1 tin", ["lấy áo 46 47 size L, sđt 0901 234 567, địa chỉ 5 nguyễn huệ p bến nghé q1"]),
    ("Lên đơn xong thêm món", ["lấy 46", "70kg 1m72", "0903333444", "23 nguyễn văn cừ p2 q5", "thêm 1 quần 4"]),
    ("Gửi SĐT trước khi chọn", ["0905555666", "lấy 46", "nặng 68 cao 1m70", "12 hai bà trưng hà nội"]),
    ("Chọn 2 rồi chỉ lấy 1", ["lấy 46 47", "chỉ lấy 47 thôi"]),
]


@pytest.fixture(scope="module")
def runs():
    return {title: turns for title, turns in sim.simulate(False, sim.SCENARIOS + EXTRA)}


def _all(turns):
    return [(t, "\n".join(r), imgs) for t, r, imgs in turns]


def test_no_automatic_issues(runs):
    problems = []
    for title, turns in runs.items():
        for text, replies, images in turns:
            for i in sim.find_issues(text, replies, images):
                problems.append(f"{title} / '{text}': {i}")
    assert not problems, "\n".join(problems)


def test_address_q1_is_not_quan_q1_and_order_created(runs):
    turns = _all(runs["Khách mới bấm Bắt đầu, chốt 2 áo + 1 quần, gửi SĐT địa chỉ"])
    reply = dict((t, r) for t, r, _ in turns)
    assert "quần Q1" not in reply["12 lê lợi q1 hcm"]
    assert "lên đơn cho anh rồi" in reply["12 lê lợi q1 hcm"]
    assert "3 món, tổng 400k" in reply["12 lê lợi q1 hcm"]
    assert "xin địa chỉ" in reply["0901234567"]


def test_bare_code_after_verb_and_change_mind(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Đổi ý giữa chừng"]))
    assert "còn hàng" in reply["mẫu 46 còn ko"]
    assert "áo 46, 180k" in reply["lấy 46"]
    assert "áo 47, 180k" in reply["thôi đổi qua 47 đi"] and "46" not in reply["thôi đổi qua 47 đi"]
    assert "áo 47, quần Q6, 300k" in reply["thêm 1 quần q6"]


def test_discount_question_not_treated_as_selection(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi giá, hỏi giảm, lấy 3 áo bóng rổ 2 đen 1 trắng"]))
    assert "mẫu số mấy" not in reply["mua 3 cái có bớt ko"]
    assert "2 áo B1, áo B2 = 3 món, tổng 400k" in reply["lấy 3 áo bóng rổ 2 đen 1 trắng"]


def test_everything_in_one_message(runs):
    (text, reply, _), = _all(runs["Gửi hết trong 1 tin"])
    assert "lên đơn cho anh rồi" in reply and "áo 46, áo 47" in reply and "300k" in reply and "0901234567" in reply
    assert "quần Q1" not in reply


def test_add_item_after_order_updates_same_order(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Lên đơn xong thêm món"]))
    assert "lên đơn cho anh rồi" in reply["23 nguyễn văn cừ p2 q5"]
    assert "cập nhật đơn" in reply["thêm 1 quần 4"] and "áo 46, quần Q4" in reply["thêm 1 quần 4"]
    orders = json.load(open(os.path.join(os.environ["DATA_DIR"], "orders.json"), encoding="utf-8"))
    mine = [o for o in orders if o.get("so_dien_thoai") == "0903333444"]
    assert len(mine) == 1 and mine[0]["so_luong"] == 2 and mine[0]["tong_tien"] == 300000


def test_phone_first_then_choose(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Gửi SĐT trước khi chọn"]))
    assert "xin SĐT" not in reply["lấy 46"]
    assert "lên đơn cho anh rồi" in reply["12 hai bà trưng hà nội"]


def test_only_take_one(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chọn 2 rồi chỉ lấy 1"]))
    assert "áo 47, 180k" in reply["chỉ lấy 47 thôi"]


def test_kyle_real_chat_2026_12_04(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chat thật của anh Kyle 04/12: chốt đơn xong vẫn hỏi, mẫu 8, 120kg"]))
    imgs = dict((t, i) for t, _, i in _all(runs["Chat thật của anh Kyle 04/12: chốt đơn xong vẫn hỏi, mẫu 8, 120kg"]))
    # Chốt đơn xong: cảm ơn, không hỏi thêm
    order = reply["27 le loi soc trang"]
    assert "lên đơn cho anh rồi" in order and "4 món, tổng 530k" in order and "?" not in order
    assert "?" not in reply["Ko e"]
    # Mẫu 8 có thật: gửi đúng ảnh mẫu 8
    assert "không có" not in reply["Cho a xem mẫu 8 đi e"] and "mẫu 8" in reply["Cho a xem mẫu 8 đi e"]
    assert imgs["Cho a xem mẫu 8 đi e"] == ["nhom_2.jpg"]
    # 1m60 120kg: không có size, không xin thông tin giao hàng
    big = reply["M6 120kg có size k e"]
    assert "chật" in big and "có ạ" not in big.lower() and "giao hàng" not in big and "SĐT" not in big
    # "quàn 2" gõ sai dấu vẫn là quần Q2
    assert "U1" in reply["U1 quàn 2 đi e"] and "quần Q2" in reply["U1 quàn 2 đi e"]


def test_size_over_limit_and_typo():
    from app.tools.business_rules import tinh_size, phan_tich_ma_chon
    assert tinh_size(120, 1.6).get("het_size")
    assert not tinh_size(105, 1.8).get("het_size")
    assert phan_tich_ma_chon("quàn 2")["quan"] == ["Q2"]


def test_kyle_real_chat_2026_12_04_noon(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chat thật 04/12 trưa: số đo viết liền, hỏi freeship"]))
    # "162.63kg" = cao 1m62 nặng 63kg, không phải 162kg
    assert "1m62" in reply["162.63kg"] and "63kg" in reply["162.63kg"] and "chật" not in reply["162.63kg"]
    assert "63kg" in reply["63 jg"]
    # Câu hỏi chính sách: trả lời cố định, không để AI bịa
    ship = reply["đơn dưới 300k có freeship không"]
    assert "180k đã gồm ship" in ship and "Dạ không ạ" not in ship
    assert "cotton" in reply["vải gì vậy shop"]
    assert "1-4 ngày" in reply["ship ra hà nội mất mấy ngày"]


def test_unknown_question_alerts_owner():
    import asyncio
    from unittest.mock import AsyncMock, patch
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=sim._resp(
            {"role": "assistant", "content": "Dạ để em hỏi lại chủ shop rồi báo anh ngay ạ."})):
        res = asyncio.run(generate_response([], "có bán sỉ không shop"))
    assert res["need_owner"] is True


def test_invented_ship_fee_is_replaced():
    import asyncio
    from unittest.mock import AsyncMock, patch
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=sim._resp(
            {"role": "assistant", "content": "Dạ không ạ, đơn hàng dưới 300k sẽ tính phí ship 35k. Anh có muốn xem bảng giá không?"})):
        res = asyncio.run(generate_response([], "mua 1 cái tính sao e"))
    assert "35k" not in res["reply_text"] and "180k đã gồm ship" in res["reply_text"]
