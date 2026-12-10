"""
Thử phần lên đơn Pancake với dữ liệu POS THẬT nhưng KHÔNG tạo đơn (chỉ GET). Chạy trên máy kyle:
    set PANCAKE_API_KEY=... & set PANCAKE_SHOP_ID=...   (đọc từ marketing\\.env, không in ra)
    python scripts/pancake_dry_run.py [đường_dẫn_fb_orders_masked.json]
In: mã bot nào khớp biến thể POS nào, kho, địa chỉ mẫu dò ra tỉnh/quận/phường nào, đơn thử (payload) sẽ gửi.
"""
import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.services import pancake_pos_service as pos  # noqa: E402

settings.PANCAKE_API_KEY = os.environ.get("PANCAKE_API_KEY", "")
settings.PANCAKE_SHOP_ID = os.environ.get("PANCAKE_SHOP_ID", "")
if not settings.PANCAKE_API_KEY or not settings.PANCAKE_SHOP_ID:
    sys.exit("Thiếu PANCAKE_API_KEY / PANCAKE_SHOP_ID trong biến môi trường")

_real_request = pos._request


async def _get_only(method, path, params=None, body=None, timeout=20.0):
    if method != "GET":
        raise RuntimeError(f"DRY RUN: chặn {method} {path}")
    return await _real_request(method, path, params, body, timeout)

pos._request = _get_only

SAMPLE_ADDRESSES = [
    "36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà, Đồng Nai",
    "12 Lê Lợi, phường Bến Nghé, quận 1, tp hcm",
    "45 Quang Trung, p5, Gò Vấp, Sài Gòn",
    "Số 5 ngõ 10 Tôn Thất Tùng, Đống Đa, Hà Nội",
    "Thôn 3, xã Hòa Phú, huyện Hòa Vang, Đà Nẵng",
    "ấp 2, xã Phú An, Bến Cát, Bình Dương",
    "88 Lê Lai, phường Bến Thành, TP Hồ Chí Minh",
    "123 Trần Hưng Đạo, phường Sài Gòn, TP.HCM",
    "tổ 5, phường Trấn Biên, Đồng Nai",
    "Khóm 4, phường 7, TP Sóc Trăng, Sóc Trăng",
    "xã Đại Tâm, Mỹ Xuyên, Sóc Trăng",
    "47 Nguyễn Huệ, Phường 1, Thành phố Vĩnh Long, Vĩnh Long",
    "5 lê lợi q1",
]


def addr_line(r):
    return (f"[{r['format'] or '-'}] tỉnh={r['province_id']} {r['province_name']} | quận={r['district_id']} "
            f"{r['district_name']} | phường={r['commune_id']} {r['commune_name']} | đường='{r['address']}' "
            f"| thiếu={r['missing']}")


async def main(masked_path=None):
    print("== 1. MÃ BOT -> BIẾN THỂ POS ==")
    variations = await pos.get_variations()
    print(f"{len(variations)} biến thể")
    groups = [("áo số", [str(i) for i in range(1, 50)], ["S", "M", "L", "XL"]),
              ("YoungLA", [f"YL{i}" for i in range(1, 13)], ["S", "M", "L", "XL"]),
              ("RAW", [f"R{i}" for i in range(1, 10)], ["S", "M", "L", "XL"]),
              ("WOLF", [f"W{i}" for i in range(1, 8)], ["S", "M", "L", "XL"]),
              ("quần", [f"Q{i}" for i in range(1, 8)], ["M", "L", "XL"]),
              ("bóng rổ", ["B1", "B2"], ["S", "M", "L", "XL"])]
    for label, codes, sizes in groups:
        ok, miss, examples = 0, [], []
        for c in codes:
            tgt = pos.code_target(c, "quan" if c.startswith("Q") else "ao")
            if not tgt:
                miss += [f"{c}{s}" for s in sizes]
                continue
            prod, n = tgt
            for s in sizes:
                v = pos.find_variation(variations, prod, n, s)
                if v:
                    ok += 1
                    if len(examples) < 3:
                        examples.append(f"{c} {s}->{v.get('display_id')} ({(v.get('product') or {}).get('name')})")
                else:
                    miss.append(f"{c}{s}")
        print(f"- {label}: khớp {ok}/{len(codes) * len(sizes)}; ví dụ {examples}; thiếu {miss[:12]}{'...' if len(miss) > 12 else ''}")

    print("\n== 2. KHO ==")
    print("warehouse_id:", await pos.get_warehouse_id() or "(không thấy 'kho st p4')")

    print("\n== 3. PHƯỜNG/XÃ KIỂU MỚI ==")
    provs_new = await pos._geo("/geo/provinces", {"country_code": 84, "is_new": "true"})
    hcm = next((p for p in provs_new if "minh" in pos.norm(p.get("name", ""))), None)
    print("tỉnh mới:", len(provs_new), "| HCM:", hcm)
    if hcm:
        try:
            cn = await pos._geo("/geo/communes", {"province_id": hcm["id"], "is_new": "true"})
            print(f"/geo/communes?province_id={hcm['id']}&is_new=true -> {len(cn)} phường/xã, ví dụ {cn[:3]}")
        except Exception as e:
            print("communes is_new lỗi:", e)
        try:
            cn2 = await pos._geo("/geo/communes", {"province_id": hcm["id"]})
            print(f"/geo/communes?province_id={hcm['id']} (không is_new) -> {len(cn2)}, ví dụ {cn2[:2]}")
        except Exception as e:
            print("communes không is_new lỗi:", e)

    print("\n== 4. ĐỊA CHỈ MẪU ==")
    for a in SAMPLE_ADDRESSES:
        try:
            r = await pos.resolve_address(a)
            print(f"- {a}\n    {addr_line(r)}")
        except Exception as e:
            print(f"- {a}\n    LỖI {e}")

    if masked_path and os.path.exists(masked_path):
        print("\n== 5. SO VỚI ĐƠN ANH LÊN TAY (địa chỉ ghép từ tên phường/quận/tỉnh trong đơn) ==")
        with open(masked_path, encoding="utf-8") as f:
            orders = json.load(f)
        if isinstance(orders, dict):
            orders = orders.get("data") or orders.get("orders") or list(orders.values())
        for o in orders:
            sa = o.get("shipping_address") or {}
            names = [sa.get("commune_name"), sa.get("district_name"), sa.get("province_name")]
            text = ", ".join(["số nhà che", *[n for n in names if n]])
            want = (str(sa.get("province_id") or ""), str(sa.get("district_id") or ""), str(sa.get("commune_id") or ""))
            try:
                r = await pos.resolve_address(text)
                got = (r["province_id"], r["district_id"], r["commune_id"])
                same = "KHỚP" if got == want or (r["format"] == "new" and r["commune_id"] in
                                                 (str(sa.get("new_commune_id") or ""), want[2])) else "KHÁC"
                print(f"- #{o.get('id')} '{text}' -> {got} | đơn ghi {want} new_commune={sa.get('new_commune_id')} => {same}")
            except Exception as e:
                print(f"- #{o.get('id')} '{text}' LỖI {e}")
            # tiền: kiểm cách tính giảm giá
            items = o.get("items") or []
            vi = [(it.get("retail_price") or (it.get("variation_info") or {}).get("retail_price"), it.get("quantity"),
                   it.get("discount_each_product"),
                   {k: v for k, v in it.items() if "price" in k}) for it in items]
            print(f"    tiền: items={vi} total_price={o.get('total_price')} total_discount={o.get('total_discount')} "
                  f"after={o.get('total_price_after_sub_discount')} ship={o.get('shipping_fee')} cod={o.get('cod')}")

    print("\n== 6. ĐƠN THỬ (không gửi) ==")
    fake = {"id": "ORD-TEST-001", "ten_khach_hang": "Khach Thu", "so_dien_thoai": "0900000000",
            "dia_chi": "36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà, Đồng Nai",
            "danh_sach_mon": ["áo 48 size L", "áo 49 size L", "quần Q3 size L"], "sender_id": ""}
    pv = await pos.build_preview(fake)
    print(pos.format_preview(fake, pv))
    print(json.dumps(pv["payload"], ensure_ascii=False, indent=1))
    fake2 = dict(fake, id="ORD-TEST-002", danh_sach_mon=["áo B1 size L"])
    pv2 = await pos.build_preview(fake2)
    print(pos.format_preview(fake2, pv2))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else None))
