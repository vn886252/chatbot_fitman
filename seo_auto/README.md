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

---

# Blog SEO tự động (AI viết bài)

**Cách dùng chính (từ 22/12): bot marketing trên máy kyle** (`marketing/blog_agent.py`,
`marketing/blog_images.py`), duyệt trên Telegram @Fitman_marketingbot:

- `/blog` (hoặc lịch thứ 2 + thứ 5 9h): AI viết bài, gửi bài lên Telegram, rồi ComfyUI (Qwen Image
  2.1) vẽ 6 ảnh người mẫu chính FITMAN lần lượt mặc từng mẫu áo của bài (tối đa 3 mẫu, mỗi mẫu cả mặt
  trước lẫn mặt sau), xong ảnh nào gửi ảnh đó. Bấm ⭐ chọn ảnh đầu bài, 📍 thêm/bỏ ảnh trong bài
  (tối đa 6, rải đều giữa các mục), 🎨 Vẽ thêm 4 ảnh nếu chưa ưng. Bài phải nhắc kèm link mọi mẫu
  của bài; cuối bài "Mẫu nhắc tới trong bài" chỉ hiện mẫu bài có nhắc.
- ✅ Đăng: bài vào nhánh `blog-cho-dang`, 2h sáng tự lên web (trước 2h mở link sẽ báo không tồn tại).
  ⚡ Lên web ngay: đẩy thẳng lên `main`, web chạy lại ~5 phút (khách đang chat dở mất lịch sử).
- `/blog sua [tên-bài]`: giữ chữ bài cũ, ảnh đang có trong bài thành ảnh 1, 2... (giữ chỗ cũ), vẽ thêm 6
  ảnh mới để thêm vào (bài còn chờ 2h thì rút khỏi hàng chờ tới khi đăng lại).
- Ảnh tham chiếu áo chọn tay: `marketing/assets/blog_refs/<MÃ>_front.jpg`, `_back.jpg`, `_logo.jpg`
  (có B1, B2). Mẫu khác AI tự cắt từ ảnh sản phẩm. Người mẫu: `marketing/assets/fitman_model/`.
  Chỉnh cách vẽ trong `marketing/blog_image_config.json` (không cần sửa code).

**Cách cũ trên GitHub Actions** (chỉ còn chạy tay, bài không có ảnh):
File `.github/workflows/seo-blog.yml` + `seo_auto/write_post.py`.

- **Chạy tay (viec = viet-bai):** AI (OpenAI) viết 1 bài theo chủ đề kế tiếp trong
  `seo_auto/blog_topics.json`. Cách lên dàn ý theo claude-seo (content brief: từ khoá chính,
  ý định người tìm, H2, FAQ, link nội bộ) + bảng sự thật của shop (giá, size, chính sách).
  Bài bị kiểm tra trước khi gửi: độ dài, tiêu đề/mô tả, giá và size đúng bảng giá, không nhắc
  sàn TMĐT, link sản phẩm có thật, rồi chấm bằng page_checks.py. Sai thì AI viết lại.
- **Duyệt:** bài nằm ở nhánh `blog/<tên-bài>`, có pull request vào nhánh `blog-cho-dang`.
  Telegram báo link. Bấm **Merge pull request** là duyệt, **Close** là bỏ.
  Muốn bỏ bước duyệt: thêm Variable `BLOG_AUTO_PUBLISH` = `true`.
- **2h sáng mỗi ngày:** bài đã duyệt được chép sang `main` (Render chạy lại lúc vắng khách).
- Bài nằm trong `backend/app/content/blog/*.md`, hiện ở `/blog` và `/blog/<tên-bài>`, tự vào
  sitemap. Sửa tay bài thì sửa file `.md` đó.
- Hết chủ đề thì Telegram báo: thêm dòng mới vào `blog_topics.json`.

Cần thêm Secret `OPENAI_API_KEY` (chép từ Render). Đổi model AI bằng Variable `BLOG_OPENAI_MODEL`
(mặc định gpt-6.2-sol, khoảng 0,02-0,03$ một bài; lỗi thì tự lùi sang gpt-6.1-terra).
