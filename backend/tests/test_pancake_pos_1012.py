"""Lên đơn Pancake POS từ đơn chatbot (kyle 10/12). Pancake giả bằng httpx.MockTransport, không gọi mạng thật."""
import asyncio
import json
import os
import sys

import httpx
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings
from app.services import pancake_pos_service as pos
from app.services import telegram_service

KEY = "k-secret-test-123"


def _var(vid, prod, mau, size, field="Mẫu", price=199000, hidden=False):
    return {"id": vid, "product_id": f"p-{prod}", "display_id": f"{prod}{size}{mau}", "retail_price": price,
            "is_hidden": hidden, "fields": [{"name": field, "value": str(mau)}, {"name": "Size", "value": size}],
            "product": {"display_id": prod, "name": pos.PRODUCT_LABEL.get(prod, prod)}}


VARIATIONS = [
    _var("v-ag-l48", "AG", 48, "L"), _var("v-ag-l49", "AG", 49, "L"), _var("v-ag-m46", "AG", 46, "M"),
    _var("v-ag-xl45", "AG", 45, "XL"), _var("v-ag-xl46", "AG", 46, "XL"), _var("v-ag-xl49", "AG", 49, "XL"),
    {**_var("v-ayl-xl10", "AYL", "10", "XL", field="Mẫu Mã"), "display_id": "AYLXL10"},
    _var("v-qcb-l4", "QCB", 4, "L", price=150000), _var("v-ar-m3", "AR", 3, "M"),
]
PROV_OLD = [{"id": "701", "name": "Hồ Chí Minh", "new_id": "84_VN179"},
            {"id": "713", "name": "Đồng Nai", "new_id": "84_VN175"},
            {"id": "223", "name": "Bắc Ninh", "new_id": "84_VN102"},
            {"id": "101", "name": "Hà Nội", "new_id": "84_VN101"}]
PROV_NEW = [{"id": "84_VN179", "name": "Hồ Chí Minh"}, {"id": "84_VN175", "name": "Đồng Nai"},
            {"id": "84_VN102", "name": "Bắc Ninh"}, {"id": "84_VN101", "name": "Hà Nội"}]
DISTRICTS = {
    "701": [{"id": "70101", "name": "Quận 1"}, {"id": "70109", "name": "Quận 5"}, {"id": "70115", "name": "Quận Gò Vấp"},
            {"id": "70120", "name": "Thành phố Thủ Đức"}],
    "713": [{"id": "71301", "name": "Thành phố Biên Hòa"}, {"id": "71305", "name": "Huyện Trảng Bom"}],
    "223": [{"id": "22301", "name": "Thành phố Bắc Ninh"}],
    "101": [{"id": "10101", "name": "Quận Ba Đình"}],
}
COMMUNES = {
    ("701", "70101"): [{"id": "7010101", "name": "Phường Bến Nghé"}, {"id": "7010102", "name": "Phường Bến Thành"}],
    ("701", "70109"): [{"id": "7010910", "name": "Phường 10"}, {"id": "7010917", "name": "Phường 9"}],
    ("701", "70115"): [{"id": "7011505", "name": "Phường 05"}, {"id": "7011510", "name": "Phường 10"}],
    ("713", "71301"): [{"id": "7130101", "name": "Phường Tân Mai"}, {"id": "7130102", "name": "Phường Tân Hiệp"}],
    ("223", "22301"): [{"id": "2230101", "name": "Phường Vũ Ninh"}],
    ("84_VN179", "new"): [{"id": "84_VN17901", "name": "Phường Sài Gòn"}, {"id": "84_VN17902", "name": "Phường Bến Thành"},
                          {"id": "84_VN17903", "name": "Phường Gò Vấp"}],
    ("84_VN175", "new"): [{"id": "84_VN17501", "name": "Phường Trấn Biên"}],
}


class FakePancake:
    def __init__(self):
        self.posts = []
        self.fail_post = None  # None | "timeout" | int error code
        self.pos_orders = []  # đơn đã có trên POS (GET /orders)
        self.key_seen = set()

    def handler(self, request: httpx.Request) -> httpx.Response:
        q = dict(request.url.params)
        self.key_seen.add(q.get("api_key"))
        path = request.url.path.replace("/api/v1", "")
        ok = lambda data, **kw: httpx.Response(200, json={"success": True, "data": data, **kw})
        if path.endswith("/products/variations"):
            return ok(VARIATIONS, total_pages=1)
        if path.endswith("/warehouses"):
            return ok([{"id": "wh-def", "name": "Kho mặc định"}, {"id": "wh-p4", "name": "kho st p4"}])
        if path == "/geo/provinces":
            return ok(PROV_NEW if q.get("is_new") else PROV_OLD)
        if path == "/geo/districts":
            return ok(DISTRICTS.get(q.get("province_id"), []))
        if path == "/geo/communes":
            k = (q.get("province_id"), "new" if q.get("is_new") else q.get("district_id"))
            return ok(COMMUNES.get(k, []))
        if path.endswith("/orders") and request.method == "GET":
            return ok(self.pos_orders)
        if path.endswith("/orders") and request.method == "POST":
            if self.fail_post == "timeout":
                raise httpx.ReadTimeout("timeout", request=request)
            if isinstance(self.fail_post, int):
                return httpx.Response(400, json={"success": False, "error_code": self.fail_post,
                                                 "message": f"bad key {KEY}"})
            body = json.loads(request.content)
            self.posts.append(body)
            price = {v["id"]: v["retail_price"] for v in VARIATIONS}
            total = sum(price[i["variation_id"]] * i["quantity"] for i in body["items"])
            # như POS thật (đơn test #7926): after_sub_discount đã gồm ship và bằng thu hộ
            after = total - body["total_discount"] + body["shipping_fee"]
            return ok({"id": 7910 + len(self.posts), "total_price_after_sub_discount": after, "cod": after})
        return httpx.Response(404, json={"success": False, "message": "not found"})


@pytest.fixture
def fake(monkeypatch):
    f = FakePancake()
    monkeypatch.setattr(settings, "PANCAKE_API_KEY", KEY)
    monkeypatch.setattr(settings, "PANCAKE_SHOP_ID", "20000359")
    monkeypatch.setattr(settings, "PANCAKE_POS_MODE", "button")
    monkeypatch.setattr(settings, "PANCAKE_CODE_MAP", "")
    monkeypatch.setattr(pos, "_transport", httpx.MockTransport(f.handler))
    pos.clear_cache()
    pos._locks.clear()
    yield f
    pos.clear_cache()


def _save(items, addr="36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà, Đồng Nai", phone="0901234567", name="Anh Test"):
    from app.services.order_service import save_order
    n = sum(int(i.split()[0]) if i.split()[0].isdigit() else 1 for i in items)
    return save_order({"ten_khach_hang": name, "danh_sach_mon": items, "so_luong": n,
                       "tong_tien": pos.combo_goods_price(n) + (30000 if n == 1 else 0),
                       "so_dien_thoai": phone, "dia_chi": addr, "sender_id": "", "force_new": True})


# ------------------------------------------------------------------ đọc món
def test_parse_items_bot_and_manual_formats():
    it = pos.parse_items(["2 áo 46 size M", "quần Q4 size L", "áo B1 size L", "áo YL10 size XL"])
    assert [(i["code"], i["kind"], i["size"], i["qty"]) for i in it] == [
        ("46", "ao", "M", 2), ("Q4", "quan", "L", 1), ("B1", "ao", "L", 1), ("YL10", "ao", "XL", 1)]
    # /don gõ tay: "2 áo mẫu 45 46 size XL" = mỗi mẫu 1 áo
    it = pos.parse_items("2 áo mẫu 45 46 size XL")
    assert [(i["code"], i["qty"], i["size"]) for i in it] == [("45", 1, "XL"), ("46", 1, "XL")]
    assert pos.parse_items("áo 48 (L)")[0]["size"] == "L"
    assert pos.parse_items("2 áo size L")[0]["problem"] == "không rõ mã mẫu"


def test_code_target_and_custom_map(monkeypatch):
    assert pos.code_target("48") == ("AG", 48)
    assert pos.code_target("YL10") == ("AYL", 10)
    assert pos.code_target("Q4", "quan") == ("QCB", 4)
    assert pos.code_target("R3") == ("AR", 3)
    assert pos.code_target("B2") == ("AG", 49)  # kyle lên đơn tay #7925: áo bóng rổ trắng = AG mẫu 49
    assert pos.code_target("B1") == ("AG", 48)  # #7908: kyle ghi B1 = AG mẫu 48
    assert pos.code_target("B3") is None
    monkeypatch.setattr(settings, "PANCAKE_CODE_MAP", "B1=BR:1, B2=BR:2")
    assert pos.code_target("b2") == ("BR", 2)


# ------------------------------------------------------------------ địa chỉ
@pytest.mark.parametrize("addr,fmt,ids,street", [
    ("36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà, Đồng Nai", "old", ("713", "71301", "7130101"), "36 Nguyễn Văn Cừ"),
    ("12 Lê Lợi, phường Bến Nghé, quận 1, tp hcm", "old", ("701", "70101", "7010101"), "12 Lê Lợi"),
    ("45 Quang Trung, p5, Gò Vấp, Sài Gòn", "old", ("701", "70115", "7011505"), "45 Quang Trung"),
    ("Vũ Ninh, TP Bắc Ninh, Bắc Ninh", "old", ("223", "22301", "2230101"), ""),
    # kiểu mới sau sáp nhập: phường + thành phố, không có quận
    ("88 Lê Lai, phường Bến Thành, TP Hồ Chí Minh", "new", ("84_VN179", "", "84_VN17902"), "88 Lê Lai"),
    ("12 Hai Bà Trưng, phường Gò Vấp, HCM", "new", ("84_VN179", "", "84_VN17903"), "12 Hai Bà Trưng"),
])
def test_resolve_address(fake, addr, fmt, ids, street):
    r = asyncio.run(pos.resolve_address(addr))
    assert r["format"] == fmt, r
    assert (r["province_id"], r["district_id"], r["commune_id"]) == ids, r
    assert r["missing"] == []
    assert r["address"] == street


def test_no_street_part_leaves_address_empty(fake):
    r = asyncio.run(pos.resolve_address("phường Tân Mai, Biên Hoà, Đồng Nai"))
    assert r["commune_id"] == "7130101" and r["address"] == ""
    assert r["full_address"] == "Phường Tân Mai, Thành phố Biên Hòa, Đồng Nai"


def test_resolve_address_partial(fake):
    r = asyncio.run(pos.resolve_address("99 Ấp 3, Trảng Bom, Đồng Nai"))
    assert (r["province_id"], r["district_id"], r["commune_id"]) == ("713", "71305", "")
    assert r["missing"] == ["phường/xã"]
    r = asyncio.run(pos.resolve_address("5 lê lợi q1"))  # không ghi tỉnh nhưng có quận 1: HCM (đơn thật 10/12)
    assert r["province_id"] == "701" and r["district_id"] == "70101" and r["missing"] == ["phường/xã"]
    r = asyncio.run(pos.resolve_address("5 lê lợi"))  # không có tỉnh, không có quận: để chủ shop sửa trên POS
    assert r["province_id"] == "" and "tỉnh/thành" in r["missing"]


# ------------------------------------------------------------------ dựng đơn
def test_preview_two_shirts_combo_and_payload(fake):
    o = _save(["áo 48 size L", "áo 49 size L"])
    pv = asyncio.run(pos.build_preview(o))
    assert pv["ok"] and pv["problems"] == []
    p = pv["payload"]
    assert [(i["variation_id"], i["quantity"]) for i in p["items"]] == [("v-ag-l48", 1), ("v-ag-l49", 1)]
    assert p["total_discount"] == 2 * 199000 - 300000
    assert p["shipping_fee"] == 0 and p["is_free_shipping"] is True
    assert pv["cod"] == 300000
    assert p["warehouse_id"] == "wh-p4"
    assert p["bill_phone_number"] == "0901234567" and p["bill_full_name"] == "Anh Test"
    sa = p["shipping_address"]
    assert (sa["province_id"], sa["district_id"], sa["commune_id"]) == ("713", "71301", "7130101")
    assert sa["address"] == "36 Nguyễn Văn Cừ"
    assert o["id"] in p["note"] and p["status"] == 0
    msg = pos.format_preview(o, pv)
    assert "AGL48" in msg and "thu hộ <b>300k</b>" in msg and "Phường Tân Mai" in msg
    assert fake.posts == []  # xem trước không tạo đơn


def test_preview_one_item_has_ship_and_qty(fake):
    o = _save(["áo 48 size L"])
    pv = asyncio.run(pos.build_preview(o))
    assert pv["payload"]["shipping_fee"] == 30000 and pv["payload"]["is_free_shipping"] is False
    assert pv["payload"]["total_discount"] == 49000 and pv["cod"] == 180000
    o = _save(["2 áo 46 size M", "quần Q4 size L"], phone="0907654321")
    pv = asyncio.run(pos.build_preview(o))
    assert [(i["variation_id"], i["quantity"]) for i in pv["payload"]["items"]] == [("v-ag-m46", 2), ("v-qcb-l4", 1)]
    assert pv["payload"]["total_discount"] == 2 * 199000 + 150000 - 400000 and pv["cod"] == 400000


def test_basketball_shirt_missing_on_pos_blocks_order(fake):
    o = _save(["áo B3 size L", "áo 48 size L"], phone="0911111111")
    pv = asyncio.run(pos.build_preview(o))
    assert not pv["ok"]
    assert "áo bóng rổ B3" in pv["problems"][0]
    assert pos.preview_keyboard(o["id"], pv["ok"])["inline_keyboard"][0][0]["callback_data"] == f"pos_re_{o['id']}"
    res = asyncio.run(pos.create_order(o["id"]))
    assert not res["ok"] and fake.posts == []


def test_size_missing_on_pos(fake):
    o = _save(["áo 48 size S"], phone="0922222222")
    pv = asyncio.run(pos.build_preview(o))
    assert not pv["ok"] and "AG mẫu 48 size S" in pv["problems"][0]


# ------------------------------------------------------------------ đơn khách thật 10/12 (đã đổi số nhà, SĐT)
def test_real_order_1012_white_basketball_p9_q5(fake):
    """Khách QC 10/12: áo trắng B2 XL, địa chỉ "…Nguyễn Tri Phương p9/q5" không ghi tỉnh. Kyle lên tay #7925:
    AG mẫu 49 size XL, HCM / Quận 5 / Phường 9, thu hộ 180k."""
    o = _save(["1 áo B2 size XL"], phone="0907070707", addr="12/3 Nguyễn Tri Phương p9/q5")
    pv = asyncio.run(pos.build_preview(o))
    assert pv["ok"], pv["problems"]
    assert [(i["variation_id"], i["quantity"]) for i in pv["payload"]["items"]] == [("v-ag-xl49", 1)]
    sa = pv["payload"]["shipping_address"]
    assert (sa["province_id"], sa["district_id"], sa["commune_id"]) == ("701", "70109", "7010917")
    assert sa["address"] == "12/3 Nguyễn Tri Phương"
    assert pv["cod"] == 180000 and pv["payload"]["shipping_fee"] == 30000
    txt = pos.format_preview(o, pv)
    assert "Phường 9, Quận 5, Hồ Chí Minh ✅" in txt and "suy ra từ quận" in txt and "mẫu 49 size XL" in txt


def test_b1_b2_like_order_7908(fake):
    """Đơn bot 05/12 "Áo B1, B2 (size L)" -> kyle lên #7908 = AGL48 + AGL49, 300k freeship."""
    o = _save(["áo B1 size L", "áo B2 size L"], phone="0908080808")
    pv = asyncio.run(pos.build_preview(o))
    assert pv["ok"] and sorted(i["variation_id"] for i in pv["payload"]["items"]) == ["v-ag-l48", "v-ag-l49"]
    assert pv["cod"] == 300000 and pv["payload"]["shipping_fee"] == 0


@pytest.mark.parametrize("addr,ids", [
    ("5 lê lợi q1", ("701", "70101", "")),
    ("45 Quang Trung p10 Gò Vấp", ("701", "70115", "7011510")),
    ("12 Trần Phú p9", ("", "", "")),            # không có quận: không đoán tỉnh
    ("12 Trần Phú q 13", ("", "", "")),          # không có quận 13
])
def test_guess_city_only_with_district(fake, addr, ids):
    r = asyncio.run(pos.resolve_address(addr))
    assert (r["province_id"], r["district_id"], r["commune_id"]) == ids
    assert bool(r.get("guessed_province")) == bool(ids[0])


# ------------------------------------------------------------------ tạo đơn
def test_create_order_once(fake):
    o = _save(["áo 48 size L", "áo 49 size L"], phone="0933333333")
    res = asyncio.run(pos.create_order(o["id"]))
    assert res["ok"] and res["pancake_id"] == "7911" and "#7911" in res["text"] and "⚠️" not in res["text"]
    assert len(fake.posts) == 1
    from app.services.order_service import get_order_by_id
    assert get_order_by_id(o["id"])["pancake_order_id"] == "7911"
    again = asyncio.run(pos.create_order(o["id"]))
    assert again["ok"] and again.get("already") and len(fake.posts) == 1


def test_single_item_with_ship_no_false_warning(fake):
    """Đơn test thật #7926 (10/12): 1 áo, POS trả after_sub_discount 180k = 150k + 30k ship. Không được báo lệch."""
    o = _save(["áo 48 size L"], phone="0961616161")
    res = asyncio.run(pos.create_order(o["id"]))
    assert res["ok"] and "thu hộ 180k" in res["text"] and "⚠️" not in res["text"]
    assert fake.posts[0]["shipping_fee"] == 30000 and fake.posts[0]["total_discount"] == 49000


def test_real_mismatch_still_warns(fake, monkeypatch):
    o = _save(["áo 48 size L"], phone="0962626262")
    real = fake.handler

    def wrong_total(req):
        r = real(req)
        if req.method == "POST":
            return httpx.Response(200, json={"success": True, "data": {"id": 7999, "total_price_after_sub_discount": 229000,
                                                                      "cod": 229000}})
        return r
    monkeypatch.setattr(pos, "_transport", httpx.MockTransport(wrong_total))
    res = asyncio.run(pos.create_order(o["id"]))
    assert res["ok"] and "⚠️ POS tính tổng 229k, bot tính 180k" in res["text"] and "thu hộ 229k" in res["text"]


def test_existing_pos_order_same_phone_blocks_duplicate(fake):
    """kyle 12/12: đơn đã lên POS (tay hoặc từ máy khác) mà bấm nút lần nữa thì không tạo trùng. Đơn đã hủy thì được."""
    import datetime as _dt
    utc = _dt.datetime.now(_dt.timezone.utc)
    now = utc.strftime("%Y-%m-%dT%H:%M:%S")
    old = (utc - _dt.timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%S")
    o = _save(["áo 48 size L"], phone="0977123456")
    fake.pos_orders = [{"id": 8001, "status": 6, "inserted_at": now, "bill_phone_number": "0977123456"},
                       {"id": 7001, "status": 3, "inserted_at": old, "bill_phone_number": "0977123456"},
                       {"id": 8002, "status": 1, "inserted_at": now, "bill_phone_number": "0988000111"}]
    res = asyncio.run(pos.create_order(o["id"]))
    assert res["ok"] and len(fake.posts) == 1  # chỉ có đơn đã hủy / đơn cũ 5 ngày / SĐT khác: vẫn tạo
    o2 = _save(["áo 49 size L"], phone="0977654321")
    fake.pos_orders.append({"id": 8003, "status": 0, "inserted_at": now,
                            "shipping_address": {"phone_number": "+84977654321"}})
    res2 = asyncio.run(pos.create_order(o2["id"]))
    assert not res2["ok"] and res2.get("duplicate") and "#8003" in res2["text"] and len(fake.posts) == 1


def test_double_tap_creates_one_order(fake):
    o = _save(["áo 48 size L", "áo 49 size L"], phone="0944444444")

    async def both():
        return await asyncio.gather(pos.create_order(o["id"]), pos.create_order(o["id"]))
    a, b = asyncio.run(both())
    assert a["ok"] and b["ok"] and len(fake.posts) == 1


def test_errors_are_vietnamese_and_hide_key(fake):
    o = _save(["áo 48 size L"], phone="0955555555")
    fake.fail_post = 114
    res = asyncio.run(pos.create_order(o["id"]))
    assert not res["ok"] and "giới hạn IP" in res["text"] and KEY not in res["text"]
    # mất mạng giữa chừng: không gửi lại để tránh đơn trùng
    fake.fail_post = "timeout"
    res = asyncio.run(pos.create_order(o["id"]))
    assert not res["ok"]
    fake.fail_post = None
    res = asyncio.run(pos.create_order(o["id"]))
    assert not res["ok"] and "tránh trùng" in res["text"] and fake.posts == []


def test_disabled_without_keys(monkeypatch):
    monkeypatch.setattr(settings, "PANCAKE_API_KEY", "")
    assert not pos.enabled()
    pos.schedule_new_order({"id": "ORD-x"})  # không làm gì, không lỗi
    monkeypatch.setattr(settings, "PANCAKE_API_KEY", "k")
    monkeypatch.setattr(settings, "PANCAKE_SHOP_ID", "1")
    monkeypatch.setattr(settings, "PANCAKE_POS_MODE", "off")
    assert not pos.enabled()


# ------------------------------------------------------------------ Telegram
@pytest.fixture
def tg(monkeypatch):
    sent = []

    async def fake_send(text, parse_mode="HTML", reply_markup=None, chat_id=None):
        sent.append({"text": text, "kb": reply_markup, "edit": False})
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


def test_new_order_sends_preview_with_button_then_tap_creates(fake, tg):
    o = _save(["áo 48 size L", "áo 49 size L"], phone="0966666666")
    asyncio.run(pos.on_new_order(o))
    assert len(tg) == 1 and "XEM TRƯỚC ĐƠN PANCAKE" in tg[0]["text"]
    btn = tg[0]["kb"]["inline_keyboard"][0][0]
    assert btn["text"] == "📦 Lên đơn Pancake" and btn["callback_data"] == f"pos_ok_{o['id']}"
    assert fake.posts == []  # chưa bấm thì chưa tạo
    upd = {"update_id": 55501, "callback_query": {"id": "cb1", "data": btn["callback_data"],
                                                  "from": {"id": 999}, "message": {"message_id": 7, "chat": {"id": 999}}}}
    asyncio.run(telegram_service.handle_telegram_update(upd))
    assert len(fake.posts) == 1
    assert tg[-1]["edit"] and "Đã lên đơn Pancake" in tg[-1]["text"] and tg[-1]["kb"] is None


def test_callback_from_stranger_is_ignored(fake, tg):
    o = _save(["áo 48 size L"], phone="0977777777")
    upd = {"update_id": 55502, "callback_query": {"id": "cb2", "data": f"pos_ok_{o['id']}",
                                                  "from": {"id": 123}, "message": {"message_id": 8, "chat": {"id": 123}}}}
    asyncio.run(telegram_service.handle_telegram_update(upd))
    assert fake.posts == []


def test_auto_mode_creates_without_tap(fake, tg, monkeypatch):
    monkeypatch.setattr(settings, "PANCAKE_POS_MODE", "auto")
    o = _save(["áo 48 size L", "áo 49 size L"], phone="0988888888")
    asyncio.run(pos.on_new_order(o))
    assert len(fake.posts) == 1 and "Đã lên đơn Pancake" in tg[-1]["text"]
    # đơn có món chưa khớp: auto vẫn chỉ xem trước, không tạo
    o2 = _save(["áo 47 size L"], phone="0988888899")
    asyncio.run(pos.on_new_order(o2))
    assert len(fake.posts) == 1 and "chưa lên được Pancake" in tg[-1]["text"]


def test_pos_command_lists_today_orders(fake, tg):
    o = _save(["áo 48 size L"], phone="0999999999")
    upd = {"update_id": 55503, "message": {"chat": {"id": 999}, "text": "/pos"}}
    asyncio.run(telegram_service.handle_telegram_update(upd))
    assert "ĐƠN BOT HÔM NAY" in tg[-1]["text"] and o["id"] in tg[-1]["text"]
    upd = {"update_id": 55504, "message": {"chat": {"id": 999}, "text": f"/pos {o['id']}"}}
    asyncio.run(telegram_service.handle_telegram_update(upd))
    assert "XEM TRƯỚC" in tg[-1]["text"] and tg[-1]["kb"]["inline_keyboard"][0][0]["callback_data"] == f"pos_ok_{o['id']}"


def test_bot_order_triggers_preview(fake, tg):
    """Bot tự chốt (tao_don_hang) -> tin báo đơn như cũ + tin xem trước Pancake chạy nền."""
    from app.tools.business_rules import tao_don_hang

    async def run():
        res = await tao_don_hang(danh_sach_mon=["áo 48 size L", "áo 49 size L"], so_luong=2, tong_tien=300000,
                                 so_dien_thoai="0912121212", dia_chi="12 Lê Lợi, phường Bến Nghé, quận 1, tp hcm",
                                 ten_khach_hang="Khách Bot")
        for _ in range(20):
            await asyncio.sleep(0.01)
        return res
    res = asyncio.run(run())
    assert res["success"]
    texts = [m["text"] for m in tg]
    assert any("ĐƠN HÀNG MỚI" in t for t in texts)
    assert any("XEM TRƯỚC ĐƠN PANCAKE" in t and "Phường Bến Nghé" in t for t in texts)
    assert fake.posts == []
