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
    # Nhắc khách 1 lần khi khách im sau câu hỏi của bot (kyle 09/12), trong 24 giờ Meta cho phép, 8h-21h VN
    NUDGE_ENABLED: bool = Field(default=True)
    NUDGE_AFTER_MINUTES: float = Field(default=90.0)
    # Lên đơn Pancake POS (kyle 10/12). Thiếu key/shop thì tắt. Mode: button (chủ shop bấm nút trên Telegram mới tạo),
    # auto (đơn khớp đủ món thì tự tạo), off. PANCAKE_CODE_MAP="B1=ABR:1,B2=ABR:2" nếu mã bot khác mã POS.
    # Meta Pixel cho website (chỉ số, lấy ở Events Manager). Để trống thì web không gắn Pixel.
    META_PIXEL_ID: str = Field(default="")
    PANCAKE_API_KEY: str = Field(default="")
    PANCAKE_SHOP_ID: str = Field(default="")
    PANCAKE_POS_MODE: str = Field(default="button")
    PANCAKE_CODE_MAP: str = Field(default="")
    PANCAKE_WAREHOUSE_ID: str = Field(default="")
    PANCAKE_WAREHOUSE_NAME: str = Field(default="kho st p4")
    PANCAKE_PAGE_ID: str = Field(default="")
    # Khách cũ nhắn lại (kyle 10/12 chọn "Bot trả lời ngay, báo anh" = notify): notify = bot trả lời ngay + báo Telegram;
    # wait = báo Telegram, chờ chủ shop RETURNING_WAIT_MINUTES phút rồi bot mới trả lời; silent = bot không trả lời
    # khách cũ; off = không tra.
    # Khách cũ = có tin nhắn với Trang cũ hơn RETURNING_MIN_DAYS ngày. FB_CONVERSATIONS_TOKEN: token Trang đọc được
    # tin nhắn (để trống = dùng FB_PAGE_ACCESS_TOKEN)
    RETURNING_CUSTOMER_MODE: str = Field(default="notify")
    RETURNING_WAIT_MINUTES: float = Field(default=15.0)
    RETURNING_MIN_DAYS: float = Field(default=7.0)
    FB_CONVERSATIONS_TOKEN: str = Field(default="")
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
    # Khách nhắn nhiều tin liền nhau ("Cho mình size L nha" / "Hay XL", địa chỉ gửi từng mảnh): chờ khách ngừng nhắn
    # chừng này giây rồi trả lời 1 lần cho cả cụm (kyle 05/12). Lúc bot đang xin sđt / địa chỉ thì chờ lâu hơn. 0 = tắt
    MESSAGE_GATHER_SECONDS: float = Field(default=6.0)
    MESSAGE_GATHER_ADDRESS_SECONDS: float = Field(default=10.0)
    # Khách gửi ảnh mẫu rồi mới gõ chữ ("Đặt 2 mẫu này size S", chat thật 22/12): chờ chữ đi kèm ảnh lâu hơn
    MESSAGE_GATHER_IMAGE_SECONDS: float = Field(default=15.0)
    # Khách bấm quảng cáo (sự kiện referral, chưa nhắn gì): bot tự gửi lời chào + ảnh. TẮT vì mẫu tin nhắn quảng cáo
    # của Meta đã chào + hỏi cao nặng rồi (chat thật 05/12 khách Hùng Âu: bot chào 2 lần, gửi 8 ảnh chồng lên Meta)
    AD_GREETING_ON_REFERRAL: bool = Field(default=False)
    # Tin đầu cho khách quảng cáo như chủ shop nhắn tay (chat BMăng 05/12): chỉ chào + xin cao nặng / chỉ báo giá khi hỏi giá,
    # ảnh mẫu gửi lúc báo size. False = tin đầu gửi luôn bảng giá + 4 ảnh như trước
    AD_FIRST_REPLY_SHORT: bool = Field(default=True)
    # Không gửi lại cùng 1 ảnh / cùng 1 câu / câu hỏi cao nặng cho 1 khách trong chừng này giây (0 = tắt)
    OUTGOING_DEDUPE_SECONDS: float = Field(default=30.0)
    # Tự xử lý BÌNH LUẬN trên bài/quảng cáo (cần webhook "feed" + quyền pages_read_user_content, pages_manage_engagement)
    COMMENT_AUTO_REPLY: bool = Field(default=False)  # TẮT mặc định: bật bằng biến môi trường trên Render khi token trang đủ quyền
    COMMENT_PUBLIC_REPLY: bool = Field(default=True)       # trả lời ngắn công khai dưới bình luận
    COMMENT_HIDE_PHONE: bool = Field(default=True)          # ẩn bình luận có SĐT (đối thủ không lấy được số)
    COMMENT_REPLY_DELAY_MIN: float = Field(default=20.0)    # chờ ngẫu nhiên trước khi trả lời (giây) cho giống người
    COMMENT_REPLY_DELAY_MAX: float = Field(default=60.0)
    COMMENT_PRIVATE_REPLY: str = Field(default=(
        "Dạ chào anh, shop FITMAN gửi anh bảng giá ạ 👕\n"
        "1 áo: 150k + 30k ship\n2 áo: 300k freeship\n3 áo: 400k freeship\nTừ áo thứ 4 chỉ thêm 130k/áo thôi ạ 🔥\n"
        "Anh cho shop xin chiều cao, cân nặng để tư vấn size chuẩn nha?"
    ))
    BANK_BIN: str = Field(default="TCB")
    BANK_ACCOUNT_NO: str = Field(default="3386111168")
    BANK_ACCOUNT_NAME: str = Field(default="HO KINH DOANH CUA HANG FITMAN")
    MOMO_PHONE: str = Field(default="0794763225")
    MOMO_NAME: str = Field(default="TRINH BINH KHUE")

settings = Settings()
