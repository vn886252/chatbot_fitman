"""
Kyle 09/12 chọn "Sửa bot rồi bật lại QC" (thẻ của phòng Marketing): "Tin đầu gọn, có nút chọn size khỏi gõ, nhắc khách
1 lần sau 1-2 tiếng nếu im". Marketing đọc 10 chat QC 06-07/12: khách bấm nút "Giá bao nhiêu" / "Tư vấn size", nhận
bảng giá 6 dòng + 4 ảnh + câu hỏi cao nặng rồi im, bot không nhắc lần nào.
"""
import asyncio
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services import followup_service as fs
from app.services import human_reply as hr

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_btn", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

B_FIRST = ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]
TITLES = ["Dưới 60kg", "60-72kg", "73-81kg", "82-105kg", "Chưa biết size"]


def _chat(title, msgs):
    sim.AI_TURNS.clear()
    sim.BUTTONS.clear()
    out = sim.simulate(False, [(title, msgs)])
    return [("\n".join(r), imgs, sim.BUTTONS.get((1, n), [])) for n, (_, r, imgs) in enumerate(out[0][1], 1)]


# ---------------------------------------------------------------- tin đầu gọn
def test_first_price_is_four_lines_one_tier_each():
    lines = hr.PRICE_FIRST.split("\n")
    assert len(lines) == 4 and "150k + 30k ship" in lines[0]
    assert lines[1:] == ["2 áo 300k freeship", "3 áo 400k freeship", "Từ áo thứ 4 chỉ thêm 130k/áo 🔥"]
    assert hr.split_bubbles(hr.PRICE_FIRST) == [hr.PRICE_FIRST] and hr.upsold([hr.PRICE_FIRST])


# ---------------------------------------------------------------- nút chọn cân nặng
def test_buttons_follow_tinh_size_thresholds():
    from app.tools.business_rules import tinh_size
    for title, size, kg in (("Dưới 60kg", "S", 59), ("60-72kg", "M", 60), ("60-72kg", "M", 72),
                            ("73-81kg", "L", 73), ("73-81kg", "L", 81), ("82-105kg", "XL", 82), ("82-105kg", "XL", 105)):
        assert hr.size_button(title.lower()) == (title, size)
        assert f"Áo {size}" in tinh_size(kg, 1.70)["size"], (title, kg)
    qr = hr.size_quick_replies()
    assert [q["title"] for q in qr] == TITLES and all(len(q["title"]) <= 20 for q in qr)


@pytest.mark.parametrize("msgs", [["Giá bao nhiêu?"], ["Tư vấn size cho mình"], ["[QC]⏎mình muốn mua hàng"]])
def test_first_turn_gets_weight_buttons(msgs):
    reply, imgs, buttons = _chat(f"Nút {msgs[0]} [09/12]", msgs)[0]
    assert imgs == B_FIRST and buttons == TITLES
    if msgs == ["Giá bao nhiêu?"]:
        assert reply.startswith(hr.PRICE_FIRST) and "đồng giá" not in reply  # tin đầu gọn


def test_tap_button_sets_size_without_reading_weight():
    turns = _chat("Bấm 60-72kg [09/12]", ["Giá bao nhiêu?", "60-72kg", "lấy màu đen"])
    reply, imgs, buttons = turns[1]
    assert reply.startswith("Dạ 60-72kg anh mặc size M là vừa đẹp nha") and "1m65" in reply and "size L" in reply
    assert reply.rstrip().endswith("?") and imgs == [] and buttons == []
    reply, _, _ = turns[2]
    assert "B1" in reply and "sđt" in reply  # đã có size: hỏi sđt + địa chỉ để lên đơn
    assert not sim.AI_TURNS
    reply, _, _ = _chat("Bấm dưới 60 [09/12]", ["Tư vấn size cho mình", "Dưới 60kg"])[1]
    assert "size S" in reply and "size M cho thoải mái" in reply  # "60kg" không bị đọc thành cân nặng (ra size M)


def test_unknown_size_asks_measurements_without_buttons():
    turns = _chat("Chưa biết size [09/12]", ["Giá bao nhiêu?", "Chưa biết size", "1m70 65kg"])
    reply, _, buttons = turns[1]
    assert "chiều cao cân nặng" in reply and reply.endswith("?") and buttons == []
    reply, _, buttons = turns[2]
    assert "áo M" in reply and buttons == []


def test_no_buttons_once_size_known():
    turns = _chat("Đã có cân nặng [09/12]", ["mình 1m75 70kg", "Giá bao nhiêu?"])
    assert all(b == [] for _, _, b in turns)


# ---------------------------------------------------------------- nhắc khách 1 lần
NOW = datetime(2026, 12, 9, 10, 0, 0)


def _prof(minutes_ago=100, **kw):
    p = {"last_msg_at": (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S"),
         "has_sent_product_photos": True}
    p.update(kw)
    return p


def _hist(last_user="Giá bao nhiêu?", last_bot="Anh cao nặng bao nhiêu để em chọn size chuẩn ạ?"):
    return [{"role": "user", "content": last_user}, {"role": "assistant", "content": last_bot}]


def _find(prof, hist=None, hour=10, **kw):
    return fs.find_nudges({"c1": prof}, {"c1": hist if hist is not None else _hist()}, now=NOW, vn_hour=hour, **kw)


def test_nudge_after_silence_with_buttons():
    out = _find(_prof())
    assert len(out) == 1 and out[0]["buttons"] and out[0]["text"].endswith("?")
    assert "ưng mẫu nào" in out[0]["text"] and "nặng" in out[0]["text"]


@pytest.mark.parametrize("prof,hist,hour,kw", [
    (_prof(minutes_ago=60), None, 10, {}),                       # mới im 1 tiếng
    (_prof(minutes_ago=24 * 60), None, 10, {}),                  # quá 24 giờ Meta cho nhắn
    (_prof(nudged_at="2026-12-09 09:00:00"), None, 10, {}),      # đã nhắc 1 lần rồi
    (_prof(gio_hang={"ao": ["B1"], "da_len_don": "x"}), None, 10, {}),  # đã lên đơn
    (_prof(), _hist(last_user="để a suy nghĩ đã"), 10, {}),      # khách nói để suy nghĩ
    (_prof(), _hist(last_user="ko"), 10, {}),                    # khách nói không
    (_prof(), _hist(last_user="ko mua nữa"), 10, {}),
    (_prof(), _hist(last_user="Đừng up-sale a nữa"), 10, {}),
    (_prof(), _hist(last_bot="Dạ để em hỏi lại chủ shop rồi báo anh ngay nha."), 10, {}),  # đang chờ chủ shop
    (_prof(), _hist(last_bot="Dạ em lên đơn rồi nha, em cảm ơn anh ❤️"), 10, {}),
    (_prof(), [{"role": "assistant", "content": "chào"}, {"role": "user", "content": "alo"}], 10, {}),  # khách nhắn sau cùng
    (_prof(), None, 23, {}),                                     # 23h đêm: chờ sáng
    (_prof(), None, 7, {}),
    (_prof(), None, 10, {"paused": lambda sid: True}),           # người thật đang chat
    (_prof(), None, 10, {"handed_over": lambda sid: True}),      # người thật đã từng vào chat
])
def test_no_nudge(prof, hist, hour, kw):
    assert _find(prof, hist, hour, **kw) == []


def test_nudge_text_follows_where_customer_stopped():
    out = _find(_prof(size_ao="M", gio_hang={"ao": ["B1"]}))[0]
    assert "áo B1 size M" in out["text"] and "sđt" in out["text"] and not out["buttons"]
    out = _find(_prof(gio_hang={"ao": ["4"]}))[0]
    assert "áo 4" in out["text"] and "nặng" in out["text"] and out["buttons"]
    out = _find(_prof(size_ao="L"))[0]
    assert "size L" in out["text"] and not out["buttons"]
    out = _find(_prof(xung_ho="chị"))[0]
    assert out["text"].startswith("Dạ chị ơi") and " anh " not in out["text"]


def test_send_nudges_only_once():
    from app.routers import webhook as wh
    from app.services.customer_service import get_customer_profile, save_customer_profile
    sid = "nudge_test_0912"
    save_customer_profile(sid, has_sent_product_photos=True,
                          last_msg_at=(datetime.now() - timedelta(minutes=100)).strftime("%Y-%m-%d %H:%M:%S"))
    wh._conversation_history[sid] = _hist()
    send = AsyncMock(return_value=True)
    with patch("app.services.facebook_service.send_text_message", send), \
            patch.object(fs, "datetime", wraps=datetime) as dt:
        dt.now = lambda tz=None: datetime(2026, 12, 9, 10, 0, tzinfo=tz) if tz else datetime.now()  # 10h sáng VN
        n1 = asyncio.run(fs.send_nudges())
        n2 = asyncio.run(fs.send_nudges())
    mine = [c for c in send.await_args_list if c.args[0] == sid]
    assert len(mine) == 1 and n2 == 0 and n1 >= 1
    assert [q["title"] for q in mine[0].kwargs["quick_replies"]] == TITLES
    assert get_customer_profile(sid).get("nudged_at")
    assert wh._conversation_history[sid][-1]["content"] == mine[0].args[1]


# ---------------------------------------------------------------- GPT thật 09/12 (chạy lại chat 06-07/12)
def test_buttons_after_get_started_and_customer_photo():
    turns = _chat("Bắt đầu [09/12]", ["Bắt đầu"])
    reply, imgs, buttons = turns[0]
    assert reply.split("\n")[-1].endswith("?") and buttons == TITLES and imgs
    turns = _chat("Khách gửi ảnh [09/12]", ["[ẢNH]"])
    assert turns[0][2] == TITLES


def test_ask_for_models_sends_more_not_gpt():
    turns = _chat("Xin mẫu [09/12]", ["mình muốn mua hàng bên shop", "Cho anh xin mẫu"])
    reply, imgs, _ = turns[1]
    assert imgs and not set(imgs) <= set(B_FIRST) and not sim.AI_TURNS


def test_gpt_order_confirmation_without_size_asks_size(monkeypatch):
    # 04/12 K1 "Ko e", GPT thật 09/12: "Anh xác nhận đơn này em giao về địa chỉ ..., SĐT ... đúng không ạ?" khi chưa có size
    import app.services.llm_service as llm

    async def fake_llm(*a, **k):
        return {"reply_text": "Dạ đơn hàng sẽ giao trong khoảng 1-4 ngày anh nha. Anh xác nhận đơn này em giao về địa chỉ "
                              "12 nguyễn trãi p2 q5 hcm, SĐT: 0901234590 đúng không ạ?",
                "tool_calls_made": [], "order_ok": False, "order_args": None, "suggested_images": [], "busy": False}

    msgs = ["M6 120kg có size k e", "Lấy a áo 1 2 3 đi e", "0901234590", "12 nguyễn trãi p2 q5 hcm"]
    out = sim.simulate(False, [("Xác nhận đơn [09/12]", msgs)])
    monkeypatch.setattr(llm, "_ask_llm", fake_llm)
    out = sim.simulate(False, [("Xác nhận đơn [09/12]", msgs + ["Ko e"])])
    reply = "\n".join(out[0][1][-1][1])
    assert "xác nhận" not in reply and "1-4 ngày" in reply and "cao nặng" in reply and reply.rstrip().endswith("?")


@pytest.mark.parametrize("gpt", [
    "Dạ đơn hàng sẽ giao trong khoảng 1-4 ngày anh nha. Anh xác nhận đơn này em giao về địa chỉ 12 nguyễn trãi p2 q5 hcm, "
    "SĐT: 0901234590 đúng không ạ?",
    "Dạ đơn này em giao về địa chỉ 12 nguyễn trãi p2 q5 hcm, SĐT: 0901234590 đúng không anh?",
])
def test_gpt_confirmation_variants_dropped(monkeypatch, gpt):
    import app.services.llm_service as llm

    async def fake_llm(*a, **k):
        return {"reply_text": gpt, "tool_calls_made": [], "order_ok": False, "order_args": None,
                "suggested_images": [], "busy": False}

    monkeypatch.setattr(llm, "_ask_llm", fake_llm)
    msgs = ["M6 120kg có size k e", "Lấy a áo 1 2 3 đi e", "0901234590", "12 nguyễn trãi p2 q5 hcm", "Ko e"]
    out = sim.simulate(False, [(f"Xác nhận {gpt[:20]} [09/12]", msgs)])
    reply = "\n".join(out[0][1][-1][1])
    assert "đúng không" not in reply and "xác nhận" not in reply and "cao nặng" in reply and reply.rstrip().endswith("?")


def test_ship_info_question_answered_by_code():
    turns = _chat("Thông tin giao hàng [09/12]", ["Alo", "Thông tin giao hàng là gì e"])
    reply = turns[1][0]
    assert "1-4 ngày" in reply and "kiểm tra" in reply and "chốt đơn" not in reply and reply.rstrip().endswith("?")
    assert not sim.AI_TURNS
