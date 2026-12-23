# Người mẫu chính FITMAN (kyle chọn 22/12/2026)

Người mẫu do AI vẽ (Qwen Image 2.1 trên máy kyle), thân hình gym khoảng 1m75, 85kg.

- `kyle_chon_22_12.jpg`: ảnh gốc kyle chọn (áo B1, sân bóng rổ).
- `fitman_model_full.jpg`: ảnh tham chiếu kyle chốt (số 3 trong 4 ảnh), áo đen trơn, nền tường bê tông, trời râm.
- `fitman_model.jpg`: ảnh trên cắt từ eo trở lên.
- `fitman_model_face.jpg`: chỉ mặt tới cổ, xoay thẳng cho 2 mắt ngang. Bot blog dùng ảnh này cho ảnh mặt trước (`marketing/blog_images.py`,
  `model_image`) từ 23/12: đưa nửa người thì AI chép luôn dáng đứng, đầu nghiêng và vai to ở mọi ảnh (kyle chê
  đầu nhỏ so với thân, ảnh nào cũng một kiểu nghiêng đầu). Tư thế mỗi ảnh lấy từ `front_poses` / `back_poses`.

Ảnh chụp trời râm nên mặc vào cảnh ngoài trời không bị kiểu ảnh ghép. Không dùng `host_character.jpg` cũ
(chụp đèn studio tối) cho ảnh blog.
