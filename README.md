# FITMAN — Chatbot Fanpage + Website bán đồ tập gym

Hệ thống bán hàng của **FITMAN** (áo thun oversize, quần short tập gym phong cách CBUM, xưởng in áo theo yêu cầu):

1. **Chatbot Facebook Messenger**: tư vấn size, báo giá, gửi ảnh mẫu, gợi ý mua thêm, tự chốt đơn.
2. **Website** (`static/`): danh mục 58 mẫu, máy tính size, giỏ hàng + đặt hàng nhanh, Custom Studio in áo theo yêu cầu (VietQR).
3. **Bot Telegram cho chủ shop**: báo đơn mới, báo cáo doanh thu 22h hằng ngày, bật/tắt bot theo khách, tạo đơn thủ công, nhập chi phí ads, thêm mẫu mới bằng ảnh.
4. **Trang quản lý quảng cáo** (`/admin/ads`): xem chi phí, tin nhắn, bật/tắt chiến dịch, đổi ngân sách, so chi phí ads với đơn thật (CPA, ROAS).
5. **Marketing** (`marketing/`, chạy riêng trên máy): bot Telegram tạo video quảng cáo bằng ComfyUI + MiniMax H3. Xem `marketing/README.md`.

---

## Cấu trúc

```
project fitman/
├── static/                     # Website (index.html, js/app.js, css/, thank-you.html, admin-ads.html)
│   └── products/               # Ảnh sản phẩm, bảng size, ảnh mẫu mới
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI: web, API đặt hàng, VietQR, báo cáo, Telegram
│   │   ├── config.py           # Đọc biến môi trường (.env)
│   │   ├── storage.py          # Nơi lưu dữ liệu (DATA_DIR) + ảnh tải lên (/media)
│   │   ├── data/               # catalog_individual.json (danh sách sản phẩm duy nhất), mẫu mới, chiến dịch ads...
│   │   ├── prompts/system_prompt.py   # Prompt chatbot (ngắn gọn, đừng viết dài lại)
│   │   ├── routers/webhook.py         # Webhook Facebook Messenger
│   │   ├── routers/admin_ads.py       # API trang quản lý quảng cáo
│   │   ├── services/                  # llm, facebook, telegram, order, customer, handover, ad, meta_ads...
│   │   └── tools/                     # Luật tính size, giá, upsell, tạo đơn (function calling)
│   └── tests/                  # Pytest (dùng thư mục dữ liệu tạm, không đụng dữ liệu thật)
├── marketing/                  # Tự động làm video quảng cáo
└── bridge/qwen_bridge.py       # Kiểm tra kết nối Qwen local
```

## Chatbot trả lời thế nào

- LLM: OpenAI (`OPENAI_MODEL`, mặc định gpt-4o-mini). Không có key thì dùng Qwen local (`QWEN_API_BASE`).
- Prompt ở `backend/app/prompts/system_prompt.py`. **Giữ prompt ngắn**: prompt dài và câu mẫu dài làm bot nói dài.
- Lưới an toàn trong `llm_service.py` (`enforce_brevity`): mỗi tin tối đa 2 câu (trừ bảng giá và tóm tắt đơn đã chốt), giới hạn `max_tokens`.
- Bảng giá bot: 1 món 180k (gồm 30k ship), 2 món 300k, 3 món 400k, từ món thứ 4 thêm 130k/món.

## Dữ liệu

- Danh sách sản phẩm: `backend/app/data/catalog_individual.json`. Website đọc qua `/api/products`, chỉ cần sửa 1 file này.
- Đơn hàng, khách, lịch sử chat, trạng thái bot, chi phí ads, ảnh tải lên nằm trong `DATA_DIR`.
  - Trên máy: để trống `DATA_DIR` → dùng `backend/app/data`.
  - Trên Render: **bắt buộc** gắn Disk (ví dụ mount `/var/data`) và đặt `DATA_DIR=/var/data`, nếu không mỗi lần deploy lại sẽ mất hết đơn và khách.

---

## Chạy trên máy

```powershell
pip install -r requirements.txt
copy .env.example .env      # rồi điền token
uvicorn app.main:app --reload --port 8000 --app-dir backend
```

- Website: http://localhost:8000
- Quản lý quảng cáo: http://localhost:8000/admin/ads
- API docs: http://localhost:8000/docs
- Kiểm tra Telegram: http://localhost:8000/api/telegram/test

Chạy test:

```powershell
pytest backend/tests -q
```

## Biến môi trường chính (.env)

| Biến | Ý nghĩa |
|---|---|
| `OPENAI_API_KEY`, `OPENAI_MODEL` | Chatbot dùng OpenAI |
| `FB_PAGE_ACCESS_TOKEN`, `FB_VERIFY_TOKEN` | Kết nối Fanpage |
| `FB_GRAPH_VERSION` | Phiên bản Graph API (mặc định v26.0) |
| `SERVER_BASE_URL` | Địa chỉ công khai của server (để Facebook tải ảnh) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Bot Telegram báo đơn cho chủ shop |
| `DATA_DIR` | Thư mục lưu dữ liệu bền |
| `ADMIN_PASSWORD` | Mật khẩu trang `/admin/ads` (để trống = khoá) |
| `FB_AD_ACCOUNT_ID`, `FB_ADS_ACCESS_TOKEN` | Tài khoản quảng cáo + token có quyền `ads_read`, `ads_management` |

Xem đầy đủ trong `.env.example`.

## Kết nối quản lý quảng cáo

1. Vào **Business Settings → Users → System users**, tạo System User (quyền Admin).
2. **Add assets**: chọn tài khoản quảng cáo FITMAN, cấp quyền quản lý chiến dịch.
3. **Generate new token** cho app Facebook của shop, chọn quyền `ads_read` và `ads_management`, chọn không hết hạn.
4. Điền `FB_AD_ACCOUNT_ID` (số tài khoản quảng cáo), `FB_ADS_ACCESS_TOKEN` và `ADMIN_PASSWORD` vào `.env` / Render rồi khởi động lại.
5. Mở `/admin/ads`. Chi phí ads thật được tự kéo về trước báo cáo Telegram 22h, nên CPA/ROAS trong báo cáo không cần nhập tay `/ads` nữa.

## Deploy Render

- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT --app-dir backend`
- Gắn Disk, đặt `DATA_DIR`, và điền các biến môi trường ở trên.
- Facebook Developers → Messenger → Webhooks: Callback `https://<tên-app>.onrender.com/webhook`, Verify token = `FB_VERIFY_TOKEN`, đăng ký `messages`, `messaging_postbacks`.
