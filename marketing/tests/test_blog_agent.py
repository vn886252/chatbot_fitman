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


def test_markdown_uses_chosen_images_hero_in_front_matter_inside_images_in_article():
    md = ba.build_markdown(_draft(hero=3, mid=2))
    assert "image: /static/blog/bai-thu-1.jpg\nimage_alt: Ảnh phố\n---" in md
    assert md.index("## B") < md.index("![Ảnh công viên](/static/blog/bai-thu-2.jpg)") < md.index("## C")
    short = ba.build_markdown(_draft("ngắn", hero=1, mid=3))
    assert short.rstrip().endswith("![Ảnh phố](/static/blog/bai-thu-2.jpg)")
    one = ba.build_markdown(_draft(cands=[{"n": 1, "side": "back", "scene": 0, "alt": "Ảnh sân"}]))
    assert "bai-thu-2.jpg" not in one and "image_alt: Ảnh sân" in one


def test_default_choice_takes_first_image_then_the_next_ones_inside_the_post():
    assert ba.chosen(_draft()) == (1, [2, 3])
    assert ba.chosen(_draft(hero=2)) == (2, [1, 3])
    assert ba.chosen(_draft(mid=1)) == (2, [1])         # bản nháp cũ: ảnh 1 giữa bài -> đầu bài lấy ảnh khác
    assert ba.chosen(_draft(hero=3, mid=3)) == (3, [])  # không dùng 1 ảnh cho cả 2 chỗ
    assert ba.chosen(_draft(cands=[])) == (None, [])
    six = [{"n": n, "side": "front" if n % 2 else "back", "scene": 0, "alt": f"A{n}"} for n in range(1, 7)]
    assert ba.chosen(_draft(cands=six)) == (1, [2, 3, 4, 5, 6])
    eight = [{"n": n, "side": "front", "scene": 0, "alt": f"A{n}"} for n in range(1, 9)]
    assert ba.chosen(_draft(cands=eight)) == (1, [2, 3, 4, 5, 6, 7])  # tối đa 6 ảnh trong bài


def test_pin_button_adds_and_removes_images_inside_the_post():
    many = [{"n": n, "side": "front" if n % 2 else "back", "scene": 0, "alt": f"A{n}"} for n in range(1, 10)]
    d = _draft(cands=many)
    ba.toggle_inside(d, 5)  # lần bấm đầu: chỉ ảnh anh bấm, không cộng thêm ảnh tự chọn
    assert ba.chosen(d) == (1, [5])
    ba.toggle_inside(d, 2)
    ba.toggle_inside(d, 6)
    assert ba.chosen(d) == (1, [5, 2, 6])
    ba.toggle_inside(d, 2)  # bấm lại = bỏ
    assert ba.chosen(d) == (1, [5, 6])
    ba.toggle_inside(d, 1)  # ảnh đầu bài đem vào trong bài -> đầu bài lấy ảnh khác
    assert ba.chosen(d) == (2, [5, 6, 1])
    for n in (3, 4, 7):
        ba.toggle_inside(d, n)
    note = ba.toggle_inside(d, 8)
    assert "bỏ ảnh 5" in note and ba.chosen(d)[1] == [6, 1, 3, 4, 7, 8]
    assert ba.picks_text(d) == "Đầu bài: ảnh 2 • Trong bài: ảnh 6, ảnh 1, ảnh 3, ảnh 4, ảnh 7, ảnh 8"
    for n in (6, 1, 3, 4, 7, 8):
        ba.toggle_inside(d, n)
    assert ba.chosen(d) == (1, [])  # anh bỏ hết thì bài chỉ có ảnh đầu bài


def test_inside_images_are_spread_between_sections():
    body = "Mở\n\n## A\na\n\n## B\nb\n\n## C\nc\n\n## D\nd\n\n## E\ne"
    four = ba.place_images(body, ["![1](/x1)", "![2](/x2)", "![3](/x3)", "![4](/x4)"])
    order = [four.index(t) for t in ("## A", "![1]", "## B", "![2]", "## C", "![3]", "## D", "![4]", "## E")]
    assert order == sorted(order)
    two = ba.place_images(body, ["![1](/x1)", "![2](/x2)"])
    assert two.index("## B") < two.index("![1]") < two.index("## C") < two.index("## D") < two.index("![2]") < two.index("## E")
    six = ba.place_images(body, [f"![{i}](/x{i})" for i in range(1, 7)])
    assert six.index("## A") < six.index("![1]") and six.index("![6]") < six.index("## E")
    assert [six.index(f"![{i}]") for i in range(1, 7)] == sorted(six.index(f"![{i}]") for i in range(1, 7))
    assert "![2](/x2)\n\n![3](/x3)\n\n## C" in six  # 6 ảnh 4 chỗ: có chỗ 2 ảnh liền nhau
    assert ba.place_images("ngắn", ["![1](/x1)"]).endswith("ngắn\n\n![1](/x1)")
    assert "\n\n![1](/x1)\n\n## C" in ba.place_images("## A\na\n## B\nb\n## C\nc", ["![1](/x1)"])


def test_markdown_lists_only_products_the_article_mentions():
    md = ba.build_markdown(_draft(body="Xem [áo B1](/san-pham/ao-gym-mau-moi-b1-basketball-den).\n\n## A\nx",
                                  topic={"slug": "bai-thu", "keyword": "k", "products": "B1, R4, R9"}))
    assert "\nproducts: B1\n" in md


def test_shots_alternate_front_back_and_scenes_and_continue_on_more():
    d = _draft(cands=[])
    first = ba.plan_shots(d, 6)
    assert first == [(0, "front", "B1"), (1, "back", "B1"), (2, "front", "B1"), (0, "back", "B1"),
                     (1, "front", "B1"), (2, "back", "B1")]
    assert ba.plan_shots(d, 2) == [(0, "front", "B1"), (1, "back", "B1")] and d["shots"] == 8
    only_back = _draft(cands=[], views={"front": None, "back": {"image": 0, "box": [0, 0, 1, 1]}})
    assert {s for _, s, _ in ba.plan_shots(only_back, 4)} == {"back"}


def test_several_products_each_get_front_and_back_and_their_own_caption():
    both = {"front": {"path": "f", "box": [0, 0, 1, 1]}, "back": {"path": "b", "box": [0, 0, 1, 1]}}
    prods = [{"id": "B1", "name": "Áo Thun Gym Oversize Fitman Basketball Championship Đen"},
             {"id": "R4", "name": "Áo Thun Gym Oversize Fitman RAW FTGU Kem Cát (Beige)"},
             {"id": "R9", "name": "Áo Thun Gym Oversize Fitman RAW From The Ground Up Đen Basic"}]
    d = _draft(cands=[], products=prods, views_by={p["id"]: both for p in prods})
    shots = ba.plan_shots(d, 6)
    assert [s[2] for s in shots] == ["B1", "R4", "R9", "B1", "R4", "R9"]
    assert {(pid, side) for _, side, pid in shots} == {(p, s) for p in ("B1", "R4", "R9") for s in ("front", "back")}
    two = _draft(cands=[], products=prods[:2], views_by={p["id"]: both for p in prods})
    assert {(pid, side) for _, side, pid in ba.plan_shots(two, 4)} == {(p, s) for p in ("B1", "R4") for s in ("front", "back")}
    assert ba.cand_alt(d, 1, "back", "R4") == "Ảnh phố - áo RAW FTGU Kem Cát (Beige) R4, mặt sau"
    assert ba._product_views(d, "R9")[0]["id"] == "R9" and ba._product_views(_draft(), "R9")[0]["id"] == "B1"


def test_pick_products_takes_shirts_only_up_to_three():
    cat = [{"id": i, "category": "quan" if i.startswith("SHORT") else "ao"} for i in ("B1", "R4", "SHORT_Q1", "R9", "R1")]
    assert [p["id"] for p in ba.pick_products({"products": "SHORT_Q1, R4, B1, R9, R1"}, cat)] == ["R4", "B1", "R9"]
    assert [p["id"] for p in ba.pick_products({"products": "KHONG"}, cat)] == ["B1"]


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
VIEWS = {"color": "black", "front_design": "one small round orange logo on the left chest",
         "back_design": "a large orange four-panel print", "front": {"path": "f", "box": [0, 0, 1, 1]},
         "back": {"path": "b", "box": [0, 0, 1, 1]}, "logo": {"path": "l", "box": [0, 0, 1, 1]}}


def test_prompts_are_real_photo_style_with_new_model_and_logo_reference():
    cfg = bi.config()
    back = bi.build_prompt_text("old concrete basketball court in Vietnam", "back", VIEWS, cfg)
    assert back.startswith("A candid real photograph, thighs-up framing, his whole head and hair fully inside the frame")
    assert "seen from behind" in back and "from <image1> with a large orange four-panel print on the back" in back
    assert "<image2>" not in back
    front = bi.build_prompt_text("old concrete basketball court in Vietnam", "front", VIEWS, cfg, logo=True)
    assert front.startswith("A candid real photograph, waist-up framing, his whole head")
    assert "of a Vietnamese man in his mid twenties" in front
    assert "T-shirt from <image1>: one small round orange logo on the left chest exactly as in <image2>" in front
    host = bi.build_prompt_text("court", "front", VIEWS, cfg, host=True, logo=True)
    assert "the man from <image1> with the same face" in host and "T-shirt from <image2>" in host
    assert "exactly as in <image3>" in host and "175 cm tall and 85 kg" in host and "175 cm" in back
    plain = bi.build_prompt_text("court", "front", {**VIEWS, "front_design": "plain"}, cfg)
    assert "same plain front as in <image1>" in plain
    for text in (back, front, host, plain):
        low = text.lower()
        for bad in ("turf", "mandate", "8k", "cinematic", "smooth"):
            assert bad not in low
        assert "same soft natural daylight" in text and "no studio light" in low


def test_each_photo_gets_its_own_pose_and_natural_proportions():
    cfg = bi.config()
    assert cfg["model_image"].endswith("fitman_model_face.jpg") and bi.model_path(cfg).exists()
    assert "broad shoulders" not in cfg["build_prompt"] and "big defined arms" not in cfg["build_prompt"]
    host = bi.build_prompt_text("court", "front", VIEWS, cfg, host=True, logo=True, pose=bi.pick_pose(cfg, "front", 0))
    assert "take only his face from <image1>, not its pose, head angle or framing" in host
    assert "normal-sized head for his body" in host
    assert f"He is {cfg['front_poses'][0]}. His head position and gaze follow this action, not <image1>. Setting: court." in host
    fronts = {bi.pick_pose(cfg, "front", i) for i in range(6)}
    backs = {bi.pick_pose(cfg, "back", i) for i in range(5)}
    assert len(fronts) == 6 and len(backs) == 5 and not fronts & backs
    assert not any("bottle" in p for p in cfg["front_poses"] + cfg["back_poses"])  # chai nước vẽ hỏng (23/12)
    back = bi.build_prompt_text("court", "back", VIEWS, cfg, pose=bi.pick_pose(cfg, "back", 1))
    assert "He is standing still with both hands on his hips, looking straight ahead. Setting: court." in back
    assert not any("one side" in p or "turning his head" in p for p in cfg["front_poses"])
    from PIL import Image
    face = Image.open(bi.model_path(cfg))
    assert face.width < 1000 and face.height <= 1000  # chỉ mặt tới cổ
    d = _draft(cands=[])
    first = ba.pose_variant(d, "front")
    d["poses_used"] = {"front": 2}
    assert ba.pose_variant(d, "front") == first + 2 and ba.pose_variant(d, "back") == first
    assert not any(w in sc for sc, _ in ba.FIX_SCENES for w in ("holding", "walking", "smile"))


def test_graph_uses_tested_settings_and_wires_every_reference():
    cfg = bi.config()
    api = bi.build_phase1(["ao.png", "logo.png"], "p", 7, cfg)
    enc = api["8"]["inputs"]
    assert enc["images.image_1"] == ["r1", 0] and enc["images.image_2"] == ["r2", 0]
    assert api["r2"]["inputs"]["image"] == "logo.png" and "images.image_3" not in enc
    k = api["10"]["inputs"]
    assert (k["cfg"], k["steps"], k["sampler_name"], k["scheduler"]) == (1.0, 40, "euler", "simple")
    assert (api["9"]["inputs"]["width"], api["9"]["inputs"]["height"]) == (1536, 1920)
    assert api["4"]["inputs"]["device"] == "auto" and enc["resolution"] == 1024
    assert not any(n["class_type"] == "LoraLoader" for n in api.values())
    _assert_links_ok(api)


def test_render_sends_model_shirt_and_logo_for_front_and_only_shirt_for_back(monkeypatch, tmp_path):
    import types
    sent, graphs = [], []
    model = tmp_path / "m.jpg"
    model.write_bytes(b"m")
    monkeypatch.setattr(bi, "config", lambda: {**bi.DEFAULT_CONFIG, "model_image": str(model)})
    monkeypatch.setitem(sys.modules, "workflow_api", types.SimpleNamespace(
        upload_image=lambda data, name: sent.append(name) or name))
    monkeypatch.setattr(bi, "crop_reference", lambda v, part: b"x" if v.get(part) else None)
    monkeypatch.setattr(bi, "run_comfy", lambda api: graphs.append(api) or b"png")
    monkeypatch.setattr(bi, "_vram_lock", lambda: __import__("threading").Lock())
    img, note = bi.render({"id": "B1"}, "court", "front", VIEWS, 5)
    assert sent == ["fitman_model.png", "blog_B1_front.png", "blog_B1_logo.png"] and img == b"png"
    refs = [graphs[0][f"r{i}"]["inputs"]["image"] for i in (1, 2, 3)]
    assert refs == ["fitman_model.png", "blog_B1_front.png", "blog_B1_logo.png"]
    assert "the man from <image1>" in graphs[0]["8"]["inputs"]["prompt"]
    assert "host_character" not in json.dumps(graphs[0])
    sent.clear()
    bi.render({"id": "B1"}, "court", "back", VIEWS, 5)
    assert sent == ["blog_B1_back.png"]
    sent.clear()  # chưa có ảnh người mẫu -> AI tự vẽ người mẫu, không đưa mặt ai
    monkeypatch.setattr(bi, "config", lambda: {**bi.DEFAULT_CONFIG, "model_image": "khong/co.jpg"})
    bi.render({"id": "B1"}, "court", "front", VIEWS, 5)
    assert sent == ["blog_B1_front.png", "blog_B1_logo.png"]
    with pytest.raises(RuntimeError):
        bi.render({"id": "B1"}, "court", "front", {**VIEWS, "front": None}, 5)


def test_comfy_timeout_cancels_only_our_job(monkeypatch):
    import types
    posts = []

    class R:
        status_code = 200

        def __init__(self, data):
            self._d = data

        def json(self):
            return self._d

    monkeypatch.setitem(sys.modules, "workflow_api", types.SimpleNamespace(COMFYUI_URL="http://c"))
    monkeypatch.setattr(bi.requests, "post", lambda url, json=None, timeout=None: posts.append((url, json)) or R({"prompt_id": "p1"}))
    monkeypatch.setattr(bi.requests, "get", lambda url, timeout=None, params=None: R({}))
    monkeypatch.setattr(bi.time, "sleep", lambda s: None)
    t = iter(range(0, 100000, 1000))
    monkeypatch.setattr(bi.time, "time", lambda: next(t))
    with pytest.raises(TimeoutError):
        bi.run_comfy({"x": {}}, timeout=3600)
    assert ("http://c/queue", {"delete": ["p1"]}) in posts and ("http://c/interrupt", {"prompt_id": "p1"}) in posts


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
    assert cfg["refiner"] is False


def _assert_links_ok(api):
    for node in api.values():
        for v in node["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                assert v[0] in api, f"nối tới node {v[0]} không có"


def test_config_file_overrides_defaults(tmp_path, monkeypatch):
    f = tmp_path / "cfg.json"
    f.write_text(json.dumps({"steps": 30, "use_model": False}), encoding="utf-8")
    monkeypatch.setattr(bi, "CONFIG_PATH", f)
    c = bi.config()
    assert c["steps"] == 30 and c["use_model"] is False and c["cfg"] == 1.0


@pytest.mark.parametrize("pid,color", [("B1", "black"), ("B2", "white")])
def test_basketball_shirts_use_hand_picked_refs_and_texts(tmp_path, monkeypatch, pid, color):
    from PIL import Image
    root = Path(__file__).resolve().parents[2]
    monkeypatch.setattr(bi, "VIEWS_PATH", tmp_path / "views.json")
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: pytest.fail("B1/B2 có sẵn, không hỏi AI"))
    product = {"id": pid, "image_path": str(root / "static/products/items/ao-gym-mau-moi-b1-basketball-den.jpg")}
    v = bi.find_views(product, root / "static", True)
    assert v["color"] == color and "basketball logo" in v["front_design"] and "four-panel" in v["back_design"]
    for part in ("front", "back", "logo"):
        assert v[part]["path"].endswith(f"{pid}_{part}.jpg")
        im = Image.open(io.BytesIO(bi.crop_reference(v, part)))
        assert min(im.size) >= 768


def test_unknown_product_asks_vision_once_and_caches(tmp_path, monkeypatch):
    from PIL import Image
    img = tmp_path / "ao.jpg"
    Image.new("RGB", (1000, 1000), "white").save(img)
    calls = []
    monkeypatch.setattr(bi, "VIEWS_PATH", tmp_path / "views.json")
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: calls.append(1) or {
        "front": {"image": 0, "box": [0.6, 0.6, 0.95, 0.95]}, "back": {"image": 0, "box": [0.0, 0.0, 0.7, 0.6]},
        "logo": {"image": 0, "box": [0.7, 0.7, 0.78, 0.78]}, "color": "cream",
        "front_design": "small R logo on the left chest", "back_design": "large R FTGU block print"})
    p = {"id": "R4", "image_path": str(img)}
    v1 = bi.find_views(p, tmp_path, True)
    v2 = bi.find_views(p, tmp_path, True)
    assert calls == [1] and v1["front"]["box"] == v2["front"]["box"] == [0.6, 0.6, 0.95, 0.95]
    assert v1["front"]["path"] == str(img) and v1["logo"]["box"] == [0.7, 0.7, 0.78, 0.78]
    assert v1["color"] == "cream" and v2["back_design"] == "large R FTGU block print"
    # AI trả khung sai -> bỏ, không vẽ mặt đó
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: {"front": {"image": 0, "box": [0.5, 0.5, 0.4, 0.9]},
                                                         "back": {"image": 3, "box": [0, 0, 1, 1]}})
    v3 = bi.find_views({"id": "R9", "image_path": str(img)}, tmp_path, True)
    assert v3["front"] is None and v3["back"] is None and v3["color"] == "matching"


def test_small_inset_of_the_other_side_is_painted_out_of_the_big_crop(tmp_path):
    from PIL import Image, ImageDraw
    img = tmp_path / "r4.jpg"
    im = Image.new("RGB", (1000, 1000), (120, 120, 120))  # nền xám
    d = ImageDraw.Draw(im)
    d.rectangle([100, 200, 750, 1000], fill=(240, 235, 220))   # áo mặt lưng
    d.ellipse([600, 700, 980, 990], fill=(255, 0, 0))           # ảnh tròn mặt trước (đỏ cho dễ kiểm)
    im.save(img)
    red = lambda p: p[0] > 200 and p[1] < 60 and p[2] < 60  # noqa: E731
    d.ellipse([740, 590, 800, 650], fill=(255, 0, 0))           # đầu người trong ảnh tròn, trên khung áo
    im.save(img)
    v = {"back": {"path": str(img), "box": [0.2, 0.1, 1.0, 0.75]},
         "front": {"path": str(img), "box": [0.7, 0.6, 1.0, 0.98]},
         "inset": {"path": str(img), "box": [0.4, 0.45, 1.0, 1.0]}}  # ảnh tròn to (~45% khung lưng) vẫn che
    back = Image.open(io.BytesIO(bi.crop_reference(v, "back"))).convert("RGB")
    assert not any(red(back.getpixel((x, y))) for x in range(0, back.width, 5) for y in range(0, back.height, 5))
    assert back.getpixel((back.width // 3, back.height // 2)) != (120, 120, 120)  # áo vẫn còn
    front = Image.open(io.BytesIO(bi.crop_reference(v, "front"))).convert("RGB")
    w, h = front.size
    assert red(front.getpixel((w // 2, h // 2)))  # ảnh nhỏ giữ nguyên


def test_side_by_side_models_are_not_painted_over(tmp_path):
    from PIL import Image, ImageDraw
    img = tmp_path / "cbum.jpg"
    im = Image.new("RGB", (1000, 1000), (250, 250, 250))
    ImageDraw.Draw(im).rectangle([400, 300, 950, 1000], fill=(10, 10, 10))  # áo đen người quay lưng
    im.save(img)
    v = {"front": {"path": str(img), "box": [0.425, 0.012, 0.983, 0.516]},
         "back": {"path": str(img), "box": [0.267, 0.363, 1.0, 0.983]}}
    back = Image.open(io.BytesIO(bi.crop_reference(v, "back"))).convert("RGB")
    # điểm áo nằm trong vùng 2 khung đè nhau vẫn là áo đen, không bị tô màu nền
    x = int((0.45 - 0.363 + 0.03 * 0.62) / (0.62 * 1.06) * back.width)
    y = int((0.7 - 0.267 + 0.03 * 0.733) / (0.733 * 1.03) * back.height)
    assert sum(back.getpixel((x, y))) < 100
    assert bi.guessed_print(v, "back") is True
    assert bi.guessed_print({"back": {"path": str(bi.REFS_DIR / "B1_back.jpg")}}, "back") is False


def test_vision_failure_falls_back_to_the_printed_side(tmp_path, monkeypatch):
    from PIL import Image
    img = tmp_path / "ao.jpg"
    Image.new("RGB", (800, 800), "white").save(img)
    monkeypatch.setattr(bi, "VIEWS_PATH", tmp_path / "views.json")
    monkeypatch.setattr(bi, "_ask_vision", lambda paths: (_ for _ in ()).throw(RuntimeError("mất mạng")))
    v = bi.find_views({"id": "R1", "image_path": str(img)}, tmp_path, True)
    assert v["front"] is None and v["back"] == {"path": str(img), "box": [0.0, 0.0, 1.0, 1.0]}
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
    # ảnh cũ của bài giữ làm ảnh để chọn, đúng chỗ cũ; ảnh không đọc được (bai-cu-2 thiếu file) thì bỏ
    assert [(o["src"], o["hero"]) for o in article["old_images"]] == [
        ("/static/blog/bai-cu-1.jpg", True), ("/static/blog/bai-cu-2.jpg", False)]
    assert ba._read_post_image("/static/blog/bai-cu-1.jpg", True) == b"old"
    assert ba._read_post_image("/static/blog/bai-cu-2.jpg", True) is None
    d = _draft(cands=[])
    ba.add_old_candidates(d, [({"src": "a", "alt": "đầu", "hero": True}, b"A"),
                              ({"src": "b", "alt": "giữa", "hero": False}, b"B"),
                              ({"src": "c", "alt": "cuối", "hero": False}, b"C")])
    assert ba.chosen(d) == (1, [2, 3]) and ba.cand_path(d, 3).read_bytes() == b"C"
    d["cands"].append({"n": 4, "side": "front", "scene": 0, "pid": "B1", "alt": "mới"})
    assert ba.chosen(d) == (1, [2, 3])  # ảnh mới vẽ chỉ vào bài khi anh bấm 📍
    ba.toggle_inside(d, 4)
    assert ba.chosen(d) == (1, [2, 3, 4])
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


def test_thumbs_down_drops_the_image_bans_its_pose_and_queues_a_replacement(tmp_path, monkeypatch):
    monkeypatch.setattr(bi, "FEEDBACK_PATH", tmp_path / "fb.json")
    cfg = bi.config()
    laugh = cfg["front_poses"][2]
    d = _draft(hero=2, inside=[1, 3], inside_set=True)
    d["cands"][1]["pose"] = laugh  # ảnh 2: mặt trước, tư thế cười
    assert ba.reject(d, 2, "p")["bad"] is True and ba.reject(d, 2, "p") is None  # bấm 2 lần không sao
    hero, inside = ba.chosen(d)
    assert hero != 2 and 2 not in inside and d["redo"] == [2]
    assert json.loads((tmp_path / "fb.json").read_text(encoding="utf-8"))["bad_poses"]["front"] == [laugh]
    assert laugh not in {bi.pick_pose(cfg, "front", i) for i in range(20)}  # mọi bài sau không dùng nữa
    assert laugh in bi.usable_poses(cfg, "back") or laugh not in cfg["back_poses"]
    shot, replaces = ba.next_shot(d, [])
    assert replaces == 2 and shot == (0, "front", None)  # cùng mặt, bối cảnh kế tiếp (ảnh 2 ở bối cảnh 2/3)
    assert ba.next_shot(d, []) == (None, None)
    ba.reject(d, 3, "p")
    assert ba.unreject(d, 3) and d["redo"] == [] and not d["cands"][2]["bad"]  # lấy lại: không vẽ ảnh thay
    ba.unreject(d, 2)
    assert laugh in {bi.pick_pose(cfg, "front", i) for i in range(20)}


def test_when_every_pose_is_banned_the_full_list_comes_back(tmp_path, monkeypatch):
    monkeypatch.setattr(bi, "FEEDBACK_PATH", tmp_path / "fb.json")
    cfg = bi.config()
    for p in cfg["back_poses"]:
        bi.ban_pose("back", p)
    assert bi.usable_poses(cfg, "back") == cfg["back_poses"]


def test_replacement_is_drawn_with_a_new_pose_and_says_which_image_it_replaces(tmp_path, monkeypatch):
    import asyncio
    monkeypatch.setattr(bi, "FEEDBACK_PATH", tmp_path / "fb.json")
    monkeypatch.setattr(ba, "DRAFT_DIR", tmp_path)
    cfg = bi.config()
    d = _draft(cands=[{"n": 5, "side": "front", "scene": 1, "pid": "B1", "alt": "Ảnh phố", "pose": ""}])
    d["cands"][0]["pose"] = bi.pick_pose(cfg, "front", ba.pose_variant(d, "front"))
    ba.reject(d, 5)
    drawn, sent = [], []
    monkeypatch.setattr(ba, "render_candidate",
                        lambda d, sc, side, pid, variant=None, pose=None: drawn.append((sc, side, pose)) or (b"jpg", "Qwen"))
    monkeypatch.setattr(ba, "cand_alt", lambda d, sc, side, pid: "alt")
    monkeypatch.setattr(ba, "_pick_keyboard", lambda i, n: None)
    monkeypatch.setattr(ba, "_send_summary", lambda bot, chat, d: asyncio.sleep(0))

    async def fake_tg(func, *a, **kw):
        sent.append(kw.get("caption") or kw.get("text"))
    monkeypatch.setattr(ba, "_tg", fake_tg)
    import types
    bot = types.SimpleNamespace(send_photo=None, send_message=None)
    asyncio.run(ba._draw(bot, 1, d, 0))
    assert len(drawn) == 1 and drawn[0][:2] == (2, "front") and drawn[0][2] != d["cands"][0]["pose"]
    new = d["cands"][-1]
    assert new["n"] == 6 and new["pose"] == drawn[0][2] and not new.get("bad")
    assert sent[0].startswith("(Thay ảnh 5) Ảnh 6") and ba.chosen(d)[0] == 6


def test_only_the_pose_reason_bans_the_pose(tmp_path, monkeypatch):
    monkeypatch.setattr(bi, "FEEDBACK_PATH", tmp_path / "fb.json")
    cfg = bi.config()
    laugh = cfg["front_poses"][2]
    d = _draft()
    d["cands"][0]["pose"] = laugh
    ba.reject(d, 1, "l")  # áo trắng sáng quá (kyle 24/12): bỏ ảnh, vẽ lại, KHÔNG cấm tư thế
    assert d["cands"][0]["bad"] and d["redo"] == [1] and laugh in bi.usable_poses(cfg, "front")
    assert "lỗi ánh sáng" in ba.reject_note("l") and "không dùng nữa" in ba.reject_note("p")
    assert ba.unreject(d, 1) and laugh in bi.usable_poses(cfg, "front")


def test_white_shirt_is_told_to_follow_the_scene_light_and_its_reference_is_toned_down():
    cfg = bi.config()
    white = {**VIEWS, "color": "white"}
    p = bi.build_prompt_text("court", "front", white, cfg, host=True, logo=True)
    assert "never pure glowing white" in p and "clearly darker than the sky" in p
    sc = "A neighborhood court with trees. The sky is overcast with soft, even daylight."
    p2 = bi.build_prompt_text(sc, "front", white, cfg, host=True, logo=True)
    assert "overcast" not in p2 and "Setting: A neighborhood court with trees. Late afternoon sun" in p2
    assert "overcast" in bi.build_prompt_text(sc, "front", VIEWS, cfg)  # áo đen giữ nguyên bối cảnh
    assert bi.light_scene(sc, {**cfg, "light_shirt_scene": ""}) == sc
    assert "never pure glowing white" not in bi.build_prompt_text("court", "front", {**VIEWS, "color": "black"}, cfg)
    assert bi.is_light_shirt({"color": "cream"}) and not bi.is_light_shirt({"color": "black"})
    cream = bi.build_prompt_text("court", "front", {**VIEWS, "color": "cream"}, cfg, host=True, logo=True)
    assert "keeps its warm cream color" in cream and "grey-white" not in cream  # kem không ngả xám (R4 24/12)
    assert bi.shirt_ref_scale({"color": "cream"}, cfg) == 1 and bi.shirt_ref_scale({"color": "white"}, cfg) == 0.9
    assert bi.shirt_ref_scale({"color": "black"}, cfg) == 1
    r4 = {"id": "R4", "color": "Kem Cát", "name": "Áo RAW FTGU Kem Cát (Beige)"}
    v = bi.with_product_color(r4, {**VIEWS, "color": "off-white"})  # AI đọc ảnh R4 ra off-white
    assert v["color"] == "cream" and bi.is_cream_shirt(v)
    assert bi.with_product_color({"id": "B2", "color": "Trắng"}, {"color": "white"}) == {"color": "white"}
    assert bi.with_product_color({"id": "CBUM_11", "color": "Trắng Kem"}, {"color": "off-white"})["color"] == "off-white"
    from PIL import Image
    out = Image.open(io.BytesIO(bi.tone_down(_png((40, 40), "white"), 0.9)))
    assert out.getpixel((5, 5)) == (229, 229, 229)
    assert bi.tone_down(b"x", 1) == b"x"


def test_shirt_fit_is_oversized_whatever_the_reference_photo_shows():
    cfg = bi.config()  # kyle 24/12: áo kem R4 nhìn nhỏ, ảnh mẫu R4 là người mặc áo vừa người
    front = bi.build_prompt_text("court", "front", {**VIEWS, "color": "cream"}, cfg, host=True, logo=True)
    assert "from <image2>: " in front and "Take only the color and print of the shirt from <image2>, not how it fits" in front
    assert front.index("loose and boxy with dropped shoulders") < front.index("Realistic adult proportions")
    assert "one size too big" not in front  # kyle 24/12: rộng quá, form GH2 là đủ
    back = bi.build_prompt_text("court", "back", VIEWS, cfg)
    assert "Take only the color and print of the shirt from <image1>" in back and "loose and boxy" in back
