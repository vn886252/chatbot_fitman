# SEO tự động cho web FITMAN

Chương trình `run_seo.py` dùng các công cụ của bộ Claude SEO
(github.com/AgriciDaniel/claude-seo, bản v3.0.0) để kiểm tra web mỗi ngày.

## Mỗi lần chạy làm gì

1. Đánh thức web trên Render (bản free ngủ khi không có ai vào).
2. Đọc `sitemap.xml`, kiểm tra từng trang (trang chủ + trang từng mẫu) bằng 47 bài
   kiểm tra của Claude SEO: tiêu đề, mô tả, H1, canonical, ảnh, link, dữ liệu cho Google...
3. Đo tốc độ trang chủ trên điện thoại bằng Google PageSpeed.
4. So với lần trước: lỗi mới, lỗi đã hết, trang mới, trang đổi nội dung.
5. Báo trang mới hoặc vừa đổi cho Bing, Yandex... qua IndexNow để họ vào đọc sớm.
   Google không dùng IndexNow: Google tự đọc `sitemap.xml` (gửi sitemap trong
   Google Search Console khi có tên miền riêng).
6. Viết báo cáo tiếng Việt và gửi về Telegram.

Chương trình chỉ đọc web và báo cáo, không tự sửa code web.

## Chạy ở đâu

GitHub Actions, file `.github/workflows/seo-auto.yml`: mỗi sáng 8h giờ Việt Nam,
miễn phí. Muốn chạy ngay: tab Actions > "SEO tự động" > Run workflow.
Báo cáo xem trong trang của lần chạy (phần Summary) hoặc tải file `bao-cao-seo`.

## Cài đặt (một lần)

Vào GitHub repo > Settings > Secrets and variables > Actions:

| Tên | Loại | Để làm gì |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Secret | Token bot Telegram (giống biến trên Render) để gửi báo cáo |
| `TELEGRAM_CHAT_ID` | Secret | Chat nhận báo cáo (giống biến trên Render) |
| `PAGESPEED_API_KEY` | Secret, không bắt buộc | Key Google để đo tốc độ không bị hết lượt miễn phí |
| `SITE_URL` | Variable, không bắt buộc | Địa chỉ web khi có tên miền riêng (mặc định https://chatbot-fitman.onrender.com) |

Có tên miền riêng thì đổi `SITE_URL` ở đây và `SERVER_BASE_URL` trên Render.

## Chạy tay trên máy

```
git clone --depth 1 --branch v3.0.0 https://github.com/AgriciDaniel/claude-seo.git
pip install requests beautifulsoup4 lxml lxml_html_clean
python seo_auto/run_seo.py --tools claude-seo/scripts
```

Thêm `--no-telegram`, `--no-indexnow`, `--no-pagespeed` để bỏ từng phần.
