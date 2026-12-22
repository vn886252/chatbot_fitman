"""Agent blog: ghép file bài, chọn ảnh, cắt ảnh 4:5, chia tin Telegram, workflow ảnh, đẩy git.

Chạy:  cd marketing && python -m pytest tests -q
"""
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import blog_agent as ba  # noqa: E402
import blog_images as bi  # noqa: E402

BODY = "Mở bài\n\n## A\nx\n\n## B\ny\n\n## C\nz\n\n## D\nw"


def _png(size=(1536, 1920), color="blue"):
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def _draft(body=BODY, cands=None, **kw):
    d = {"id": "abc123", "topic": {"slug": "bai-thu", "keyword": "bài thử", "products": "B1"},
         "article": {"title": "Tiêu đề", "description": "Mô tả", "body": body,
                     "images": [{"scene": "court", "alt": "Ảnh sân"}, {"scene": "street", "alt": "Ảnh phố"},
                                {"scene": "park", "alt": "Ảnh công viên"}]},
         "product": {"id": "B1", "desc": "lưng in 4 ô bóng rổ"},
         "views": {"front": {"image": 1, "box": [0, 0, .5, .5]}, "back": {"image": 0, "box": [0, 0, 1, 1]}},
         "cands": cands if cands is not None else [
             {"n": 1, "side": "front", "scene": 0, "alt": "Ảnh sân"},
             {"n": 2, "side": "front", "scene": 2, "alt": "Ảnh công viên"},
             {"n": 3, "side": "back", "scene": 1, "alt": "Ảnh phố"}],
         "hero": None, "mid": None, "shots": 0}
    d.update(kw)
    return d


def test_markdown_uses_chosen_images_hero_in_front_matter_mid_in_article():
    md = ba.build_markdown(_draft(hero=3, mid=2))
    assert "image: /static/blog/bai-thu-1.jpg\nimage_alt: Ảnh phố\n---" in md
    assert md.index("## B") < md.index("![Ảnh công viên](/static/blog/bai-thu-2.jpg)") < md.index("## C")
    short = ba.build_markdown(_draft("ngắn", hero=1, mid=3))
    assert short.rstrip().endswith("![Ảnh phố](/static/blog/bai-thu-2.jpg)")
    one = ba.build_markdown(_draft(cands=[{"n": 1, "side": "back", "scene": 0, "alt": "Ảnh sân"}]))
    assert "bai-thu-2.jpg" not in one and "image_alt: Ảnh sân" in one


def test_default_choice_takes_first_image_and_one_from_the_other_side():
    assert ba.chosen(_draft()) == (1, 3)
    assert ba.chosen(_draft(hero=2)) == (2, 3)
    assert ba.chosen(_draft(mid=1)) == (2, 1)          # chọn ảnh 1 làm giữa bài -> đầu bài lấy ảnh khác
    assert ba.chosen(_draft(hero=3, mid=3)) == (3, 1)  # không dùng 1 ảnh cho cả 2 chỗ
    assert ba.chosen(_draft(cands=[])) == (None, None)


def test_shots_alternate_front_back_and_scenes_and_continue_on_more():
    d = _draft(cands=[])
    first = ba.plan_shots(d, 6)
    assert first == [(0, "front"), (1, "back"), (2, "front"), (0, "back"), (1, "front"), (2, "back")]
    assert ba.plan_shots(d, 2) == [(0, "front"), (1, "back")] and d["shots"] == 8
    only_back = _draft(cands=[], views={"front": None, "back": {"image": 0, "box": [0, 0, 1, 1]}})
    assert {s for _, s in ba.plan_shots(only_back, 4)} == {"back"}


def test_images_are_cropped_to_blog_size():
    from PIL import Image
    for size in ((928, 1664), (1600, 900), (1536, 1920)):
        out = Image.open(io.BytesIO(ba.to_blog_jpeg(_png(size, "red"))))
        assert out.size == (ba.IMG_W, ba.IMG_H) and out.format == "JPEG"


def test_telegram_chunks_stay_under_limit():
    text = "\n\n".join(["đoạn " * 200] * 10)
    parts = ba._chunks(text)
    assert all(len(p) <= 3800 for p in parts) and "".join(parts).count("đoạn") == 2000


def test_summary_says_when_the_post_goes_live():
    s = ba._summary(_draft())
    assert "2h sáng" in s and "báo không tồn tại" in s and "Lên web ngay" in s
    queued = ba._summary(_draft(queued=True))
    assert "SAU 2h mới mở được" in queued


# ---------------- workflow ảnh ----------------
def test_back_shot_uses_only_the_shirt_and_front_shot_uses_host_face():
    cfg = bi.config()
    back = bi.build_phase1("ao.png", "street at noon", "back", 7, cfg, "host.jpg")
    enc = back["8"]["inputs"]
    assert enc["images.image_1"] == ["7", 0] and "images.image_2" not in enc and "6" not in back
    assert "seen from behind" in enc["prompt"] and "face not visible" in enc["prompt"]
    front = bi.build_phase1("ao.png", "street at noon", "front", 7, cfg, "host.jpg")
    enc = front["8"]["inputs"]
    assert enc["images.image_1"] == ["6", 0] and enc["images.image_2"] == ["7", 0]
    assert front["6"]["inputs"]["image"] == "host.jpg"
    for api in (back, front):
        k = api["10"]["inputs"]
        assert (k["cfg"], k["steps"], k["sampler_name"]) == (1.0, 40, "euler")
        assert (api["9"]["inputs"]["width"], api["9"]["inputs"]["height"]) == (1536, 1920)
        text = api["8"]["inputs"]["prompt"].lower()
        for bad in ("turf", "mandate", "8k", "cinematic"):
            assert bad not in text
        _assert_links_ok(api)


def test_refiner_never_uses_fedor_and_lora_is_optional():
    cfg = bi.config()
    with_lora = bi.build_refiner("x.png", 1, cfg, True)
    loras = [n for n in with_lora.values() if n["class_type"] == "LoraLoader"]
    assert [n["inputs"]["lora_name"] for n in loras] == ["lenovo_qwen21.safetensors"]
    without = bi.build_refiner("x.png", 1, cfg, False)
    assert not any(n["class_type"] == "LoraLoader" for n in without.values())
    assert "fedor" not in json.dumps(with_lora) + json.dumps(without)
    _assert_links_ok(with_lora)
    _assert_links_ok(without)


def _assert_links_ok(api):
    for node in api.values():
        for v in node["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                assert v[0] in api, f"nối tới node {v[0]} không có"


def test_config_file_overrides_defaults(tmp_path, monkeypatch):
    f = tmp_path / "cfg.json"
    f.write_text(json.dumps({"steps": 30, "refiner": True}), encoding="utf-8")
    monkeypatch.setattr(bi, "CONFIG_PATH", f)
    c = bi.config()
    assert c["steps"] == 30 and c["refiner"] is True and c["cfg"] == 1.0


def test_b1_front_and_back_references_come_from_the_checked_seed(tmp_path, monkeypatch):
    from PIL import Image
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setattr(bi, "VIEWS_PATH", tmp_path / "views.json")
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: pytest.fail("B1 phải lấy từ file seed, không hỏi AI"))
    product = {"id": "B1", "image_path": str(root / "static/products/items/ao-gym-mau-moi-b1-basketball-den.jpg")}
    views = bi.find_views(product, root / "static", True)
    assert views["front"]["image"] == 1 and views["sources"][1].endswith("model_B1.jpg")
    front = Image.open(io.BytesIO(bi.crop_reference(views, "front")))
    back = Image.open(io.BytesIO(bi.crop_reference(views, "back")))
    assert min(front.size) >= 768 and min(back.size) >= 768
    # mặt trước áo B1 là áo đen nền xám nhạt: giữa khung phải tối (áo), không phải người mẫu bên phải
    w, h = front.size
    assert front.convert("L").getpixel((w // 2, h // 2)) < 80


def test_unknown_product_asks_vision_once_and_caches(tmp_path, monkeypatch):
    from PIL import Image
    img = tmp_path / "ao.jpg"
    Image.new("RGB", (1000, 1000), "white").save(img)
    calls = []
    monkeypatch.setattr(bi, "VIEWS_PATH", tmp_path / "views.json")
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: calls.append(1) or {
        "front": {"image": 0, "box": [0.6, 0.6, 0.95, 0.95]}, "back": {"image": 0, "box": [0.0, 0.0, 0.7, 0.6]}})
    p = {"id": "R4", "image_path": str(img)}
    v1 = bi.find_views(p, tmp_path, True)
    v2 = bi.find_views(p, tmp_path, True)
    assert calls == [1] and v1["front"]["box"] == v2["front"]["box"] == [0.6, 0.6, 0.95, 0.95]
    # AI trả khung sai -> bỏ, không vẽ mặt đó
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: {"front": {"image": 0, "box": [0.5, 0.5, 0.4, 0.9]}, "back": None})
    v3 = bi.find_views({"id": "R9", "image_path": str(img)}, tmp_path, True)
    assert v3["front"] is None and v3["back"] is None


def test_vision_failure_falls_back_to_the_printed_side(tmp_path, monkeypatch):
    from PIL import Image
    img = tmp_path / "ao.jpg"
    Image.new("RGB", (800, 800), "white").save(img)
    monkeypatch.setattr(bi, "VIEWS_PATH", tmp_path / "views.json")
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: (_ for _ in ()).throw(RuntimeError("mất mạng")))
    v = bi.find_views({"id": "R1", "image_path": str(img)}, tmp_path, True)
    assert v["front"] is None and v["back"]["box"] == [0.0, 0.0, 1.0, 1.0]
    assert not (tmp_path / "views.json").exists()  # lỗi thì không lưu, lần sau hỏi lại


# ---------------- bản nháp + vẽ lại bài cũ + đẩy git ----------------
def test_draft_survives_bot_restart(tmp_path, monkeypatch):
    monkeypatch.setattr(ba, "DRAFT_DIR", tmp_path)
    d = _draft(drawing=True)
    ba.save_draft(d)
    ba.drafts.clear()
    again = ba.get_draft("abc123")
    assert again["cands"] == d["cands"] and again["drawing"] is False
    assert ba.get_draft("khongco") is None


def test_front_matter_and_image_lines_are_read_back():
    md = ("---\ntitle: Cách chọn size: dễ\ndescription: Mô tả\ndate: 2026-12-22\nkeyword: chọn size\n"
          "products: B1, R4\nimage: /static/blog/x-1.jpg\nimage_alt: cũ\n---\n\nMở bài\n\n## A\nx\n\n"
          "![ảnh cũ](/static/blog/x-2.jpg)\n\n## B\ny\n")
    meta, body = ba._front_matter(md)
    assert meta["title"] == "Cách chọn size: dễ" and meta["products"] == "B1, R4"
    assert body.startswith("\nMở bài") or body.startswith("Mở bài")


def _git(cwd, *a):
    return subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def remote(tmp_path, monkeypatch):
    """Remote git giả (bare) có main + blog-cho-dang, bài 'bai-cu' đang chờ trong hàng."""
    bare = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    seed = tmp_path / "seed"
    _git(tmp_path, "clone", "-q", str(bare), str(seed))
    for k, v in (("user.name", "t"), ("user.email", "t@t")):
        _git(seed, "config", k, v)
    (seed / "README").write_text("x")
    _git(seed, "add", ".")
    _git(seed, "commit", "-q", "-m", "init")
    _git(seed, "push", "-q", "origin", "HEAD:main")
    post = seed / ba.POSTS_REL / "bai-cu.md"
    post.parent.mkdir(parents=True)
    post.write_text("---\ntitle: Bài cũ\ndescription: Mô tả cũ\ndate: 2026-12-22\nkeyword: chọn size\n"
                    "products: B1\nimage: /static/blog/bai-cu-1.jpg\nimage_alt: cũ\n---\n\nMở bài\n\n"
                    "![cũ](/static/blog/bai-cu-2.jpg)\n\n## A\nx\n", encoding="utf-8")
    img = seed / ba.IMAGES_REL / "bai-cu-1.jpg"
    img.parent.mkdir(parents=True)
    img.write_bytes(b"old")
    _git(seed, "add", ".")
    _git(seed, "commit", "-q", "-m", "queue")
    _git(seed, "push", "-q", "origin", "HEAD:blog-cho-dang")
    monkeypatch.setattr(ba, "GIT_URL", str(bare))
    monkeypatch.setattr(ba, "GITHUB_TOKEN", "")
    monkeypatch.setattr(ba, "GIT_DIR", tmp_path / "_blog_repo")
    monkeypatch.setattr(ba, "QUEUE_DIR", tmp_path / "_blog_repo_queue")
    monkeypatch.setattr(ba, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(ba, "DRAFT_DIR", tmp_path / "drafts")
    return bare


def _ls(bare, branch):
    return _git(bare, "ls-tree", "-r", "--name-only", branch).split()


def test_fix_old_post_takes_it_out_of_the_queue_and_keeps_the_text(remote, monkeypatch):
    st = ba.load_state()
    st["published"] = ["bai-cu"]
    ba.save_state(st)
    topic, article, waiting = ba.load_post_for_fix(None)
    assert waiting and topic["slug"] == "bai-cu" and topic["products"] == "B1"
    assert article["title"] == "Bài cũ" and "![" not in article["body"] and "## A" in article["body"]
    assert len(article["images"]) == 3
    ba.unqueue("bai-cu")
    assert f"{ba.POSTS_REL}/bai-cu.md" not in _ls(remote, "blog-cho-dang")
    assert "bai-cu" not in ba.load_state()["published"]


def test_publish_goes_to_queue_and_now_also_to_main(remote, tmp_path):
    d = _draft(hero=3, mid=1)
    d["topic"]["slug"] = "bai-moi"
    for c in d["cands"]:
        ba.cand_path(d, c["n"]).parent.mkdir(parents=True, exist_ok=True)
        ba.cand_path(d, c["n"]).write_bytes(f"anh{c['n']}".encode())
    url = ba.publish_draft(d)
    assert url.endswith("/blog/bai-moi")
    q = _ls(remote, "blog-cho-dang")
    assert f"{ba.POSTS_REL}/bai-moi.md" in q and f"{ba.IMAGES_REL}/bai-moi-1.jpg" in q
    assert _git(remote, "show", f"blog-cho-dang:{ba.IMAGES_REL}/bai-moi-1.jpg") == "anh3"
    assert f"{ba.POSTS_REL}/bai-moi.md" not in _ls(remote, "main")
    ba.publish_draft(d, now=True)  # hàng chờ không đổi gì (không tạo commit rỗng), main có bài
    assert f"{ba.IMAGES_REL}/bai-moi-2.jpg" in _ls(remote, "main")
    assert _git(remote, "show", f"main:{ba.IMAGES_REL}/bai-moi-2.jpg") == "anh1"
    assert _git(remote, "log", "--oneline", "blog-cho-dang").count("\n") == 3  # init, queue, bai-moi
