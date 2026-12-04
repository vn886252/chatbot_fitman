# 🎬 HỆ THỐNG MARKETING AUTOMATION (TELEGRAM + COMFYUI MINIMAX H3)

Hệ thống tự động hóa toàn diện từ ảnh sản phẩm đến video thương mại 15s - 30s chất lượng cao:
1. **Tiếp nhận ảnh sản phẩm** qua Telegram Bot.
2. **Vision AI Agent** tự động phân tích sản phẩm, soạn kịch bản 3 phân cảnh (Storyboard) và tạo Prompt kỹ thuật chuẩn 100% cú pháp MiniMax H3.
3. **Phê duyệt kịch bản (Human-in-the-loop):** Gửi kịch bản tiếng Việt lên Telegram để bạn đọc duyệt (`[✅ Duyệt & Tạo Video]` hoặc `[🔄 Viết lại]`).
4. **Tự động hóa ComfyUI:** Sau khi duyệt, hệ thống tự nạp ảnh vào Node `169` (`LoadImage`), bơm prompt vào Node `84` (`PrimitiveStringMultiline`), lắng nghe tiến độ render qua WebSocket và gửi file `.mp4` hoàn chỉnh trả về Telegram cho bạn!

---

## 📁 Cấu trúc thư mục

```
F:\project fitman\marketing\
├── minimax_h3_workflow.json  # Workflow ComfyUI MiniMax H3 gốc bạn cung cấp
├── config.py                 # File cấu hình biến môi trường và ComfyUI
├── workflow_api.py           # Bộ chuyển đổi UI -> API và giao tiếp ComfyUI qua WebSocket
├── llm_agent.py              # Vision AI Agent phân tích ảnh & viết kịch bản
├── bot_automation.py         # Main script chạy Telegram Bot
├── requirements.txt          # Thư viện Python cần thiết
├── .env.example              # Mẫu cấu hình API Keys
└── README.md                 # Hướng dẫn chi tiết
```

---

## 🚀 Hướng dẫn cài đặt và khởi chạy

### Bước 1: Cài đặt thư viện
Mở Terminal trong thư mục `F:\project fitman\marketing` và chạy:
```bash
pip install -r requirements.txt
```

### Bước 2: Điền API Keys
1. Sao chép file `.env.example` thành `.env`:
   ```bash
   copy .env.example .env
   ```
2. Mở file `.env` và điền:
   * `TELEGRAM_BOT_TOKEN`: Token lấy từ bot `@BotFather` trên Telegram.
   * `GEMINI_API_KEY`: API Key lấy từ Google AI Studio (miễn phí).
   * `COMFYUI_HOST`: `127.0.0.1` (nếu chạy cùng máy với ComfyUI).

### Bước 3: Khởi động ComfyUI
Mở ComfyUI trên máy tính của bạn (đảm bảo workflow MiniMax H3 đã có đủ model và custom node `VHS_VideoCombine`, `MiniMaxH3ReferenceToVideo`).

### Bước 4: Chạy Bot Automation
Trong thư mục `F:\project fitman\marketing`:
```bash
python bot_automation.py
```

### Bước 5: Trải nghiệm
* Mở Telegram nhắn tin cho Bot của bạn.
* Gửi 1 tấm ảnh sản phẩm (có thể kèm mô tả như *"Làm video phong cách sang trọng, hiện đại"*).
* Bot sẽ gửi lại kịch bản 3 phân cảnh tiếng Việt.
* Bạn bấm nút **"✅ Duyệt & Tạo Video Ngay"** $\rightarrow$ Hệ thống tự động kích hoạt ComfyUI render và gửi file video MP4 về lại cho bạn.

---

## 📰 Agent viết bài + đăng fanpage (`fanpage_agent.py`)

Đã gắn sẵn vào `bot_automation.py`, chạy bot như cũ là có thêm lệnh:

| Lệnh | Việc làm |
|---|---|
| `/baiviet` | Tự chọn mẫu lâu chưa đăng, AI viết bài, Qwen tạo ảnh người mẫu mặc áo, gửi bản nháp |
| `/baiviet B1` | Bài cho mẫu B1 (mã như web: B1, R3, CBUM_12, W2, Q4...) |
| `/baiviet B1 sale cuối tuần` | Thêm ý tưởng cho AI |
| `/tudong 9:00 20:00` | Mỗi ngày 9h, 20h gửi bài nháp để duyệt |
| `/tudong dang 9:00` | Mỗi ngày 9h TỰ ĐĂNG luôn, không cần duyệt |
| `/tudong tat` | Tắt hẹn giờ |
| `/lichsu` | 5 bài đã đăng gần nhất |

Bản nháp có nút: **✅ Đăng lên fanpage**, **🖼 Ảnh khác**, **✍️ Viết lại**, **❌ Bỏ**.
Nếu ComfyUI chưa bật, agent dùng ảnh sản phẩm gốc và ghi rõ trên bản nháp.

Cần điền trong `marketing/.env`: `FB_PAGE_ID`, `FB_PAGE_ACCESS_TOKEN` (quyền `pages_manage_posts`), `OPENAI_API_KEY` hoặc `GEMINI_API_KEY`.
Máy phải bật (bot + ComfyUI) đúng giờ hẹn thì mới đăng tự động.

Test: `cd marketing && python -m pytest tests -q`

---

## 📈 Bot quảng cáo Facebook (`ads_agent.py`)

Gắn sẵn vào `bot_automation.py`. Mọi thay đổi đều phải bấm **✅ Đồng ý** mới gửi lên Meta.

| Lệnh | Việc làm |
|---|---|
| `/qc` | Báo cáo hôm nay theo nhóm quảng cáo, kèm cảnh báo và nút Tắt/Bật/−20%/+20% |
| `/qc homqua`, `/qc 7ngay`, `/qc 30ngay` | Đổi kỳ báo cáo |
| `/qc_mau 7ngay` | Báo cáo từng quảng cáo (so sánh hình/video) |
| `/qc_chiendich` | Báo cáo theo chiến dịch |
| `/tat 2`, `/bat 2` | Tắt/bật số 2 trong báo cáo gần nhất |
| `/ngansach 2 150k` | Đổi ngân sách ngày (tự sửa ngân sách chiến dịch nếu nhóm dùng ngân sách chiến dịch) |
| `/qc_tudong 21:30` | Báo cáo + cảnh báo mỗi ngày lúc 21:30 (`/qc_tudong tat` để tắt) |
| `/qc_lichsu` | 10 lần chỉnh gần nhất |

Cảnh báo dựa trên mốc hoà vốn `ADS_BREAKEVEN_COST_PER_ORDER` (mặc định 165k/đơn) và `ADS_MAX_COST_PER_CHAT` (30k/tin nhắn).
Cần `FB_AD_ACCOUNT_ID` + `FB_ADS_ACCESS_TOKEN` (quyền `ads_read`, `ads_management`).
