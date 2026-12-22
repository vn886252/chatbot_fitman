"""
Lên đơn từ chat Messenger bằng tin Telegram (kyle 22/12: "a muốn nhắn nó qua telegram ko thông qua e, e chỉnh cho a").
Chat thật 22/12 của khách cũ (tên giữ, ID / SĐT đã đổi): khách gửi 2 ảnh mẫu, "Đặt 2 mẫu này size a nha shop", "S",
chủ shop báo mẫu con gấu hết, khách "Vậy đổi mẫu số 14", "Size S lun ạ", gửi địa chỉ bằng ảnh + "Phường thông Tây hội,
hcm". kyle chốt mẫu 6 + 14, SĐT lấy ở đơn cũ trên POS, số nhà anh tự điền (#7950).
Facebook Graph và Pancake đều giả, không gọi mạng thật.
"""
import asyncio
import importlib.util
from pathlib import Path

import pytest

from app.config import settings
from app.services import chat_order_service as cos
from app.services import pancake_pos_service as pos
from app.services import telegram_service

_spec = importlib.util.spec_from_file_location("pancake_fake_2212",
                                               Path(__file__).resolve().parent / "test_pancake_pos_1012.py")
pf = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pf)
pf.VARIATIONS += [pf._var("v-ag-s6", "AG", 6, "S", price=150000), pf._var("v-ag-s14", "AG", 14, "S", price=150000),
                  pf._var("v-ag-xl49b", "AG", 49, "XL", price=150000)]
pf.COMMUNES[("84_VN179", "new")] = pf.COMMUNES[("84_VN179", "new")] + [
    {"id": "84_VN17951", "name": "Phường Thông Tây Hội"}, {"id": "84_VN17952", "name": "Phường Đức Nhuận"}]

PAGE = "111222333444"
NGHIEP = "2468013579"
KHANH = "1357924680"
OTHER = "9988776655"


def _msgs(psid, rows, day="2026-12-22", start=13 * 60 + 20):
    """rows: [(khach?, text)] cũ trước -> Graph trả mới trước."""
    out = []
    for i, (khach, text) in enumerate(rows):
        t = start + i
        out.append({"message": text, "from": {"id": psid if khach else PAGE},
                    "created_time": f"{day}T{(t // 60 - 7) % 24:02d}:{t % 60:02d}:00+0000"})
    return list(reversed(out))


NGHIEP_CHAT = [
    (True, ""), (True, ""), (True, "Đặt 2 mẫu này size a nha shop"), (True, "S"),
    (False, "Dạ em nhận ảnh 2 mẫu anh gửi rồi nha, size S em ghi lại rồi, em báo chủ shop kiểm tra mẫu ạ"),
    (False, "Mà mâũ con gấu e hết lâu rùi á"), (False, ""), (False, ""), (False, ""),
    (True, "Vậy đổi mẫu số 14"), (True, "Size S lun ạ"), (False, "Địa chỉ cũ sdt cũ hả"),
    (True, ""), (True, "Phường thông Tây hội, hcm"), (True, "đổi 2 mẫu này thôi shop"), (True, ""),
]
# năm 2023: chat cũ (khách không gõ SĐT, đơn #4778 kyle lên từ hộp thư Pancake)
NGHIEP_OLD = [(True, "Shop ơi còn mẫu 6 không"), (False, "Dạ còn ạ")]
KHANH_CHAT = [
    (True, "Xin giá đi b"), (True, "Tư vấn mình size cho 1m8 82kg thích mặc thoải mái"), (True, "lấy b2 size XL nha"),
    (False, "Dạ anh cho em xin SĐT và địa chỉ nhận hàng nha"),
    (True, "12 phan đăng lưu phường đức nhuận"), (True, "0901234567"),
    (True, "Sang tuần giao h hành chính giùm mình nha b"), (True, "Tp hcm"),
]
CONVS = {
    NGHIEP: ("Dương Hoàng Nghiệp", _msgs(NGHIEP, NGHIEP_CHAT) + _msgs(NGHIEP, NGHIEP_OLD, day="2023-11-30")),
    KHANH: ("Khanh An", _msgs(KHANH, KHANH_CHAT)),
    OTHER: ("Nghiệp Trần", _msgs(OTHER, [(True, "giá sao shop")])),
}


@pytest.fixture(autouse=True)
def fresh_orders(tmp_path, monkeypatch):
    """Mỗi test một orders.json riêng (đơn cùng khách trong ngày sẽ bị gộp)."""
    from app.services import order_service
    monkeypatch.setattr(order_service, "ORDERS_FILE", tmp_path / "orders.json")


@pytest.fixture
def graph(monkeypatch):
    calls = []
    state = {"fail": False}

    async def fake_graph(path, params):
        calls.append(dict(params))
        if state["fail"]:
            return None, "Facebook từ chối (HTTP 400, code 10)"
        uid = params.get("user_id")
        page = {"id": PAGE, "name": "FITMAN"}
        if uid:
            if uid not in CONVS:
                return {"data": []}, ""
            nm, msgs = CONVS[uid]
            return {"data": [{"participants": {"data": [{"id": uid, "name": nm}, page]},
                              "messages": {"data": msgs}}]}, ""
        return {"data": [{"participants": {"data": [{"id": sid, "name": nm}, page]}} for sid, (nm, _) in CONVS.items()]}, ""

    monkeypatch.setattr(cos, "_graph_get", fake_graph)
    cos._pending.clear()
    cos._choices.clear()
    return state


@pytest.fixture
def fake(monkeypatch):
    f = pf.FakePancake()
    monkeypatch.setattr(settings, "PANCAKE_API_KEY", pf.KEY)
    monkeypatch.setattr(settings, "PANCAKE_SHOP_ID", "20000359")
    monkeypatch.setattr(settings, "PANCAKE_POS_MODE", "button")
    monkeypatch.setattr(settings, "PANCAKE_CODE_MAP", "")
    monkeypatch.setattr(pos, "_transport", pf.httpx.MockTransport(f.handler))
    pos.clear_cache()
    pos._locks.clear()
    # đơn cũ 2023 lên từ hộp thư Pancake: gắn với chat Messenger qua "<page_id>_<PSID>"
    f.pos_orders = [{"id": 4778, "status": 3, "inserted_at": "2023-12-01T03:00:00", "bill_full_name": "Dương Hoàng Nghiệp",
                     "bill_phone_number": "0900000452", "conversation_id": f"{PAGE}_{NGHIEP}",
                     "customer": {"fb_id": f"{PAGE}_{NGHIEP}"}, "shipping_address": {"phone_number": "0900000452"}},
                    {"id": 5001, "status": 3, "inserted_at": "2024-05-01T03:00:00", "bill_full_name": "Dương Hoàng Nghiệp",
                     "bill_phone_number": "0911111999", "conversation_id": f"{PAGE}_5555555555",
                     "customer": {"fb_id": f"{PAGE}_5555555555"}}]
    yield f
    pos.clear_cache()


@pytest.fixture
def tg(monkeypatch):
    sent = []

    async def fake_send(text, parse_mode="HTML", reply_markup=None, chat_id=None):
        sent.append({"text": text, "kb": reply_markup})
        return True

    async def fake_edit(message_id, text, parse_mode="HTML", reply_markup=None, chat_id=None):
        sent.append({"text": text, "kb": reply_markup, "edit": True})
        return True

    async def fake_answer(*a, **k):
        return True
    monkeypatch.setattr(telegram_service, "send_telegram_message", fake_send)
    monkeypatch.setattr(telegram_service, "edit_telegram_message", fake_edit)
    monkeypatch.setattr(telegram_service, "answer_callback_query", fake_answer)
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", "999")
    return sent


_uid = [77000]


def _say(text, reply_to=None):
    _uid[0] += 1
    msg = {"chat": {"id": 999}, "text": text}
    if reply_to:
        msg["reply_to_message"] = {"text": reply_to}
    asyncio.run(telegram_service.handle_telegram_update({"update_id": _uid[0], "message": msg}))


def _tap(data):
    _uid[0] += 1
    asyncio.run(telegram_service.handle_telegram_update(
        {"update_id": _uid[0], "callback_query": {"id": f"cb{_uid[0]}", "data": data, "from": {"id": 999},
                                                  "message": {"message_id": 5, "chat": {"id": 999}}}}))


# ------------------------------------------------------------------ đọc lệnh
@pytest.mark.parametrize("text,name,extra", [
    ("lên đơn Nghiệp", "Nghiệp", ""),
    ("Lên đơn cho khách Dương Hoàng Nghiệp mẫu 6, 14 size S", "Dương Hoàng Nghiệp", "mẫu 6, 14 size S"),
    ("/lendon Nghiệp\nsđt 0901234567", "Nghiệp", "sđt 0901234567"),
    ("len don a Tuấn 2 áo mẫu 6 14", "Tuấn", "2 áo mẫu 6 14"),
    ("lên đơn khách này", "", ""),
])
def test_split_command(text, name, extra):
    assert cos.split_command(text) == (name, extra)


def test_parse_extra_owner_info():
    d = cos.parse_extra("mẫu 6, 14 size S sđt 0901234567 đc 12 Lê Lợi, phường Thông Tây Hội, hcm")
    assert d == {"codes": ["6", "14"], "size": "S", "phone": "0901234567",
                 "address": "12 Lê Lợi, phường Thông Tây Hội, hcm"}
    assert cos.parse_extra("đc 12 Lê Lợi, hcm size S mẫu 6")["address"] == "12 Lê Lợi, hcm"
    assert cos.parse_extra("ghi chú giao giờ hành chính") == {"note": "giao giờ hành chính"}
    assert cos.parse_extra("6 và 14") == {"codes": ["6", "14"]}
    assert cos.parse_extra("b2 xl") == {"codes": ["B2"], "size": "XL"}
    assert cos.parse_extra("mẫu 48 size L") == {"codes": ["B1"], "size": "L"}  # số POS của áo bóng rổ đen


def test_reply_to_alert_reads_customer_id_not_ad_id():
    assert cos.psid_from_reply({"reply_to_message": {"text": f"🖼️ KHÁCH GỬI ẢNH\n🆔 ID: {NGHIEP}\n🆔 Ad ID: 120000000001"}}) == NGHIEP
    assert cos.psid_from_reply({"reply_to_message": {"text": "🆔 Ad ID: 120000000001"}}) == ""


# ------------------------------------------------------------------ đọc chat
def test_extract_nghiep_chat_does_not_guess_photo_models(graph):
    chat = asyncio.run(_read(NGHIEP))
    assert [m["text"] for m in chat["older"] if m["text"]] == ["Shop ơi còn mẫu 6 không", "Dạ còn ạ"]
    d = cos.extract_from_chat(chat["messages"], {})
    assert d["codes"] == ["14"] and d["want_n"] == 2 and d["size"] == "S"
    assert d["address"].lower() == "phường thông tây hội, hcm" and d["phone"] == "" and d["photos"] == 4
    miss = cos._missing(d)
    assert miss[0].startswith("mã mẫu (khách nói lấy 2 mẫu") and miss[1:] == ["SĐT"]


def test_extract_khanh_chat_note_kept_out_of_address(graph):
    chat = asyncio.run(_read(KHANH))
    d = cos.extract_from_chat(chat["messages"], {})
    assert d["codes"] == ["B2"] and d["size"] == "XL" and d["phone"] == "0901234567"
    assert d["address"] == "12 phan đăng lưu phường đức nhuận, Tp hcm"
    assert any("hành chính" in n for n in d["notes"]) and "1m80 82kg" in d["notes"]
    assert not cos._missing(d)


async def _read(psid):
    return await cos.read_chat(psid)


# ------------------------------------------------------------------ cả luồng qua Telegram
def test_nghiep_flow_asks_missing_model_then_preview_and_one_pos_order(graph, fake, tg):
    _say("lên đơn Nghiệp")
    # 2 khách có chữ "Nghiệp": hỏi chọn, không đoán
    kb = tg[-1]["kb"]["inline_keyboard"]
    assert "anh chọn đúng khách" in tg[-1]["text"] and [r[0]["callback_data"] for r in kb] == [f"lendon_{NGHIEP}", f"lendon_{OTHER}"]
    _tap(f"lendon_{NGHIEP}")
    t = tg[-1]["text"]
    assert "Còn thiếu: mã mẫu (khách nói lấy 2 mẫu, chat mới ghi 14" in t
    assert "0900000452" in t and "đơn cũ trên POS #4778 01/12/23" in t and "anh kiểm lại" in t  # không lấy đơn #5001 trùng tên
    assert "chưa có số nhà" in t and "4 ảnh" in t
    assert tg[-1]["kb"] is None and fake.posts == []
    assert "ví dụ <code>mẫu 6, 14</code>" in t
    _say("6, 14")
    t = tg[-1]["text"]
    assert "Còn thiếu" not in t and "XEM TRƯỚC ĐƠN PANCAKE" in t and "(anh ghi)" in t
    btn = tg[-1]["kb"]["inline_keyboard"][0][0]
    assert btn["text"] == "📦 Lên đơn Pancake" and fake.posts == []
    from app.services.order_service import get_order_by_id
    order = get_order_by_id(btn["callback_data"].replace("pos_ok_", ""))
    assert order["sender_id"] == NGHIEP and order["so_dien_thoai"] == "0900000452" and order["tong_tien"] == 300000
    assert order["danh_sach_mon"] == ["áo 6 size S", "áo 14 size S"]
    assert "Thiếu số nhà" in order["ghi_chu"]
    _tap(btn["callback_data"])
    _tap(btn["callback_data"])  # bấm 2 lần vẫn 1 đơn
    assert len(fake.posts) == 1
    body = fake.posts[0]
    assert [i["variation_id"] for i in body["items"]] == ["v-ag-s6", "v-ag-s14"]
    assert body["shipping_address"]["commune_id"] == "84_VN17951" and "Thiếu số nhà" in body["note"]


def test_full_chat_goes_straight_to_preview(graph, fake, tg):
    _say("lên đơn Khanh An")
    t = tg[-1]["text"]
    assert "Còn thiếu" not in t and "XEM TRƯỚC ĐƠN PANCAKE" in t and "hành chính" in t
    assert "chưa có số nhà" not in t
    assert tg[-1]["kb"]["inline_keyboard"][0][0]["text"] == "📦 Lên đơn Pancake" and fake.posts == []


def test_alert_button_and_reply_use_that_customer(graph, fake, tg):
    _tap(f"create_order_{KHANH}")
    assert "ĐỌC CHAT KHÁCH Khanh An" in tg[-1]["text"] and "/don [SĐT]" not in tg[-1]["text"]
    _say("lên đơn", reply_to=f"⚠️ BOT CHƯA CHẮC\n🆔 ID: {KHANH}\nKhách: ...")
    assert "ĐỌC CHAT KHÁCH Khanh An" in tg[-1]["text"]
    _say("tạo đơn", reply_to=f"🆔 ID: {NGHIEP}")
    assert "ĐỌC CHAT KHÁCH Dương Hoàng Nghiệp" in tg[-1]["text"]


def test_facebook_unreadable_asks_owner_and_uses_owner_info(graph, fake, tg):
    graph["fail"] = True
    _tap(f"create_order_{KHANH}")
    assert "Không đọc được chat" in tg[-1]["text"] and "code 10" in tg[-1]["text"]
    _say("mẫu 99 size XL sđt 0901234567 đc 12 phan đăng lưu, phường đức nhuận, hcm")
    assert "Em không thấy mẫu 99 trong danh sách mẫu" in tg[-1]["text"]
    # anh gõ số mẫu trên POS (49 = áo bóng rổ trắng B2)
    _say("mẫu 49 size XL sđt 0901234567 đc 12 phan đăng lưu, phường đức nhuận, hcm")
    t = tg[-1]["text"]
    assert "XEM TRƯỚC ĐƠN PANCAKE" in t and "Còn thiếu" not in t and "B2" in t


def test_existing_pos_order_same_phone_no_button(graph, fake, tg):
    """Chạy thử chat thật 22/12: đơn #7950 đã lên rồi mà bản xem trước vẫn có nút lên đơn."""
    import time
    now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() - 3600))
    fake.pos_orders.append({"id": 7950, "status": 0, "inserted_at": now, "bill_full_name": "Dương Hoàng Nghiệp",
                            "bill_phone_number": "0900000452", "shipping_address": {"phone_number": "0900000452"}})
    _tap(f"lendon_{NGHIEP}")
    _say("6, 14")
    t = tg[-1]["text"]
    assert "XEM TRƯỚC ĐƠN PANCAKE" in t and "POS đã có đơn #7950 cùng SĐT" in t and tg[-1]["kb"] is None
    assert fake.posts == []


def test_unknown_name_and_help(graph, fake, tg):
    _say("lên đơn Zzz Không Có")
    assert "Không tìm thấy khách tên <b>Zzz Không Có</b>" in tg[-1]["text"]
    _say("lên đơn")
    assert "lên đơn [tên khách]" in tg[-1]["text"]


def test_other_commands_still_work(graph, fake, tg, monkeypatch):
    seen = []

    async def fake_report(chat_id, period, message_id=None):
        seen.append(period)
        return True

    async def fake_manual(text, chat_id):
        seen.append("manual")
        return True
    monkeypatch.setattr(telegram_service, "send_period_report", fake_report)
    monkeypatch.setattr(telegram_service, "handle_manual_order_command", fake_manual)
    _say("lên đơn Thắng")  # tên có chữ "thang": không phải báo cáo tháng
    assert seen == [] and "Không tìm thấy khách tên <b>Thắng</b>" in tg[-1]["text"]
    _say("tháng này")
    _say("chốt đơn 0901234567 300k 2 áo size L 12 Lê Lợi, Q1, HCM")  # /don cũ vẫn như cũ
    assert seen == ["month", "manual"]
    # đang chờ bổ sung mà anh gõ "mẫu mới" thì vẫn là quản lý mẫu mới
    _tap(f"lendon_{NGHIEP}")
    called = []

    async def fake_models(chat_id=None):
        called.append(1)
        return True
    monkeypatch.setattr(telegram_service, "send_model_management_info", fake_models)
    _say("mẫu mới")
    assert called == [1]
