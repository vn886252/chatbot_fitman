"""Chat quảng cáo 10/12: K1 chọn "mẩu trắng đó" bị hỏi lại mẫu, K3 (khách cũ Phú Gym) "hay maecj xl" bị nói XL chật,
"mẫu mới" bị giới thiệu áo bóng rổ trước."""
import importlib.util
from pathlib import Path

from app.services import human_reply as hr

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_1012", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

QC = "[META]Chào Khách 1, bạn đang tìm mẫu áo thun Basketball nào ạ?"


def _run(title, msgs):
    out = sim.simulate(False, [(title, msgs)])
    return [(u, "\n".join(b), imgs) for u, b, imgs in out[0][1]]


def test_typos_and_habit_size():
    assert hr.fix_typos("Láy mẩu trắng đó cho mình nhé") == "lấy mẫu trắng đó cho mình nhé"
    assert hr.size_habit("bt a hay maecj xl") == "XL"
    assert hr.size_habit("thường mặc l") == "L"
    assert hr.size_habit("mặc l được không") is None
    assert hr.fix_typos("12 Mạc Đĩnh Chi") == "12 Mạc Đĩnh Chi"  # không sửa tên đường
    r = hr.size_habit_reply("XL", "L")
    assert "XL" in r and "rộng" in r and "chật" not in r


def test_white_pick_after_album_goes_to_order():
    turns = _run("K1 10/12 mẩu trắng đó", [
        QC, "[QC]⏎Giá bao nhiêu", "Chất liệu vải thế nào shop", "Cho mình xem ảnh thật áo nhé", "Mẩu này còn ko",
        "1m86 85 kg", "Láy mẩu trắng đó cho mình nhé", "45 nguyễn trãi phường 2 quận 5 tp hcm 0901234567"])
    r = dict((u, b) for u, b, _ in turns)
    assert "quần" not in r["1m86 85 kg"]  # khách chỉ hỏi áo
    assert "B2" in r["Láy mẩu trắng đó cho mình nhé"] and "đen hay trắng" not in r["Láy mẩu trắng đó cho mình nhé"]
    last = r["45 nguyễn trãi phường 2 quận 5 tp hcm 0901234567"]
    assert "lên đơn rồi" in last and "B2" in last and "XL" in last and "mẫu nào" not in last


def test_colour_named_after_address_places_order():
    turns = _run("K1b 10/12 địa chỉ trước", [
        QC, "[QC]⏎Giá bao nhiêu", "Cho mình xem ảnh thật áo nhé", "1m86 85 kg",
        "45 nguyễn trãi phường 2 quận 5 tp hcm 0901234567", "Mẩu trắng đó shop⏎Bóng rổ"])
    last = turns[-1][1]
    assert "lên đơn rồi" in last and "B2" in last and "màu nào" not in last


def test_old_customer_usual_xl_not_tight():
    turns = _run("K3 10/12 Phú Gym", ["Nay có mẫu áo nào mới k e", "80 kg", "Bt a hay maecj xl"])
    r = dict((u, b) for u, b, _ in turns)
    assert r["Nay có mẫu áo nào mới k e"].startswith("Dạ mẫu mới bên em")
    habit = r["Bt a hay maecj xl"]
    assert "XL" in habit and "chật" not in habit and "rộng" in habit and "chủ shop" not in habit


def test_bigger_size_question_goes_along():
    turns = _run("K3b 10/12 hỏi XL", ["Giá bao nhiêu", "80 kg", "a mặc xl được ko", "lấy xl nha"])
    r = dict((u, b) for u, b, _ in turns)
    assert "XL được" in r["a mặc xl được ko"] and "chật" not in r["a mặc xl được ko"]
    assert "size XL" in r["lấy xl nha"]


import pytest  # noqa: E402


@pytest.mark.parametrize("gpt", [
    # câu GPT thật gửi anh Phú 10/12 (80kg): kyle "khách nói có 80kg mà sao nó nói XL chỉ tới 105kg"
    "Dạ size XL bên em chỉ vừa tới 105kg, anh mặc sẽ bị chật ạ. Anh vẫn muốn chọn size L không ạ?",
    "Dạ size XL bên em mặc vừa tới 105kg nha anh. Anh lấy màu đen hay trắng ạ?",
    "Dạ XL tối đa 105kg anh nha, anh ưng mẫu nào ạ?",
])
def test_gpt_105kg_limit_not_said_to_80kg_customer(monkeypatch, gpt):
    import app.services.llm_service as llm

    async def fake_llm(*a, **k):
        return {"reply_text": gpt, "tool_calls_made": [], "order_ok": False, "order_args": None,
                "suggested_images": [], "busy": False}

    msgs = ["Nay có mẫu áo nào mới k e", "80 kg"]
    sim.simulate(False, [(f"105kg {gpt[:25]} [10/12]", msgs)])
    monkeypatch.setattr(llm, "_ask_llm", fake_llm)
    out = sim.simulate(False, [(f"105kg {gpt[:25]} [10/12]", msgs + ["xl có ổn ko shop hay sao"])])
    reply = "\n".join(out[0][1][-1][1])
    assert "105" not in reply and "chật" not in reply, reply
    assert reply.rstrip().endswith("?")
