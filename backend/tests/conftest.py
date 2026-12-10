"""
Cấu hình chung cho test: dùng thư mục dữ liệu tạm để chạy test KHÔNG ghi đè
đơn hàng / khách hàng thật trong backend/app/data.
"""
import os
import shutil
import tempfile
from pathlib import Path

_TMP_DATA_DIR = tempfile.mkdtemp(prefix="fitman_test_data_")
os.environ["DATA_DIR"] = _TMP_DATA_DIR
# Test KHÔNG BAO GIỜ được nhắn thật cho khách / chủ shop, kể cả khi máy chạy test có file .env thật:
# biến môi trường rỗng được ưu tiên hơn giá trị trong .env (04/12: test đơn tự thiết kế đã gửi ảnh logo vào Telegram chủ shop)
for _k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "FB_PAGE_ACCESS_TOKEN", "FB_ADS_ACCESS_TOKEN", "FB_AD_ACCOUNT_ID",
           "PANCAKE_API_KEY", "PANCAKE_SHOP_ID", "FB_CONVERSATIONS_TOKEN"):
    os.environ[_k] = ""
# Test chạy nhanh: không chờ "đang soạn tin..." như khi nhắn khách thật
os.environ["HUMAN_TYPING_DELAY"] = "0"
os.environ["MESSAGE_GATHER_SECONDS"] = "0"  # không chờ gom tin (test gom tin tự đặt)
os.environ["MESSAGE_GATHER_ADDRESS_SECONDS"] = "0"
os.environ["OUTGOING_DEDUPE_SECONDS"] = "0"  # các lượt giả lập chạy cùng 1 giây

# Chép các file cấu hình mẫu (mẫu mới, chiến dịch ads) để test có dữ liệu giống thật
_BUNDLED = Path(__file__).resolve().parent.parent / "app" / "data"
for name in ("new_models.json", "ad_campaigns.json"):
    src = _BUNDLED / name
    if src.exists():
        shutil.copyfile(src, Path(_TMP_DATA_DIR) / name)
