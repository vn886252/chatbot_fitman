"""
Chạy thử lệnh Telegram "lên đơn [tên khách]" với chat Messenger THẬT (kyle 22/12), CHỈ ĐỌC. Chạy trên máy kyle:
    set FB_CONVERSATIONS_TOKEN=...   (token Trang đọc được tin nhắn, không in ra)
    set PANCAKE_API_KEY=... & set PANCAKE_SHOP_ID=...   (tuỳ chọn: tra SĐT đơn cũ + xem trước đơn POS)
    python scripts/chat_order_check.py "lên đơn Nghiệp"
    python scripts/chat_order_check.py "lên đơn Nghiệp" "6, 14"      (tin thứ 2 = anh nhắn bổ sung phần thiếu)
In các tin Telegram bot sẽ gửi (SĐT che còn 3 số cuối). Không gửi Telegram / Facebook, không POST/PUT Pancake,
không ghi orders.json thật (dùng thư mục dữ liệu tạm). Bấm chọn khách: tự chọn khách đầu tiên trong danh sách.
"""
import asyncio
import html
import os
import re
import sys
import tempfile

os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="fitman_chat_order_check_")
for _k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
    os.environ[_k] = ""
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.services import chat_order_service as cos  # noqa: E402
from app.services import pancake_pos_service as pos  # noqa: E402
from app.services import telegram_service  # noqa: E402

settings.FB_CONVERSATIONS_TOKEN = os.environ.get("FB_CONVERSATIONS_TOKEN", "") or settings.FB_CONVERSATIONS_TOKEN
settings.PANCAKE_API_KEY = os.environ.get("PANCAKE_API_KEY", "")
settings.PANCAKE_SHOP_ID = os.environ.get("PANCAKE_SHOP_ID", "")
settings.TELEGRAM_CHAT_ID = "1"

_real_request = pos._request


async def _get_only(method, path, params=None, body=None, timeout=20.0):
    if method != "GET":
        raise RuntimeError(f"CHỈ ĐỌC: chặn {method} {path}")
    return await _real_request(method, path, params, body, timeout)

pos._request = _get_only
SENT = []


async def _send(text, parse_mode="HTML", reply_markup=None, chat_id=None):
    SENT.append((text, reply_markup))
    return True

telegram_service.send_telegram_message = _send


def _mask(t):
    return re.sub(r"(?<!\d)(?:\+?84|0)(?:[ .\-]?\d){6}((?:[ .\-]?\d){3})(?!\d)", lambda m: "***" + re.sub(r"\D", "", m.group(1)), t)


def _show():
    while SENT:
        text, kb = SENT.pop(0)
        print("=" * 70)
        print(_mask(html.unescape(re.sub(r"<[^>]+>", "", text))))
        if kb:
            print("NÚT:", [[b.get("text") for b in row] for row in kb.get("inline_keyboard") or []])


async def main(msgs):
    first, rest = msgs[0], msgs[1:]
    await cos.handle("1", first)
    kb = SENT[-1][1] if SENT else None
    _show()
    rows = (kb or {}).get("inline_keyboard") or []
    if rows and str(rows[0][0].get("callback_data", "")).startswith("lendon_"):
        print(f"(tự chọn khách đầu tiên: {rows[0][0]['text']})")
        await cos.handle_choice("1", rows[0][0]["callback_data"][len("lendon_"):])
        _show()
    for m in rest:
        print(f"\n>>> anh nhắn: {m}")
        if cos.pending_for("1", m):
            await cos.handle_pending("1", m)
        else:
            print("(tin này không được hiểu là bổ sung đơn)")
        _show()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    asyncio.run(main(sys.argv[1:]))
