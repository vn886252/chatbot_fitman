"""
So đơn bot dựng từ dữ liệu khách THẬT với đơn kyle đã lên tay trên POS (kyle 10/12). Chạy trên máy kyle:
    set PANCAKE_API_KEY=... & set PANCAKE_SHOP_ID=...   (đọc từ marketing\\.env, không in ra)
    python scripts/pancake_real_order_check.py --order duong_dan_don.json
        -> CHỈ GET: xem trước đơn bot sẽ lên + tìm đơn cùng SĐT trên POS + so từng phần
    python scripts/pancake_real_order_check.py --order duong_dan_don.json --create
        -> như trên, rồi TẠO đơn (trạng thái Mới) chỉ khi: khớp đủ món, đủ tỉnh/quận/phường, POS chưa có đơn
           cùng SĐT trong 2 ngày (chưa hủy). Mỗi SĐT tạo 1 lần (file pancake_created_<sđt>.done).
    python scripts/pancake_real_order_check.py --cancel-test 7926
        -> hủy 1 đơn TEST (chỉ khi tên bắt đầu "TEST CHATBOT" và đang ở trạng thái Mới)
    python scripts/pancake_real_order_check.py --add-note 7934 "1m80 82kg. Sang tuần giao giờ hành chính."
        -> thêm chữ vào ghi chú 1 đơn bot tạo (ghi chú có "Chatbot ORD-"), chỉ khi đơn còn Mới / Đã xác nhận;
           giữ nguyên ghi chú cũ, đọc lại sau khi sửa
File đơn (json): {"ten_khach_hang": "...", "so_dien_thoai": "...", "dia_chi": "...", "danh_sach_mon": ["1 áo B2 size XL"]}
Không tạo đơn, không đụng orders.json, không gửi Telegram/Facebook, không in khoá.
"""
import argparse
import asyncio
import html
import json
import os
import re
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.services import pancake_pos_service as pos  # noqa: E402

settings.PANCAKE_API_KEY = os.environ.get("PANCAKE_API_KEY", "")
settings.PANCAKE_SHOP_ID = os.environ.get("PANCAKE_SHOP_ID", "")
if not settings.PANCAKE_API_KEY or not settings.PANCAKE_SHOP_ID:
    sys.exit("Thiếu PANCAKE_API_KEY / PANCAKE_SHOP_ID trong biến môi trường")
SHOP = settings.PANCAKE_SHOP_ID

_real_request = pos._request
_allowed_put = set()


async def _guarded(method, path, params=None, body=None, timeout=20.0):
    if method != "GET" and (method, path) not in _allowed_put:
        raise RuntimeError(f"CHỈ ĐỌC: chặn {method} {path}")
    return await _real_request(method, path, params, body, timeout)

pos._request = _guarded


def plain(t):
    return html.unescape(re.sub(r"<[^>]+>", "", t or ""))


def digits(s):
    return re.sub(r"\D", "", str(s or ""))


def _data(d):
    return d.get("data") if isinstance(d.get("data"), dict) else d


async def get_order(oid):
    return _data(await pos._request("GET", f"/shops/{SHOP}/orders/{oid}"))


async def find_orders_by_phone(phone):
    want = digits(phone)[-9:]
    found, seen = [], set()

    def hit(o):
        sa = o.get("shipping_address") or {}
        return want and (want in digits(o.get("bill_phone_number")) or want in digits(sa.get("phone_number")))

    tries = [{"search": digits(phone), "page_size": 50, "page_number": 1}] + \
            [{"page_size": 100, "page_number": n} for n in (1, 2, 3)]
    for params in tries:
        try:
            d = await pos._request("GET", f"/shops/{SHOP}/orders", params=params)
        except pos.PancakeError as e:
            print("  (không đọc được danh sách đơn:", e.vi(), ")")
            continue
        rows = d.get("data") if isinstance(d.get("data"), list) else []
        for o in rows:
            if hit(o) and o.get("id") not in seen:
                seen.add(o.get("id"))
                found.append(o)
        if found:
            break
    return found


def summarize_pos_order(o, var_by_id):
    sa = o.get("shipping_address") or {}
    items = []
    for it in o.get("items") or []:
        vi = it.get("variation_info") or {}
        v = var_by_id.get(it.get("variation_id")) or {}
        prod = (v.get("product") or {})
        items.append({"qty": it.get("quantity"), "variation_id": it.get("variation_id"),
                      "variation_display_id": vi.get("display_id") or v.get("display_id"),
                      "product_display_id": prod.get("display_id"), "product_name": vi.get("name") or prod.get("name"),
                      "fields": vi.get("fields") or v.get("fields"), "retail_price": vi.get("retail_price")})
    addr = {k: v for k, v in sa.items() if any(x in k for x in ("address", "province", "district", "commune", "name", "phone"))}
    return {"id": o.get("id"), "inserted_at": o.get("inserted_at"), "status": o.get("status"),
            "status_name": o.get("status_name"), "bill_full_name": o.get("bill_full_name"),
            "bill_phone_number": o.get("bill_phone_number"), "items": items, "shipping_address": addr,
            "total_price": o.get("total_price"), "total_discount": o.get("total_discount"),
            "shipping_fee": o.get("shipping_fee"), "cod": o.get("cod"),
            "total_price_after_sub_discount": o.get("total_price_after_sub_discount"), "note": o.get("note"),
            "page_id": o.get("page_id"), "order_sources_name": o.get("order_sources_name")}


async def check(order_path, create=False):
    with open(order_path, encoding="utf-8") as f:
        order = json.load(f)
    order.setdefault("id", "ORD-KIEMTRA")
    order.setdefault("sender_id", "")
    variations = await pos.get_variations()
    var_by_id = {v.get("id"): v for v in variations}

    print("== 1. ĐƠN BOT SẼ LÊN (xem trước, không tạo) ==")
    pv = await pos.build_preview(order)
    print(plain(pos.format_preview(order, pv)))
    a = pv["address"]
    print("bot địa chỉ:", json.dumps({k: a.get(k) for k in ("address", "full_address", "province_id", "province_name",
                                                           "district_id", "district_name", "commune_id",
                                                           "commune_name", "missing")}, ensure_ascii=False))
    print("bot món:", json.dumps([{k: it.get(k) for k in ("text", "variation_code", "variation_id", "product_name",
                                                          "mau", "size", "qty", "problem")} for it in pv["items"]],
                                 ensure_ascii=False))
    print("bot tiền: hàng", pv["goods"], "ship", pv["ship"], "giảm", pv["discount"], "thu hộ", pv["cod"])

    print("\n== 2. ĐƠN CÙNG SĐT TRÊN POS (kyle lên tay) ==")
    orders = await find_orders_by_phone(order.get("so_dien_thoai"))
    if not orders:
        print("Không thấy đơn nào cùng SĐT trong 300 đơn gần nhất.")
        if create:
            await do_create(order, pv)
        return
    for o in orders[:3]:
        print(json.dumps(summarize_pos_order(o, var_by_id), ensure_ascii=False, indent=1))

    print("\n== 3. SO SÁNH VỚI ĐƠN MỚI NHẤT ==")
    k = summarize_pos_order(orders[0], var_by_id)
    sa = (orders[0].get("shipping_address") or {})
    bot_vars = sorted(str(it.get("variation_id")) for it in pv["items"] if not it.get("problem"))
    kyle_vars = sorted(str(it["variation_id"]) for it in k["items"])
    print("món:", "KHỚP" if bot_vars and bot_vars == kyle_vars else "KHÁC",
          "| bot", [it.get("variation_code") or it.get("problem") for it in pv["items"]],
          "| kyle", [(it["product_display_id"], it["variation_display_id"], it["fields"]) for it in k["items"]])
    for part in ("province", "district", "commune"):
        b = a.get(f"{part}_id") or ""
        kv = {kk: vv for kk, vv in sa.items() if kk.startswith(part) or kk.startswith(f"new_{part}")}
        same = bool(b) and b in [str(x) for x in kv.values()]
        print(f"{part}:", "KHỚP" if same else ("bot bỏ trống" if not b else "KHÁC"), "| bot", b, a.get(f"{part}_name"),
              "| kyle", kv)
    print("thu hộ:", "KHỚP" if k["cod"] == pv["cod"] else "KHÁC", "| bot", pv["cod"], "| kyle", k["cod"])
    print("ship:", "bot", pv["ship"], "| kyle", k["shipping_fee"], "| giảm: bot", pv["discount"], "| kyle", k["total_discount"])
    if create:
        await do_create(order, pv)


async def do_create(order, pv):
    print("\n== 4. TẠO ĐƠN ==")
    done = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"pancake_created_{digits(order.get('so_dien_thoai'))}.done")
    if os.path.exists(done):
        print("Đã tạo đơn cho SĐT này rồi:", open(done, encoding="utf-8").read().strip(), "-> không tạo lại.")
        return
    if not pv["ok"]:
        print("Không tạo: còn món chưa khớp:", pv["problems"])
        return
    if pv["address"].get("missing"):
        print("Không tạo: địa chỉ chưa khớp", pv["address"]["missing"])
        return
    from app.services import order_service
    order_service.get_order_by_id = lambda oid: dict(order) if oid == order["id"] else None
    patched = {}
    pos._order_patch = lambda oid, **f: patched.update(f)
    path = f"/shops/{SHOP}/orders"
    _allowed_put.add(("POST", path))
    try:
        res = await pos.create_order(order["id"])
    finally:
        _allowed_put.discard(("POST", path))
    print(plain(res["text"]))
    pid = res.get("pancake_id") or patched.get("pancake_order_id")
    if pid or patched.get("pancake_pending"):
        with open(done, "w", encoding="utf-8") as f:
            f.write(f"POS #{pid or '? (mất kết nối lúc gửi, xem trên POS)'}")
    if pid:
        print(json.dumps(summarize_pos_order(await get_order(pid), {}), ensure_ascii=False, indent=1))


async def cancel_test(oid):
    o = await get_order(oid)
    name = str(o.get("bill_full_name") or "")
    if not name.startswith("TEST CHATBOT"):
        sys.exit(f"Đơn #{oid} không phải đơn TEST của bot (tên '{name}'), không hủy.")
    if o.get("status") != 0:
        sys.exit(f"Đơn #{oid} không ở trạng thái Mới (status {o.get('status')} {o.get('status_name')}), không hủy.")
    path = f"/shops/{SHOP}/orders/{oid}"
    _allowed_put.add(("PUT", path))
    try:
        await pos._request("PUT", path, body={"status": 6})
    except pos.PancakeError as e:
        sys.exit(f"Pancake không cho hủy: {e.vi()} ({e})")
    after = await get_order(oid)
    print(f"Đơn #{oid}: status {after.get('status')} {after.get('status_name')}")


async def add_note(oid, extra):
    o = await get_order(oid)
    note = str(o.get("note") or "")
    if "Chatbot ORD-" not in note:
        sys.exit(f"Đơn #{oid} không phải đơn bot tạo (ghi chú không có 'Chatbot ORD-'), không sửa.")
    if o.get("status") not in (0, 1):
        sys.exit(f"Đơn #{oid} đang ở trạng thái {o.get('status')} {o.get('status_name')}, không sửa ghi chú.")
    extra = (extra or "").strip()
    if not extra or extra in note:
        print(f"Đơn #{oid}: ghi chú đã có, không sửa: {note}")
        return
    path = f"/shops/{SHOP}/orders/{oid}"
    _allowed_put.add(("PUT", path))
    try:
        await pos._request("PUT", path, body={"note": f"{extra} {note}".strip()})
    except pos.PancakeError as e:
        sys.exit(f"Pancake không cho sửa: {e.vi()} ({e})")
    finally:
        _allowed_put.discard(("PUT", path))
    after = await get_order(oid)
    print(f"Đơn #{oid}: status {after.get('status')} {after.get('status_name')}, ghi chú: {after.get('note')}")
    print("thu hộ:", after.get("cod"), "| địa chỉ:", (after.get("shipping_address") or {}).get("full_address"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--order")
    ap.add_argument("--cancel-test")
    ap.add_argument("--create", action="store_true")
    ap.add_argument("--add-note", nargs=2, metavar=("ID", "TEXT"))
    a = ap.parse_args()
    if a.add_note:
        asyncio.run(add_note(*a.add_note))
    elif a.cancel_test:
        asyncio.run(cancel_test(a.cancel_test))
    elif a.order:
        asyncio.run(check(a.order, create=a.create))
    else:
        ap.print_help()
