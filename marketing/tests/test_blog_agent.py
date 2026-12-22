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


def test_back_print_shirts_are_drawn_from_behind(monkeypatch):
    import types
    scenes = []
    cat = [{"id": "SHORT_Q1", "category": "quan", "desc": "đùi in số 3"},
           {"id": "B1", "category": "bongro", "desc": "lưng in 4 ô bóng rổ"},
           {"id": "CBUM_30", "category": "cbum", "desc": "ngực in chữ thavage"}]
    fake = types.SimpleNamespace(
        load_catalog=lambda: cat,
        find_product=lambda code, c: next((p for p in c if p["id"] == code), None),
        render_image=lambda p, scene, seed=None: (scenes.append((p["id"], scene)) or _png(), "ảnh Qwen tạo mới"))
    monkeypatch.setitem(sys.modules, "fanpage_agent", fake)
    monkeypatch.setattr(ba, "load_catalog", lambda: cat)
    art = {"images": [{"scene": "court at sunset", "alt": "a"}, {"scene": "rooftop", "alt": "b"}]}
    ba.render_images({"products": "SHORT_Q1, B1"}, art)
    assert [s[0] for s in scenes] == ["B1", "B1"] and all("seen from behind" in s[1] for s in scenes)
    scenes.clear()
    ba.render_images({"products": "CBUM_30"}, art)
    assert all("Front view" in s[1] and "behind" not in s[1] for s in scenes)
    cat.append({"id": "R2", "category": "raw", "desc": "chữ R 3D trước và sau"})
    scenes.clear()
    ba.render_images({"products": "R2"}, art)
    assert all("seen from behind" in s[1] for s in scenes)


def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1088, 1920), "blue").save(buf, format="PNG")
    return buf.getvalue()
