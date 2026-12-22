"""Agent blog: ghép file bài, chèn ảnh giữa bài, cắt ảnh 4:5, chia tin Telegram."""
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blog_agent as ba  # noqa: E402


def _draft(body):
    return {"topic": {"slug": "bai-thu", "keyword": "bài thử", "products": "B1"},
            "article": {"title": "Tiêu đề", "description": "Mô tả", "body": body,
                        "images": [{"scene": "a", "alt": "Ảnh một"}, {"scene": "b", "alt": "Ảnh hai"}]}}


def test_markdown_puts_hero_in_front_matter_and_image_2_mid_article():
    body = "Mở bài\n\n## A\nx\n\n## B\ny\n\n## C\nz\n\n## D\nw"
    md = ba.build_markdown(_draft(body))
    assert "image: /static/blog/bai-thu-1.jpg\nimage_alt: Ảnh một\n---" in md
    assert md.index("## B") < md.index("![Ảnh hai](/static/blog/bai-thu-2.jpg)") < md.index("## C")
    assert ba.build_markdown(_draft("ngắn")).rstrip().endswith("![Ảnh hai](/static/blog/bai-thu-2.jpg)")


def test_images_are_cropped_to_blog_size():
    from PIL import Image
    for size in ((928, 1664), (1600, 900)):
        buf = io.BytesIO()
        Image.new("RGB", size, "red").save(buf, format="PNG")
        out = Image.open(io.BytesIO(ba.to_blog_jpeg(buf.getvalue())))
        assert out.size == (ba.IMG_W, ba.IMG_H) and out.format == "JPEG"


def test_telegram_chunks_stay_under_limit():
    text = "\n\n".join(["đoạn " * 200] * 10)
    parts = ba._chunks(text)
    assert all(len(p) <= 3800 for p in parts) and "".join(parts).count("đoạn") == 2000
