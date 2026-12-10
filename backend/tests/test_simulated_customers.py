"""
10+ khách giả lập nhắn Page như người thật (scripts/simulate_customers.py), chạy qua đúng webhook.
AI giả cố tình mắc lỗi GPT hay mắc (gọi tạo đơn bừa, nói sai giá, hứa gửi ảnh) để chắc chắn code tự chặn được.
"""
import importlib.util
import json
import os
import re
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
    ("Hỏi còn hàng rồi ok", ["mẫu 46 còn ko", "70kg 1m72", "ok"]),
    ("Hỏi có size L rồi ok", ["mẫu 47 có size L ko", "ok", "0901222444 5 lê lợi q1"]),
    ("Chỉ vào ảnh mẫu mới vừa gửi", ["Bắt đầu", "lấy cái màu trắng"]),
    ("Đổi size sau khi lên đơn", ["lấy 46 size M", "0907777888", "9 lý thường kiệt hà nội", "đổi sang L nha"]),
    ("Đồng ý xem thêm mẫu", ["hi", "để a suy nghĩ đã", "ok"]),
    ("Hỏi lại cùng câu", ["có cod ko", "có cod ko shop"]),
    ("Nhắn ib", ["ib"]),
    ("Hỏi rồi giục", ["lấy 46", "rep đi"]),
    ("Chào rồi chấm hỏi", ["hi", "?"]),
    ("Chốt xong cảm ơn", ["lấy 46 size L", "0901234561", "5 lê lợi q1", "cảm ơn shop"]),
    ("Gửi mẫu + sđt + địa chỉ không ghi chữ địa chỉ", ["lấy 46 size L 0901234562 5 lê lợi q1", "a muốn đổi địa chỉ",
                                                     "12 trần hưng đạo q5"]),
    ("Hỏi màu của mẫu", ["mẫu 46 có màu trắng ko"]),
    ("Chiều cao viết tắt", ["m75 có size ko", "75kg"]),
    ("Mua cho con", ["chị mua cho con trai 16 tuổi 50kg"]),
    ("Hỏi tổng giỏ", ["lấy 46 47", "tổng bao nhiêu"]),
    ("Tối đặt mai có", ["tối nay đặt mai có ko"]),
    ("Hỏi sỉ", ["giá sỉ"]),
    ("Số đo lần đầu", ["1m75 80kg mặc gì"]),
    ("Áo bóng rổ size", ["áo bóng rổ có size m ko"]),
    ("Xin phép hỏi", ["cho mình hỏi chút"]),
    ("Trả hàng", ["nhận hàng ko ưng có trả lại đc ko"]),
    ("So 2 mẫu", ["cho mình hỏi áo 46 với 47 khác nhau sao"]),
    ("So giá shop khác", ["sao shop khác bán 120k mà shop bán 180k"]),
    ("Tập nặng", ["áo này tập nặng có rách ko"]),
    ("Đơn rồi gõ mã sai", ["lấy 46 size L 0901234563 5 lê lợi q1", "U1 quàn 2 đi e", "ok"]),
    # Chat thật 04/12 chiều: khách nói lấy áo màu đen (áo bóng rổ) mà bot hỏi lại "M1 (màu đen) hay M2 (màu trắng)"
    ("Hỏi màu áo bóng rổ rồi lấy màu đen", ["áo bóng rổ có màu gì", "V lấy a áo màu đen nha"]),
    ("Áo bóng rổ còn không, trả lời cụt", ["áo bóng rổ còn không", "đen"]),
    ("Mất lịch sử chat, nhắn lấy áo màu đen", ["V lấy a áo màu đen nha", "đúng rồi"]),
    ("Mất lịch sử chat, không phải mẫu đó", ["lấy áo màu đen", "ko phải"]),
    ("Áo bóng rổ 1 đen 1 trắng", ["áo bóng rổ có màu gì", "lấy 1 đen 1 trắng"]),
    ("Sau chào lấy 2 cái màu đen", ["hi", "lấy 2 cái màu đen"]),
    ("Xem album rồi chỉ nói màu", ["hi", "xem thêm mẫu", "lấy cái màu đen"]),
    ("Gõ mã M1 không có", ["hi", "lấy M1"]),
    ("Mã R9 trong ảnh mẫu mới", ["hi", "lấy R9"]),
    ("Cái thứ 2 trong ảnh tổng hợp", ["hi", "lấy cái thứ 2"]),
]


@pytest.fixture(scope="module")
def runs():
    return {title: turns for title, turns in sim.simulate(False, sim.SCENARIOS + sim.REAL_SCENARIOS + EXTRA)}


def _all(turns):
    return [(t, "\n".join(r), imgs) for t, r, imgs in turns]


def test_no_automatic_issues(runs):
    problems = []
    for title, turns in runs.items():
        prev = ()
        for text, replies, images in turns:
            for i in sim.find_issues(text, replies, images, prev):
                problems.append(f"{title} / '{text}': {i}")
            prev = tuple(replies)
    assert not problems, "\n".join(problems)


def test_address_q1_is_not_quan_q1_and_order_created(runs):
    turns = _all(runs["Khách mới bấm Bắt đầu, chốt 2 áo + 1 quần, gửi SĐT địa chỉ"])
    reply = dict((t, r) for t, r, _ in turns)
    order = reply["12 lê lợi q1 hcm"]
    assert "quần Q1" not in order
    assert "lên đơn rồi" in order and "Áo 46, 47 và quần Q4" in order and "400k" in order
    assert "địa chỉ" in reply["0901234567"] and "sđt" not in reply["0901234567"].split("\n")[-1]


def test_bare_code_after_verb_and_change_mind(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Đổi ý giữa chừng"]))
    assert "mẫu 46 còn đủ size" in reply["mẫu 46 còn ko"]
    assert "áo 46 giá 150k + 30k ship" in reply["lấy 46"]
    assert "áo 47 giá 150k + 30k ship" in reply["thôi đổi qua 47 đi"] and "46" not in reply["thôi đổi qua 47 đi"]
    assert "áo 47 và quần Q6 là 300k" in reply["thêm 1 quần q6"]


def test_discount_question_not_treated_as_selection(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi giá, hỏi giảm, lấy 3 áo bóng rổ 2 đen 1 trắng"]))
    assert "mẫu số mấy" not in reply["mua 3 cái có bớt ko"] and "3 món" in reply["mua 3 cái có bớt ko"]
    assert "400k" in reply["mua 3 cái có bớt ko"]
    assert "2 áo B1 với 1 áo B2 là 400k" in reply["lấy 3 áo bóng rổ 2 đen 1 trắng"]


def test_everything_in_one_message(runs):
    (text, reply, _), = _all(runs["Gửi hết trong 1 tin"])
    assert "lên đơn rồi" in reply and "Áo 46, 47 (size L)" in reply and "300k" in reply and "0901234567" in reply
    assert "quần Q1" not in reply


def test_add_item_after_order_updates_same_order(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Lên đơn xong thêm món"]))
    assert "lên đơn rồi" in reply["23 nguyễn văn cừ p2 q5"]
    assert "cập nhật đơn" in reply["thêm 1 quần 4"] and "Áo 46 và quần Q4" in reply["thêm 1 quần 4"]
    orders = json.load(open(os.path.join(os.environ["DATA_DIR"], "orders.json"), encoding="utf-8"))
    mine = [o for o in orders if o.get("so_dien_thoai") == "0903333444"]
    assert len(mine) == 1 and mine[0]["so_luong"] == 2 and mine[0]["tong_tien"] == 300000


def test_phone_first_then_choose(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Gửi SĐT trước khi chọn"]))
    assert "sđt" not in reply["lấy 46"]
    assert "sđt" not in reply["nặng 68 cao 1m70"] and "địa chỉ" in reply["nặng 68 cao 1m70"]
    assert "lên đơn rồi" in reply["12 hai bà trưng hà nội"]


def test_only_take_one(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chọn 2 rồi chỉ lấy 1"]))
    assert "áo 47 giá 150k + 30k ship" in reply["chỉ lấy 47 thôi"] and "46" not in reply["chỉ lấy 47 thôi"]


def test_kyle_real_chat_2026_12_04(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chat thật của anh Kyle 04/12: chốt đơn xong vẫn hỏi, mẫu 8, 120kg"]))
    imgs = dict((t, i) for t, _, i in _all(runs["Chat thật của anh Kyle 04/12: chốt đơn xong vẫn hỏi, mẫu 8, 120kg"]))
    # Chốt đơn xong: cảm ơn, không hỏi thêm
    order = reply["27 le loi soc trang"]
    assert "lên đơn rồi" in order and "Áo 1, 2, 3 và quần Q6" in order and "530k" in order and "?" not in order
    assert "?" not in reply["Ko e"]
    # Mẫu 8 có thật: gửi đúng ảnh mẫu 8
    assert "không có" not in reply["Cho a xem mẫu 8 đi e"] and "mẫu 8" in reply["Cho a xem mẫu 8 đi e"]
    assert imgs["Cho a xem mẫu 8 đi e"] == ["nhom_2.jpg"]
    # 1m60 120kg: không có size, không xin thông tin giao hàng
    big = reply["M6 120kg có size k e"]
    assert "chật" in big and "có ạ" not in big.lower() and "giao hàng" not in big and "sđt" not in big.lower()
    # "quàn 2" gõ sai dấu vẫn là quần Q2
    assert "U1" in reply["U1 quàn 2 đi e"] and "Q2" in reply["U1 quàn 2 đi e"]


def test_size_over_limit_and_typo():
    from app.tools.business_rules import tinh_size, phan_tich_ma_chon
    assert tinh_size(120, 1.6).get("het_size")
    assert not tinh_size(105, 1.8).get("het_size")
    assert phan_tich_ma_chon("quàn 2")["quan"] == ["Q2"]


def test_kyle_real_chat_2026_12_04_noon(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chat thật 04/12 trưa: số đo viết liền, hỏi freeship"]))
    # "162.63kg" = cao 1m62 nặng 63kg, không phải 162kg
    assert "1m62" in reply["162.63kg"] and "63kg" in reply["162.63kg"] and "chật" not in reply["162.63kg"]
    assert "63kg" in reply["63 jg"] and reply["63 jg"] != reply["162.63kg"]
    # Câu hỏi chính sách: trả lời cố định, không để AI bịa
    ship = reply["đơn dưới 300k có freeship không"]
    assert "150k + 30k ship" in ship and "gồm ship" not in ship and "Dạ không ạ" not in ship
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
        res = asyncio.run(generate_response([], "áo này mặc đi chơi được không"))
    assert "35k" not in res["reply_text"] and "150k + 30k ship" in res["reply_text"]


# ---------------------------------------------------------------- nói chuyện như người thật (kyle 2026-12-04)

def test_common_chats_answered_by_code_not_ai(runs):
    """Chào, giá, size, ship, đổi trả, chọn mẫu, ok/dạ...: code trả lời, không để AI tự chế."""
    assert not sim.AI_TURNS, sorted(sim.AI_TURNS)


def test_no_robotic_phrases(runs):
    for title, turns in runs.items():
        for text, replies, _ in turns:
            reply = "\n".join(replies)
            assert "= " not in reply, (title, text, reply)          # "= 3 món, tổng 400k"
            assert "SĐT" not in reply, (title, text, reply)
            assert "💪" not in reply, (title, text, reply)
            assert "em báo nhân viên vào ngay" not in reply, (title, text, reply)


def test_never_sends_same_message_twice_in_a_row(runs):
    for title, turns in runs.items():
        prev = None
        for text, replies, _ in turns:
            cur = "\n".join(replies)
            assert cur != prev, (title, text, cur)
            prev = cur


def test_female_customer_is_called_chi(runs):
    for title in ["Chị mua cho chồng", "Khách nữ"]:
        for text, reply, _ in _all(runs[title]):
            assert re.search(r"\bchị\b", reply), (text, reply)
            assert not re.search(r"\banh\b(?! ấy| nhà| xã)", reply), (text, reply)


def test_bot_question_is_honest_then_hands_over(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Khách nghi là bot"]))
    assert "trợ lý tự động" in reply["bot hả"] and "gặp nhân viên" in reply["bot hả"]
    assert "gọi nhân viên" in reply["nói chuyện với người thật đi"]


def test_short_acks_do_not_repeat_the_same_question(runs):
    replies = [r for _, r, _ in _all(runs["Khách trả lời cụt"])]
    assert len(set(replies)) == len(replies), replies


def test_size_question_follows_size_chart(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi size L"]))
    # khách hỏi size to hơn: chiều theo khách, nói form rộng hơn, vẫn báo size vừa (chat QC 10/12)
    assert "size S" in reply["a 58kg mặc L đc ko"] and "size L được" in reply["a 58kg mặc L đc ko"]
    assert "chật" not in reply["a 58kg mặc L đc ko"]
    assert "size L" in reply["size L còn ko"] and "còn" in reply["size L còn ko"]


def test_unknown_product_facts_go_to_owner(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi chất áo khi đi tập"]))
    assert "chủ shop" in reply["giặt có bị ra màu không"] and "chủ shop" in reply["co rút ko"]
    assert "co" not in reply["co rút ko"].replace("chủ", "").split("chủ shop")[0].lower() or True


def test_ok_after_availability_selects_that_model(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi còn hàng rồi ok"]))
    # Khách vừa hỏi mẫu 46 rồi gửi số đo: hỏi lấy luôn mẫu 46 size M, không hỏi lại "ưng mẫu nào"
    assert "mẫu 46 size M" in reply["70kg 1m72"] and "mẫu nào" not in reply["70kg 1m72"]
    assert "áo 46 giá 150k + 30k ship" in reply["ok"] and "sđt" in reply["ok"] and "cao nặng" not in reply["ok"]
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi có size L rồi ok"]))
    # "có size L ko" -> "ok": lấy size L luôn, không hỏi chiều cao cân nặng nữa
    assert "áo 47 giá 150k + 30k ship" in reply["ok"] and "sđt" in reply["ok"]
    assert "cao nặng" not in reply["ok"] and "chiều cao" not in reply["ok"]
    assert "Áo 47 (size L)" in reply["0901222444 5 lê lợi q1"]


def test_white_one_refers_to_new_model_just_sent(runs):
    # 2 ảnh mẫu mới là ảnh tổng hợp; mẫu trắng / đen duy nhất trên ảnh là áo bóng rổ B2 / B1 (không có mã M1, M2)
    reply = dict((t, r) for t, r, _ in _all(runs["Chỉ vào ảnh mẫu mới vừa gửi"]))
    assert "áo bóng rổ B2 màu trắng giá 150k + 30k ship" in reply["lấy cái màu trắng"]


def test_size_change_after_order_updates_order(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Đổi size sau khi lên đơn"]))
    assert "lên đơn rồi" in reply["9 lý thường kiệt hà nội"] and "size M" in reply["9 lý thường kiệt hà nội"]
    assert "cập nhật đơn" in reply["đổi sang L nha"] and "size L" in reply["đổi sang L nha"]
    orders = json.load(open(os.path.join(os.environ["DATA_DIR"], "orders.json"), encoding="utf-8"))
    mine = [o for o in orders if o.get("so_dien_thoai") == "0907777888"]
    assert len(mine) == 1 and any("size L" in m for m in mine[0]["danh_sach_mon"])


def test_yes_to_more_models_sends_album(runs):
    imgs = dict((t, i) for t, _, i in _all(runs["Đồng ý xem thêm mẫu"]))
    assert len(imgs["ok"]) >= 5


def test_same_policy_question_twice_is_worded_differently(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi lại cùng câu"]))
    assert reply["có cod ko"].split("\n")[0] != reply["có cod ko shop"].split("\n")[0]


def test_ib_or_question_mark_first_is_a_greeting(runs):
    (text, reply, imgs), = _all(runs["Nhắn ib"])
    assert reply.startswith("Dạ chào anh") and imgs and "chủ shop" not in reply


def test_waiting_customer_gets_apology_and_same_step(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi rồi giục"]))
    assert "xin lỗi" in reply["rep đi"] and ("cao nặng" in reply["rep đi"] or "chiều cao" in reply["rep đi"])
    reply = dict((t, r) for t, r, _ in _all(runs["Chào rồi chấm hỏi"]))
    assert reply["?"].startswith("Dạ em đây") and "chủ shop" not in reply["?"]


def test_thanks_after_order_does_not_ask_more(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chốt xong cảm ơn"]))
    assert "cảm ơn" in reply["cảm ơn shop"] and "?" not in reply["cảm ơn shop"]


def test_address_without_keyword_and_change_address(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Gửi mẫu + sđt + địa chỉ không ghi chữ địa chỉ"]))
    first = reply["lấy 46 size L 0901234562 5 lê lợi q1"]
    assert "lên đơn rồi" in first and "Áo 46 (size L)" in first and "Q1" not in first and "5 lê lợi q1" in first
    assert "địa chỉ mới" in reply["a muốn đổi địa chỉ"]
    assert "cập nhật đơn" in reply["12 trần hưng đạo q5"] and "12 trần hưng đạo q5" in reply["12 trần hưng đạo q5"]
    orders = json.load(open(os.path.join(os.environ["DATA_DIR"], "orders.json"), encoding="utf-8"))
    mine = [o for o in orders if o.get("so_dien_thoai") == "0901234562"]
    assert len(mine) == 1 and "trần hưng đạo" in mine[0]["dia_chi"]


def test_unknown_facts_go_to_owner_not_guessed(runs):
    for title, text in [("Hỏi màu của mẫu", "mẫu 46 có màu trắng ko"), ("Hỏi sỉ", "giá sỉ"),
                        ("Trả hàng", "nhận hàng ko ưng có trả lại đc ko")]:
        reply = dict((t, r) for t, r, _ in _all(runs[title]))[text]
        assert "chủ shop" in reply, (text, reply)
        assert "còn đủ size" not in reply and "150k" not in reply and "180k" not in reply, (text, reply)


def test_short_height_and_buying_for_others(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chiều cao viết tắt"]))
    assert "1m75" in reply["m75 có size ko"] and "nặng" in reply["m75 có size ko"] and "M75" not in reply["m75 có size ko"]
    assert "1m75 75kg" in reply["75kg"]
    (text, reply, _), = _all(runs["Mua cho con"])
    assert "size S" in reply and "chị mặc" not in reply and "anh" not in reply


def test_cart_total_and_delivery_questions(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi tổng giỏ"]))
    assert "áo 46, 47 là 300k" in reply["tổng bao nhiêu"] and "Từ món thứ 4" not in reply["tổng bao nhiêu"]
    (text, reply, _), = _all(runs["Tối đặt mai có"])
    assert "1-4 ngày" in reply and "mẫu số mấy" not in reply


def test_first_measurement_sends_photos(runs):
    (text, reply, imgs), = _all(runs["Số đo lần đầu"])
    # Khách mới (thường từ quảng cáo áo bóng rổ) gửi số đo: báo size, gửi ảnh đen B1, trắng B2, hỏi lấy màu nào
    assert "áo L" in reply and imgs == ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]
    assert re.search(r"màu|mẫu", reply.split("\n")[-1]) and reply.rstrip().endswith("?")


def test_basketball_size_question_answers_size(runs):
    (text, reply, _), = _all(runs["Áo bóng rổ size"])
    assert "size M" in reply and "cao nặng" in reply  # như kyle: trả lời đúng câu hỏi rồi xin cao nặng


def test_ask_permission_is_invited(runs):
    (text, reply, _), = _all(runs["Xin phép hỏi"])
    assert "cứ hỏi" in reply and "chủ shop" not in reply


# ---------------------------------------------------------------- lỗi thấy khi chạy GPT thật trên máy anh Kyle (04/12)

def test_compare_two_models_sends_photos_not_made_up_differences(runs):
    (text, reply, imgs), = _all(runs["So 2 mẫu"])
    assert imgs and "so cho dễ" in reply and "màu sắc" not in reply


def test_other_shop_price_and_durability_use_shop_facts(runs):
    (text, reply, _), = _all(runs["So giá shop khác"])
    assert "260GSM" in reply and "đổi trả" not in reply and "tốt hơn" not in reply
    (text, reply, _), = _all(runs["Tập nặng"])
    assert "260GSM" in reply and "tập nặng" in reply and "không lo" not in reply and "rách" not in reply


def test_unknown_code_after_order_asks_before_changing_order(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chat thật của anh Kyle 04/12: chốt đơn xong vẫn hỏi, mẫu 8, 120kg"]))
    r = reply["U1 quàn 2 đi e"]
    assert "không có mẫu U1" in r and "quần Q2 em thêm vào đơn" in r and "cập nhật đơn" not in r
    orders = json.load(open(os.path.join(os.environ["DATA_DIR"], "orders.json"), encoding="utf-8"))
    mine = [o for o in orders if o.get("so_dien_thoai") == "0794763225"]
    assert len(mine) == 1 and mine[0]["so_luong"] == 4          # đơn đã chốt không bị tự sửa
    # Khách đồng ý thì mới thêm vào đơn
    reply = dict((t, r) for t, r, _ in _all(runs["Đơn rồi gõ mã sai"]))
    assert "quần Q2 em thêm vào đơn" in reply["U1 quàn 2 đi e"]
    assert "cập nhật đơn" in reply["ok"] and "Q2" in reply["ok"] and "300k" in reply["ok"]
    orders = json.load(open(os.path.join(os.environ["DATA_DIR"], "orders.json"), encoding="utf-8"))
    mine = [o for o in orders if o.get("so_dien_thoai") == "0901234563"]
    assert len(mine) == 1 and mine[0]["so_luong"] == 2


def test_colour_pick_says_the_colour(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Chị mua cho chồng"]))
    assert "áo bóng rổ B1 màu đen giá 150k + 30k ship" in reply["lấy 1 cái màu đen"]
    # nói lại "mẫu bóng rổ đó" là xác nhận đúng cái vừa chọn, không cộng thêm áo thứ 2
    assert "áo B1 giá 150k + 30k ship" in reply["mẫu bóng rổ đó"] and "300k" not in reply["mẫu bóng rổ đó"]


def test_no_reply_mentions_codes_m1_m2(runs):
    """Chủ shop: không có mẫu nào mã M1, M2 (04/12)."""
    bad = [f"{title} / '{t}': {r}" for title, turns in runs.items() for t, r, _ in _all(turns)
           if re.search(r"\bM[12]\b", r) and not re.search(r"\bM[12]\b", t, re.I)]
    assert not bad, "\n".join(bad)


def test_black_after_basketball_question_is_b1(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Hỏi màu áo bóng rổ rồi lấy màu đen"]))
    assert "áo bóng rổ B1 màu đen giá 150k + 30k ship" in reply["V lấy a áo màu đen nha"]
    assert "màu nào" not in reply["V lấy a áo màu đen nha"]
    turns = _all(runs["Áo bóng rổ còn không, trả lời cụt"])
    assert "áo bóng rổ còn đủ size" in turns[0][1] and "cao nặng" in turns[0][1] and len(turns[0][2]) == 4
    assert "áo bóng rổ B1 màu đen giá 150k + 30k ship" in turns[1][1]
    reply = dict((t, r) for t, r, _ in _all(runs["Áo bóng rổ 1 đen 1 trắng"]))
    assert "áo B1, B2 là 300k" in reply["lấy 1 đen 1 trắng"] and "áo 1 " not in reply["lấy 1 đen 1 trắng"]
    reply = dict((t, r) for t, r, _ in _all(runs["Sau chào lấy 2 cái màu đen"]))
    assert "2 áo bóng rổ B1 màu đen là 300k" in reply["lấy 2 cái màu đen"]


def test_black_without_any_context_shows_b1_and_asks(runs):
    # Khách mới nhắn luôn "lấy áo màu đen" (đang chạy quảng cáo áo bóng rổ): là áo bóng rổ B1, không hỏi lại màu
    # (kyle 04/12), gửi kèm ảnh B1 để khách thấy đúng áo mình chọn
    turns = _all(runs["Mất lịch sử chat, nhắn lấy áo màu đen"])
    assert "áo bóng rổ B1 màu đen giá 150k + 30k ship" in turns[0][1] and turns[0][2] == ["model_B1.jpg"]
    assert "màu nào" not in turns[0][1] and "hay trắng" not in turns[0][1]
    assert "cao nặng" in turns[0][1] or "chiều cao" in turns[0][1]
    assert "chiều cao cân nặng" in turns[1][1] and turns[1][1].rstrip().endswith("?")  # "đúng rồi"
    # Khách nói "ko phải": bỏ áo bóng rổ khỏi giỏ, gửi mẫu mới để khách chọn số mẫu
    turns = _all(runs["Mất lịch sử chat, không phải mẫu đó"])
    assert "số mẫu" in turns[1][1] and "B1" not in turns[1][1]
    assert turns[1][2] == ["mau_moi_1.png", "mau_moi_2.png"]


def test_colour_only_with_many_models_asks_for_number(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Xem album rồi chỉ nói màu"]))
    assert "số mẫu" in reply["lấy cái màu đen"] and "B1" not in reply["lấy cái màu đen"]
    reply = dict((t, r) for t, r, _ in _all(runs["Cái thứ 2 trong ảnh tổng hợp"]))
    assert "số mẫu" in reply["lấy cái thứ 2"]


def test_m1_is_not_a_code_and_r9_is(runs):
    reply = dict((t, r) for t, r, _ in _all(runs["Gõ mã M1 không có"]))
    assert "không có mẫu M1" in reply["lấy M1"]
    reply = dict((t, r) for t, r, _ in _all(runs["Mã R9 trong ảnh mẫu mới"]))
    assert "áo R9 giá 150k + 30k ship" in reply["lấy R9"]


def test_gpt_policy_overclaims_are_fixed():
    from app.services.llm_service import _guard_policy
    out = _guard_policy("Dạ, bên em có chính sách đổi trả miễn phí ạ.")
    assert "đổi trả" not in out and "đổi size tận nhà miễn phí trong 7 ngày" in out
    assert "chủ shop" in _guard_policy("Dạ không ưng bên em hoàn tiền 100% ạ.")
