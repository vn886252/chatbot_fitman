"""
Tạo 1 ĐƠN TEST thật trên Pancake POS bằng đúng code bot dùng (kyle yêu cầu 10/12). Chạy trên máy kyle:
    set PANCAKE_API_KEY=... & set PANCAKE_SHOP_ID=...   (đọc từ marketing\\.env, không in ra)
    python scripts/pancake_test_order.py            -> chỉ xem trước (GET, không tạo gì)
    python scripts/pancake_test_order.py --create   -> tạo đúng 1 đơn TEST (trạng thái Mới)
Chỉ POST 1 lần: tạo xong ghi scripts/pancake_test_order.done, chạy lại sẽ dừng.
Không đụng orders.json, không gửi Telegram/Facebook, không in khoá.
"""
import argparse
import asyncio
import html
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.services import order_service  # noqa: E402
from app.services import pancake_pos_service as pos  # noqa: E402

settings.PANCAKE_API_KEY = os.environ.get("PANCAKE_API_KEY", "")
settings.PANCAKE_SHOP_ID = os.environ.get("PANCAKE_SHOP_ID", "")
if not settings.PANCAKE_API_KEY or not settings.PANCAKE_SHOP_ID:
    sys.exit("Thiếu PANCAKE_API_KEY / PANCAKE_SHOP_ID trong biến môi trường")

DONE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pancake_test_order.done")

ORDER = {
    "id": "ORD-TEST-" + time.strftime("%d%m-%H%M"),
    "ten_khach_hang": "TEST CHATBOT - HỦY ĐƠN NÀY",
    "so_dien_thoai": "0900000000",
    "dia_chi": "88 Lê Lai, phường Bến Thành, TP Hồ Chí Minh",
    "danh_sach_mon": ["1 áo B2 size XL"],
    "ghi_chu": "ĐƠN TEST CHATBOT, KHÔNG GIAO, anh hủy giúp em",
    "sender_id": "",
}
FALLBACK_ITEMS = ["1 áo 46 size L"]  # nếu POS chưa có B2 (mã ABR) thì thử bằng mẫu AG có sẵn


def plain(t: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", t or ""))


async def main(create: bool) -> None:
    pv = await pos.build_preview(ORDER)
    print("== XEM TRƯỚC (món B2 XL) ==")
    print(plain(pos.format_preview(ORDER, pv)))
    if not pv["ok"]:
        print("-> B2 chưa khớp POS:", pv["problems"])
        ORDER["danh_sach_mon"] = FALLBACK_ITEMS
        pv = await pos.build_preview(ORDER)
        print("== XEM TRƯỚC (món dự phòng", FALLBACK_ITEMS, ") ==")
        print(plain(pos.format_preview(ORDER, pv)))
    print("payload:", json.dumps({k: v for k, v in pv["payload"].items() if k != "items"}, ensure_ascii=False))
    print("items:", json.dumps(pv["payload"]["items"], ensure_ascii=False))
    if not create:
        print("Chưa tạo đơn (thêm --create để tạo).")
        return
    if os.path.exists(DONE):
        sys.exit(f"Đã tạo đơn test rồi ({open(DONE, encoding='utf-8').read().strip()}), không tạo lại.")
    if not pv["ok"]:
        sys.exit("Đơn chưa khớp đủ món, không tạo.")

    # create_order đọc đơn từ orders.json và ghi mã POS vào đó: thay bằng bản trong bộ nhớ.
    order_service.get_order_by_id = lambda oid: dict(ORDER) if oid == ORDER["id"] else None
    patched = {}
    pos._order_patch = lambda oid, **f: patched.update(f)

    res = await pos.create_order(ORDER["id"])
    print("== KẾT QUẢ TẠO ĐƠN ==")
    print(plain(res["text"]))
    pid = res.get("pancake_id") or patched.get("pancake_order_id")
    if patched.get("pancake_pending"):
        with open(DONE, "w", encoding="utf-8") as f:
            f.write(f"{ORDER['id']} mất kết nối lúc gửi, xem trên POS")
    if not res.get("ok") or not pid:
        return
    with open(DONE, "w", encoding="utf-8") as f:
        f.write(f"{ORDER['id']} -> POS #{pid}")

    print("== ĐỌC LẠI ĐƠN TRÊN POS ==")
    try:
        d = await pos._request("GET", f"/shops/{settings.PANCAKE_SHOP_ID}/orders/{pid}")
        o = d.get("data") if isinstance(d.get("data"), dict) else d
        sa = o.get("shipping_address") or {}
        keep = {k: o.get(k) for k in ("id", "system_id", "status", "status_name", "bill_full_name", "bill_phone_number",
                                      "total_price", "total_discount", "shipping_fee", "is_free_shipping",
                                      "total_price_after_sub_discount", "cod", "note", "warehouse_id")}
        keep["items"] = [{"display_id": (it.get("variation_info") or {}).get("display_id"),
                          "name": (it.get("variation_info") or {}).get("name"),
                          "qty": it.get("quantity"), "retail_price": (it.get("variation_info") or {}).get("retail_price")}
                         for it in (o.get("items") or [])]
        keep["shipping_address"] = {k: sa.get(k) for k in ("address", "full_address", "province_name",
                                                           "district_name", "commune_name", "province_id",
                                                           "district_id", "commune_id")}
        print(json.dumps(keep, ensure_ascii=False, indent=1))
    except pos.PancakeError as e:
        print("Không đọc lại được đơn:", e.vi())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--create", action="store_true")
    asyncio.run(main(ap.parse_args().create))
