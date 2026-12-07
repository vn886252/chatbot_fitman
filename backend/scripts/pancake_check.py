"""
Kiểm tra hộp thư Pancake trước khi bật chat Shopee (chạy trên máy kyle, CHỈ ĐỌC, không gửi tin nào):
    python scripts/pancake_check.py
Đọc PANCAKE_CHAT_TOKEN từ biến môi trường hoặc file .env (đường dẫn trong biến PANCAKE_ENV_FILE). Không in mã truy cập,
không in nội dung tin nhắn hay tên khách: chỉ in tên trường, kiểu id, số lượng, để biết API Pancake trả về dạng gì.
"""
import json
import os
import sys
import time

import httpx

BASE = os.environ.get("PANCAKE_API_BASE", "https://pages.fm/api").rstrip("/")


def _token() -> str:
    tok = os.environ.get("PANCAKE_CHAT_TOKEN", "")
    env_file = os.environ.get("PANCAKE_ENV_FILE", "")
    if not tok and env_file and os.path.exists(env_file):
        for line in open(env_file, encoding="utf-8"):
            if line.strip().startswith("PANCAKE_CHAT_TOKEN="):
                tok = line.split("=", 1)[1].strip().strip('"').strip("'")
    return tok


def shape(v, depth=0):
    """Cấu trúc (tên trường + kiểu), không lộ giá trị."""
    if isinstance(v, dict):
        return {k: shape(x, depth + 1) for k, x in list(v.items())[:40]} if depth < 3 else "dict"
    if isinstance(v, list):
        return [shape(v[0], depth + 1)] if v else []
    if isinstance(v, str):
        pre = v.split("_")[0] + "_" if "_" in v[:6] else ""
        return f"str(len={len(v)}{', prefix=' + pre if pre else ''})"
    return type(v).__name__


def main() -> int:
    tok = _token()
    if not tok:
        print("Thiếu PANCAKE_CHAT_TOKEN (đặt biến môi trường hoặc PANCAKE_ENV_FILE=đường dẫn .env)")
        return 1
    with httpx.Client(timeout=20) as c:
        r = c.get(f"{BASE}/v1/pages", params={"access_token": tok})
        print("GET /v1/pages ->", r.status_code)
        data = r.json()
        print("  keys:", list(data.keys()))
        pages = data.get("pages") or data.get("categorized", {}).get("activated") or data.get("data") or []
        for p in pages:
            pid = str(p.get("id"))
            print(f"  trang: id_prefix={pid.split('_')[0] if '_' in pid else 'số'} platform={p.get('platform')} "
                  f"name_len={len(str(p.get('name') or ''))}")
        shopee = [p for p in pages if str(p.get("id", "")).startswith("spo_") or "shopee" in str(p.get("platform", "")).lower()]
        print("  số trang Shopee:", len(shopee))
        if pages:
            print("  cấu trúc 1 trang:", json.dumps(shape(pages[0]), ensure_ascii=False))
        if not shopee:
            print("CHƯA thấy trang Shopee trong Pancake: anh nối Shopee vào pages.fm trước.")
            return 2
        pid = str(shopee[0]["id"])
        r = c.post(f"{BASE}/v1/pages/{pid}/generate_page_access_token", params={"page_id": pid, "access_token": tok})
        print("POST generate_page_access_token ->", r.status_code, "keys:", list(r.json().keys()))
        pat = r.json().get("page_access_token") or ""
        if not pat:
            print("Không lấy được page_access_token")
            return 3
        r = c.get(f"{BASE}/public_api/v2/pages/{pid}/conversations", params={"page_access_token": pat, "page_id": pid})
        print("GET v2 conversations ->", r.status_code)
        if r.status_code != 200:
            now = int(time.time())
            r = c.get(f"{BASE}/public_api/v1/pages/{pid}/conversations",
                      params={"page_access_token": pat, "page_id": pid, "page_number": 1, "since": now - 3 * 86400,
                              "until": now, "order_by": "updated_at"})
            print("GET v1 conversations ->", r.status_code)
        convs = r.json().get("conversations") or []
        print("  số cuộc chat:", len(convs))
        if not convs:
            return 0
        print("  cấu trúc 1 cuộc chat:", json.dumps(shape(convs[0]), ensure_ascii=False))
        conv = convs[0]
        params = {"page_access_token": pat, "page_id": pid, "conversation_id": conv["id"]}
        if conv.get("customer_id"):
            params["customer_id"] = conv["customer_id"]
        r = c.get(f"{BASE}/public_api/v1/pages/{pid}/conversations/{conv['id']}/messages", params=params)
        print("GET messages ->", r.status_code)
        msgs = r.json().get("messages") or []
        print("  số tin:", len(msgs))
        if msgs:
            print("  cấu trúc 1 tin:", json.dumps(shape(msgs[-1]), ensure_ascii=False))
            ids = {str((m.get("from") or {}).get("id")) == pid for m in msgs}
            print("  có tin from.id == id trang (tin của shop)?", True in ids, "| có tin của khách?", False in ids)
    return 0


if __name__ == "__main__":
    sys.exit(main())
