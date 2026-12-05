import os
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
from typing import Optional

# Đường dẫn đến file .env ở thư mục gốc project
ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ENV_FILE = os.path.join(ROOT_DIR, ".env")

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE if os.path.exists(ENV_FILE) else ".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    PORT: int = Field(default=8000)
    HOST: str = Field(default="0.0.0.0")
    FB_PAGE_ACCESS_TOKEN: str = Field(default="")
    FB_VERIFY_TOKEN: str = Field(default="fitman_webhook_verify_2026")
    FB_APP_ID: Optional[str] = Field(default="")
    OPENAI_API_KEY: str = Field(default="")
    OPENAI_MODEL: str = Field(default="gpt-4o-mini")
    USE_LOCAL_LLM: bool = Field(default=False)
    QWEN_API_BASE: str = Field(default="http://127.0.0.1:5001/v1")
    QWEN_FALLBACK_PORT: int = Field(default=8888)
    SERVER_BASE_URL: str = Field(default="https://chatbot-fitman.onrender.com")
    TELEGRAM_BOT_TOKEN: str = Field(default="")
    TELEGRAM_CHAT_ID: str = Field(default="")
    HANDOVER_TIMEOUT_HOURS: int = Field(default=2)
    DAILY_REPORT_HOUR: int = Field(default=22)
    # Khách đã chọn mẫu mà im lặng chừng này phút chưa để lại SĐT / địa chỉ -> báo Telegram cho chủ shop vào chốt
    ABANDONED_CART_MINUTES: int = Field(default=10)
    # Thư mục lưu dữ liệu bền (đơn, khách, lịch sử chat, ảnh upload). Để trống = backend/app/data
    DATA_DIR: str = Field(default="")
    # Phiên bản Graph API của Facebook (bản cũ v19.0 đã hết hạn hỗ trợ)
    FB_GRAPH_VERSION: str = Field(default="v26.0")
    # Quản lý quảng cáo trên web (/admin/ads)
    FB_AD_ACCOUNT_ID: str = Field(default="")
    FB_ADS_ACCESS_TOKEN: str = Field(default="")
    ADMIN_PASSWORD: str = Field(default="")
    # Câu chào khi khách bấm "Bắt đầu" (đổi được trên Render mà không cần sửa code)
    WELCOME_TEXT: str = Field(default=(
        "Dạ chào anh, em gửi 2 mẫu mới nhất ạ, bên em còn hơn 50 mẫu khác nữa 🔥\n"
        "Anh cao nặng bao nhiêu để em chọn size chuẩn ạ?"
    ))
    # Bot nhắn như người thật: hiện "đang soạn tin..." và chờ chút trước mỗi tin (giây, 0 = tắt)
    HUMAN_TYPING_DELAY: float = Field(default=1.0)
    BANK_BIN: str = Field(default="TCB")
    BANK_ACCOUNT_NO: str = Field(default="3386111168")
    BANK_ACCOUNT_NAME: str = Field(default="HO KINH DOANH CUA HANG FITMAN")
    MOMO_PHONE: str = Field(default="0794763225")
    MOMO_NAME: str = Field(default="TRINH BINH KHUE")

settings = Settings()
