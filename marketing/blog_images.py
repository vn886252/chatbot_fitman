"""
ẢNH CHO BÀI BLOG (ComfyUI + Qwen Image 2.1 trên máy kyle)
=========================================================
Khác ảnh video/fanpage ở chỗ:
  - Mỗi ảnh có hướng: "front" (người mẫu quay trước, tham chiếu ảnh MẶT TRƯỚC áo) hoặc
    "back" (quay lưng, tham chiếu ảnh MẶT SAU áo). Ảnh mặt trước/sau tự cắt ra từ ảnh sản phẩm
    nhờ AI nhìn ảnh (OpenAI), lưu sẵn vào blog_views.json để lần sau khỏi hỏi lại.
  - Workflow riêng (không dùng câu lệnh kiểu video "on the turf", "MANDATE", "8k cinematic" vì ra
    ảnh như 3D/ảnh ghép): cfg 1, 40 bước euler/simple, khung 4:5 vẽ thẳng 1536x1920, chụp từ
    giữa đùi trở lên (khỏi lộ chân bị méo), câu lệnh tả ánh sáng của người khớp với cảnh.
    Thử trên máy kyle 22/12: ~2 phút/ảnh.
  - Người mẫu chính FITMAN (kyle chọn 22/12, gym 1m75 85kg): assets/fitman_model/fitman_model.jpg chụp
    trời râm. KHÔNG dùng host_character.jpg cũ (đèn studio tối làm ảnh như ghép, kyle chê 22/12).
    Mặt trước: <image1> người mẫu + <image2> áo mặt trước + <image3> logo ngực chụp cận (chữ nhỏ quanh
    logo mới đúng). Mặt sau: chỉ áo mặt sau, câu lệnh tả tóc + thân hình như người mẫu.
  - Lớp làm thật (tuỳ chọn, mặc định tắt vì thử 22/12 làm méo chữ logo): vẽ lại cả ảnh với denoise
    thấp, có LoRA Lenovo UltraReal nếu máy có file. KHÔNG dùng LoRA fedor_bypass.
Tham số chỉnh được trong blog_image_config.json (cùng thư mục), không cần sửa code.
"""
import io
import os
import json
import re
import time
import uuid
import base64
import random
import logging
import threading
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "blog_image_config.json"
VIEWS_PATH = Path(os.getenv("BLOG_VIEWS_PATH", str(BASE_DIR / "blog_views.json")))  # AI tìm, lưu trên máy
VIEWS_SEED_PATH = BASE_DIR / "blog_views_seed.json"  # khung mặt trước/sau đã kiểm bằng mắt, có trong repo
# Tư thế anh bấm 👎 "ảnh ảo" trong Telegram: các lần vẽ sau (mọi bài) không dùng nữa. Lưu trên máy.
FEEDBACK_PATH = Path(os.getenv("BLOG_FEEDBACK_PATH", str(BASE_DIR / "blog_image_feedback.json")))
logger = logging.getLogger("blog_images")


_own_lock = threading.Lock()


def _vram_lock():
    """Dùng chung khoá với bài fanpage để không 2 việc vẽ cùng lúc (VRAM 16GB)."""
    try:
        import fanpage_agent
        return fanpage_agent._render_lock
    except Exception:
        return _own_lock

DEFAULT_CONFIG = {
    "unet": "qwen_image_2.1_int8_convrot.safetensors",
    "clip": "qwen3vl_8b_int8_convrot.safetensors",
    "vae": "qwen_image_2.1_vae_bf16.safetensors",
    "width": 1536, "height": 1920, "ref_resolution": 1024,
    "steps": 40, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple", "cache_device": "auto",
    # Người mẫu chính FITMAN (kyle chọn 22/12): ảnh tham chiếu chụp trời râm, dùng cho ảnh mặt trước.
    # KHÔNG dùng host_character.jpg cũ (đèn studio tối làm ảnh như ghép). Chưa có file thì AI tự vẽ người mẫu.
    "use_model": True,
    # Chỉ đưa MẶT (cắt tới cổ, xoay thẳng cho 2 mắt ngang): đưa nửa người / mặt nghiêng thì AI chép luôn dáng
    # đứng + đầu nghiêng y hệt ở mọi ảnh (kyle 23/12). Thử trên máy 23/12: đầu thẳng, tư thế đổi theo câu lệnh.
    "model_image": "assets/fitman_model/fitman_model_face.jpg",
    # Bản cũ "broad shoulders, thick chest, big defined arms" làm vai quá to, đầu nhìn nhỏ (kyle 23/12)
    # Kyle 24/12 13h14: người mẫu mặc R4 nhìn nhỏ. Thử trên máy: "big, broad shoulders, thick arms" (Ảnh 2) làm đầu
    # nhỏ lại ở B2/R9 (vai/đầu 2.56-2.63); mức giữa này người chắc hơn mà đầu cân (2.46-2.53, ảnh bài size 2.40-2.45).
    "build_prompt": ("a solid gym-trained build, about 175 cm tall and 85 kg: solid broad chest and strong arms, flat "
                     "stomach, not a bodybuilder"),
    "proportion_prompt": ("Realistic adult proportions: a normal-sized head for his body, a normal neck, shoulders "
                          "only about three head-widths wide, nothing exaggerated."),
    # Mỗi ảnh một tư thế khác nhau (ảnh thứ n lấy tư thế thứ n), tránh kiểu đứng thẳng nghiêng đầu nhìn máy.
    # Tư thế quay đầu / nhìn sang bên thử 23/12 không ăn (mặt tham chiếu nhìn thẳng) nên không dùng.
    # Uống nước bỏ (thử 23/12: chai còn nguyên nắp, chạm mũi, nhìn là biết AI).
    "front_poses": [
        "walking toward the camera mid-stride, looking ahead past the camera, arms swinging naturally",
        "standing relaxed with his weight on one leg and one hand in his shorts pocket",
        "laughing at something off camera, head upright, shoulders relaxed",
        "pulling the hem of his shirt straight with both hands, glancing down at it",
        "standing square to the camera with arms crossed loosely, head level, calm confident face",
        "leaning one shoulder against a wall, looking at the camera with a small smile, head level",
        "holding a basketball under one arm with a relaxed half smile",
    ],
    "back_poses": [
        "walking away from the camera mid-stride",
        "standing still with both hands on his hips, looking straight ahead",
        "holding a basketball low at his side with one hand, standing relaxed",
        "standing slightly turned to the right, head turned so only his ear and cheek show",
        "resting both hands on the back of his head for a moment, elbows out, looking ahead",
    ],
    "front_framing": "waist-up framing",   # nửa người: chữ quanh logo ngực mới rõ
    "back_framing": "thighs-up framing",
    "light_prompt": ("Shot on location in one single exposure: the man and the background share the same soft natural "
                     "daylight, the same white balance and the same contrast. Soft shadow under his chin, in the shirt "
                     "folds and under the sleeves; light bounced from the ground fills his arms. No studio light, no "
                     "rim light, no cutout edges."),
    # Áo trắng/kem: ảnh sản phẩm là áo trắng tinh phẳng chụp studio, AI chép y vậy nên áo "phát sáng" lệch với
    # trời râm (kyle 24/12, Ảnh 5 B2). Dặn áo ăn theo ánh sáng cảnh + làm tối nhẹ ảnh áo trước khi đưa AI.
    # Thử 24/12: chỉ dặn "đừng trắng phát sáng" + làm tối ảnh áo thì Qwen vẫn kéo áo về trắng tinh (trời râm đều
    # thì áo không có mặt tối). Cần ánh sáng có hướng để áo có chỗ sáng chỗ tối + phơi sáng theo trời như ảnh điện thoại.
    "light_shirt_prompt": ("The phone exposed for the bright sky, so the man and his white shirt come out a little darker "
                           "than the sky: the shirt is a light warm grey-white, clearly darker than the sky, with "
                           "visible grey shade on the side turned away from the sun, in the folds, under the sleeves "
                           "and where his arms block the light, never pure glowing white, not like a pasted product photo."),
    # Áo kem: câu áo trắng làm kem ngả xám (thử R4 24/12) -> dặn giữ màu kem ấm, không làm tối ảnh áo
    "cream_shirt_prompt": ("The phone exposed for the bright sky, so the man and his cream shirt come out a little darker "
                           "than the sky; the shirt keeps its warm cream color in the sunlit parts (clearly cream, not "
                           "grey and not white), with soft warm beige shade on the side turned away from the sun, in the "
                           "folds and under the sleeves, never glowing, not like a pasted product photo."),
    # Câu ánh sáng thay cho "trời râm, sáng đều" trong bối cảnh khi áo trắng/kem ("" = giữ bối cảnh như AI viết)
    "light_shirt_scene": ("Late afternoon sun comes low from one side through the trees, so soft leaf shadows fall "
                          "across him and one side of his body and shirt is in shade."),
    "light_shirt_ref_scale": 0.9,  # nhân độ sáng ảnh áo trắng (1 = giữ nguyên; thử 0.6-0.75 không tối thêm)
    # Kyle 24/12: áo kem R4 nhìn nhỏ, người mẫu cũng nhỏ, không rộng như áo trắng B2. Ảnh mặt trước R4 là ảnh
    # tròn nhỏ người mẫu da màu mặc áo vừa người -> AI chép luôn độ ôm. Tả form oversize cụ thể + chỉ lấy màu, hình in.
    "fit_prompt": ("The T-shirt is clearly oversized on him, one size too big, streetwear fit: very wide boxy body that "
                   "hangs straight and loose from the chest without touching his waist, with a wide gap of air at both "
                   "sides, shoulder seams dropped well down onto his upper arms, wide roomy sleeves reaching his elbows, "
                   "hem below the hips; thick heavy cotton with real wrinkles."),
    "fit_take": "Take only the color and print of the shirt from {ref}, not how it fits or the body of anyone wearing it.",
    "body_prompt": "Real skin with pores, slightly uneven tan, clean skin with no tattoos; natural proportions.",
    "camera_prompt": ("Ordinary phone snapshot at eye level by a friend, everything from the man to the background "
                      "reasonably in focus, slightly flat true-to-life colors, mild sensor noise."),
    "negative": "",  # cfg 1 thì câu phủ định không có tác dụng
    # Lớp làm thật (img2img denoise thấp): thử 22/12 không đẹp hơn mà làm méo chữ logo -> tắt
    "refiner": False, "refiner_lora": "lenovo_qwen21.safetensors", "refiner_strength": 0.6,
    "refiner_denoise": 0.35, "refiner_steps": 20, "refiner_cfg": 1.0,
}


def config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        logger.warning(f"blog_image_config.json lỗi, dùng mặc định: {e}")
    return cfg


# ------------------------------------------------------------------
# ẢNH THAM CHIẾU MẶT TRƯỚC / MẶT SAU / LOGO NGỰC + LỜI TẢ ÁO
# ------------------------------------------------------------------
# Ảnh rõ đã chọn tay cho từng mẫu: assets/blog_refs/<MÃ>_front.jpg, _back.jpg, _logo.jpg (logo ngực chụp cận)
REFS_DIR = BASE_DIR / "assets" / "blog_refs"
WHOLE = [0.0, 0.0, 1.0, 1.0]
PARTS = ("front", "back", "logo")
TEXTS = ("color", "front_design", "back_design")


def reference_sources(product: dict, static_dir: Path) -> list[Path]:
    """Ảnh sản phẩm + ảnh người mẫu riêng của mẫu đó nếu có (vd new_models/model_B1.jpg có mặt trước)."""
    out = [Path(product["image_path"])]
    extra = static_dir / "products" / "new_models" / f"model_{product['id']}.jpg"
    if extra.exists():
        out.append(extra)
    return out


VISION_PROMPT = """Các ảnh dưới đây là ảnh sản phẩm của 1 chiếc áo thun (ảnh số 0, 1...). Một ảnh có thể ghép nhiều góc
(áo trải phẳng mặt trước, mặt sau, người mẫu mặc, ảnh tròn nhỏ ở góc). Tìm khung chứa rõ nhất:
- "front": MẶT TRƯỚC của áo (ngực áo, cổ áo tròn phía trước),
- "back": MẶT SAU của áo (lưng áo),
- "logo": hình in nhỏ trên ngực áo (nếu mặt trước có hình in nhỏ), khung sát quanh hình in.
Ưu tiên ảnh áo trải phẳng, nếu không có thì người mẫu mặc nhưng khung bắt đầu từ cổ áo (không lấy đầu/mặt/mũ).
Ảnh hay có 1 ảnh tròn nhỏ ở góc (người mẫu mặc mặt kia): khung của góc lớn cố tránh ảnh tròn đó nếu được,
và trả thêm "inset": khung bao TRỌN ảnh tròn nhỏ đó (cả viền và đầu người trong đó), không có thì null.
Khung front/back lấy trọn áo: cả 2 tay áo và gấu áo. Toạ độ chuẩn hoá 0-1 theo ảnh đó: [ymin, xmin, ymax, xmax].
Góc nào không có trong ảnh nào thì để null. Kèm lời tả TIẾNG ANH ngắn để AI vẽ ảnh:
- "color": màu áo, vd "black", "cream", "off-white"
- "front_design": hình in mặt trước, vd "one small round orange basketball logo on the left chest"; trơn thì "plain"
- "back_design": hình in mặt sau, vd "a large orange four-panel basketball print with the words BASKETBALL CHAMPIONSHIP"; trơn thì "plain"
Chỉ trả JSON:
{"front": {"image": 0, "box": [ymin, xmin, ymax, xmax]} hoặc null, "back": {...} hoặc null, "logo": {...} hoặc null,
 "inset": {...} hoặc null, "color": "...", "front_design": "...", "back_design": "..."}"""


def _load_views() -> dict:
    try:
        return json.loads(VIEWS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_views(data: dict) -> None:
    tmp = VIEWS_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, VIEWS_PATH)


def _ask_vision(paths: list[Path]) -> dict:
    key = os.getenv("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Thiếu OPENAI_API_KEY")
    content = [{"type": "text", "text": VISION_PROMPT}]
    for i, p in enumerate(paths):
        b64 = base64.b64encode(_small_jpeg(Path(p).read_bytes())).decode()
        content += [{"type": "text", "text": f"Ảnh số {i}:"},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}]
    last = ""
    for model in [os.getenv("BLOG_VISION_MODEL", "").strip() or "gpt-6.2-sol", "gpt-4o-mini"]:
        r = requests.post("https://api.openai.com/v1/chat/completions", timeout=120,
                          headers={"Authorization": f"Bearer {key}"},
                          json={"model": model, "messages": [{"role": "user", "content": content}],
                                "response_format": {"type": "json_object"}})
        if r.ok:
            return json.loads(r.json()["choices"][0]["message"]["content"])
        last = f"{model}: {r.status_code} {r.text[:200]}"
        logger.warning(f"AI nhìn ảnh lỗi {last}")
    raise RuntimeError(f"AI nhìn ảnh lỗi {last}")


def _small_jpeg(data: bytes, side: int = 1024) -> bytes:
    from PIL import Image
    im = Image.open(io.BytesIO(data)).convert("RGB")
    im.thumbnail((side, side))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    return buf.getvalue()


def _valid_box(v, paths: list[Path], min_area: float = 0.04):
    """{"image": i, "box": [...]} của AI -> {"path", "box"} nếu hợp lệ."""
    try:
        i = int(v["image"])
        y1, x1, y2, x2 = [float(x) for x in v["box"]]
        if 0 <= i < len(paths) and 0 <= y1 < y2 <= 1 and 0 <= x1 < x2 <= 1 and (y2 - y1) * (x2 - x1) > min_area:
            return {"path": str(paths[i]), "box": [y1, x1, y2, x2]}
    except Exception:
        pass
    return None


def _text(v, default: str) -> str:
    v = str(v or "").strip().replace("\n", " ")
    return v[:200] if v else default


def find_views(product: dict, static_dir: Path, back_print: bool) -> dict:
    """Ảnh tham chiếu {"front"/"back"/"logo": {"path", "box"} | None} + lời tả áo tiếng Anh.

    Thứ tự: ảnh chọn tay trong assets/blog_refs -> lời tả trong blog_views_seed.json -> đã hỏi AI (blog_views.json)
    -> hỏi AI nhìn ảnh sản phẩm (lưu lại). Không hỏi được AI thì ảnh sản phẩm chính = mặt có hình in."""
    key = product["id"].upper()
    paths = reference_sources(product, static_dir)
    try:
        seed = json.loads(VIEWS_SEED_PATH.read_text(encoding="utf-8")).get(key, {})
    except Exception:
        seed = {}
    v = {k: ({"path": str(REFS_DIR / f"{key}_{k}.jpg"), "box": WHOLE} if (REFS_DIR / f"{key}_{k}.jpg").exists() else None)
         for k in PARTS}
    v.update({k: seed[k] for k in TEXTS if seed.get(k)})
    if not (v["front"] or v["back"]) or not all(v.get(k) for k in TEXTS):
        cache = _load_views()
        found = cache.get(key)
        if not found or found.get("n") != len(paths):
            try:
                raw = _ask_vision(paths)
                found = {k: _valid_box(raw.get(k), paths, 0.003 if k == "logo" else 0.04) if raw.get(k) else None
                         for k in PARTS + ("inset",)}
                found.update({k: _text(raw.get(k), "") for k in TEXTS})
                found["n"] = len(paths)
                cache[key] = found
                _save_views(cache)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Không tìm được mặt trước/sau cho {key}: {e}")
                whole = {"path": str(paths[0]), "box": WHOLE}
                found = {"front": None if back_print else whole, "back": whole if back_print else None, "logo": None}
        if not (v["front"] or v["back"]):
            v.update({k: found.get(k) for k in PARTS + ("inset",)})
        for k in TEXTS:
            v[k] = v.get(k) or found.get(k) or ""
    v["color"] = v.get("color") or "matching"
    return v


def _overlap(a: list, b: list) -> list | None:
    y1, x1 = max(a[0], b[0]), max(a[1], b[1])
    y2, x2 = min(a[2], b[2]), min(a[3], b[3])
    return [y1, x1, y2, x2] if y1 < y2 and x1 < x2 else None


def _background_color(im, holes: list) -> tuple:
    """Màu nền ảnh: trung vị các góc ảnh không nằm trong ảnh tròn (thường là tường/nền chụp)."""
    w, h = im.size
    k = max(4, min(w, h) // 40)
    pixels = []
    for cx, cy in ((0, 0), (w - k, 0), (0, h - k), (w - k, h - k)):
        nx, ny = (cx + k / 2) / w, (cy + k / 2) / h
        if any(b[0] <= ny <= b[2] and b[1] <= nx <= b[3] for b in holes):
            continue
        patch = im.crop((cx, cy, cx + k, cy + k))
        pixels += [patch.getpixel((x, y)) for x in range(k) for y in range(k)]
    if not pixels:
        pixels = [im.getpixel((x, y)) for x in range(0, w, max(1, w // 60)) for y in range(0, h, max(1, h // 60))]
    return tuple(sorted(c[i] for c in pixels)[len(pixels) // 2] for i in range(3))


def crop_reference(views: dict, part: str) -> bytes | None:
    """Cắt ảnh tham chiếu. Nếu trong khung có lẫn ảnh nhỏ của góc kia (vd ảnh tròn mặt trước nằm đè góc
    ảnh mặt lưng của các mẫu RAW/CBUM) thì tô vùng đó bằng màu nền để AI không chép người/mặt trong đó."""
    from PIL import Image, ImageDraw
    v = views.get(part)
    if not v:
        return None
    im = Image.open(v["path"]).convert("RGB")
    w, h = im.size
    y1, x1, y2, x2 = v["box"]
    pad_x, pad_y = 0.03 * (x2 - x1), 0.03 * (y2 - y1)
    box = (max(0, int((x1 - pad_x) * w)), max(0, int((y1 - pad_y) * h)),
           min(w, int((x2 + pad_x) * w)), min(h, int((y2 + pad_y) * h)))
    crop = im.crop(box)
    area = (y2 - y1) * (x2 - x1)
    padded = [box[1] / h, box[0] / w, box[3] / h, box[2] / w]
    holes = []  # (khung chuẩn hoá, hình)
    inset = views.get("inset")
    others = ("inset",) if inset and inset.get("path") == v["path"] else ("front", "back")
    for other in others:
        o = views.get(other)
        if other == part or not o or o.get("path") != v["path"]:
            continue
        ob = o["box"]
        # chỉ che ảnh NHỎ nằm đè (ảnh tròn/ô nhỏ ở góc). 2 người mẫu đứng cạnh nhau (CBUM_01) thì không che:
        # che theo khung người bên cạnh làm mất nửa hình in (thử 22/12)
        # ảnh tròn (inset) thì luôn che, dù to (R4: 49% khung lưng)
        if (ob[2] - ob[0]) * (ob[3] - ob[1]) < (1 if other == "inset" else 0.35) * area and _overlap(padded, ob):
            # ảnh tròn: tô elip (tô chữ nhật theo khung AI thì mất luôn hình in, thử R4 22/12)
            holes.append((ob, "ellipse" if other == "inset" else "rect"))
    if holes:
        fill = _background_color(im, [hb for hb, _ in holes])
        draw = ImageDraw.Draw(crop)
        for (hy1, hx1, hy2, hx2), shape in holes:
            m = 0.02  # lấn thêm 2% để che cả viền trắng
            xy = [(hx1 - m) * w - box[0], (hy1 - m) * h - box[1], (hx2 + m) * w - box[0], (hy2 + m) * h - box[1]]
            (draw.ellipse if shape == "ellipse" else draw.rectangle)(xy, fill=fill)
    if min(crop.size) < 768:
        s = 768 / min(crop.size)
        crop = crop.resize((int(crop.width * s), int(crop.height * s)), Image.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    return buf.getvalue()


# ------------------------------------------------------------------
# CÂU LỆNH + CHẠY COMFYUI
# ------------------------------------------------------------------
LIGHT_WORDS = ("white", "off-white", "cream", "ivory", "beige", "trắng", "kem", "sand")
CREAM_WORDS = ("cream", "ivory", "beige", "kem", "sand", "ecru")


FLAT_LIGHT = re.compile(r"[^.]*\b(overcast|even daylight|soft daylight|cloudy|diffused|flat light)\b[^.]*\.?\s*",
                        re.IGNORECASE)


def light_scene(scene: str, cfg: dict) -> str:
    """Áo trắng/kem: bỏ câu "trời râm sáng đều" AI viết trong bối cảnh, thay bằng nắng xiên qua tán cây."""
    extra = (cfg.get("light_shirt_scene") or "").strip()
    if not extra:
        return scene
    kept = FLAT_LIGHT.sub("", scene.strip()).strip().rstrip(".")
    return f"{kept}. {extra.rstrip('.')}" if kept else extra.rstrip(".")


def is_light_shirt(views: dict) -> bool:
    """Áo màu sáng (trắng, kem...): cần dặn riêng về ánh sáng."""
    color = str(views.get("color") or "").lower()
    return any(w in color for w in LIGHT_WORDS)


def is_cream_shirt(views: dict) -> bool:
    color = str(views.get("color") or "").lower()
    return any(w in color for w in CREAM_WORDS)


def with_product_color(product: dict, views: dict) -> dict:
    """Màu áo theo danh mục shop thắng màu AI đọc ảnh: R4 "Kem Cát (Beige)" bị AI đọc thành "off-white" nên vẽ
    ra áo xám (24/12). Danh mục ghi kem/beige thì gọi áo là "cream"."""
    txt = f"{product.get('color', '')} {product.get('name', '')}".lower()
    if any(w in txt for w in ("trắng", "white")):  # "Trắng Kem" (CBUM_11) = trắng ngà, không ép thành kem
        return views
    if any(w in txt for w in CREAM_WORDS) and not is_cream_shirt(views):
        return {**views, "color": "cream"}
    return views


def shirt_ref_scale(views: dict, cfg: dict) -> float:
    """Làm tối ảnh áo chỉ cho áo trắng; áo kem giữ nguyên (tối đi là ngả xám)."""
    if not is_light_shirt(views) or is_cream_shirt(views):
        return 1.0
    return float(cfg.get("light_shirt_ref_scale", 1))


def tone_down(png: bytes, scale: float) -> bytes:
    """Làm tối nhẹ ảnh áo trắng để AI không chép kiểu trắng tinh phát sáng của ảnh sản phẩm."""
    if not png or scale >= 1:
        return png
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert("RGB").point(lambda x: int(x * scale))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _plain(design: str) -> bool:
    return not design or design.strip().lower() in ("plain", "none", "trơn")


def model_path(cfg: dict) -> Path | None:
    p = BASE_DIR / cfg.get("model_image", "")
    return p if cfg.get("use_model") and cfg.get("model_image") and p.is_file() else None


def load_feedback() -> dict:
    try:
        return json.loads(FEEDBACK_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def ban_pose(side: str, pose: str, banned: bool = True) -> None:
    """Anh bấm 👎 thì cấm tư thế này cho các ảnh sau; bấm ↩️ Lấy lại thì bỏ cấm."""
    if not pose:
        return
    data = load_feedback()
    bad = data.setdefault("bad_poses", {}).setdefault(side, [])
    if banned and pose not in bad:
        bad.append(pose)
    elif not banned and pose in bad:
        bad.remove(pose)
    tmp = FEEDBACK_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, FEEDBACK_PATH)


def usable_poses(cfg: dict, side: str) -> list[str]:
    """Tư thế còn dùng được = danh sách trong cấu hình trừ tư thế anh đã chê. Chê hết thì dùng lại cả danh sách."""
    poses = cfg.get(f"{side}_poses") or []
    bad = set(load_feedback().get("bad_poses", {}).get(side, []))
    return [p for p in poses if p not in bad] or poses


def pick_pose(cfg: dict, side: str, variant: int | None) -> str:
    poses = usable_poses(cfg, side)
    if not poses:
        return ""
    return poses[variant % len(poses)] if variant is not None else random.choice(poses)


def build_prompt_text(scene: str, side: str, views: dict, cfg: dict, host: bool = False, logo: bool = False,
                      pose: str = "") -> str:
    """Câu lệnh kiểu ảnh chụp thật. Thứ tự ảnh: [người mẫu] + áo (+ logo ngực nếu mặt trước có)."""
    build = cfg.get("build_prompt", "an athletic build")
    if is_light_shirt(views):
        scene = light_scene(scene, cfg)
    scene = scene.strip().rstrip(".")
    color = views.get("color") or "matching"
    light_shirt = ""
    if is_light_shirt(views):
        key = "cream_shirt_prompt" if is_cream_shirt(views) else "light_shirt_prompt"
        light_shirt = f"{cfg.get(key) or cfg.get('light_shirt_prompt', '')} "
    tail = (f"{light_shirt}{cfg.get('proportion_prompt', '')} {cfg['light_prompt']} "
            f"{cfg['body_prompt']} {cfg['camera_prompt']}").strip()

    def fit(ref: str) -> str:
        take = (cfg.get("fit_take") or "").format(ref=ref)
        return f"{take} {cfg['fit_prompt']}".strip()
    pose = pose.strip().rstrip(".")
    head_ok = "his whole head and hair fully inside the frame with clear space above his head"
    if side == "back":
        design = views.get("back_design", "")
        print_txt = "the same back as in <image1>" if _plain(design) else f"{design} on the back exactly as in <image1>"
        pose_txt = f"He is {pose}. " if pose else ""
        return (f"A candid real photograph, {cfg['back_framing']}, {head_ok}, of a young Vietnamese man with short black "
                f"hair and {build}, seen from behind, turned away from the camera, his face not visible. "
                f"{pose_txt}Setting: {scene}. He wears the {color} T-shirt from <image1> with {print_txt}; the shirt is lit by the scene. "
                f"{fit('<image1>')} {tail}")
    n = 2 if host else 1
    shirt, logo_ref = f"<image{n}>", f"<image{n + 1}>"
    design = views.get("front_design", "")
    if _plain(design):
        front = f"the same plain front as in {shirt}"
    elif logo:
        front = f"{design} exactly as in {logo_ref}; the rest of the front plain {color}"
    else:
        front = f"{design} exactly as in {shirt}; nothing else printed on the front"
    who = (f"the man from <image1> with the same face, hair and skin tone (take only his face from <image1>, not "
           f"its pose, head angle or framing), with {build}"
           if host else f"a Vietnamese man in his mid twenties with short black hair and {build}")
    # Tư thế đặt ngay sau phần tả người + dặn đầu/mắt theo động tác chứ không theo ảnh mặt (thử 23/12 mới ăn)
    pose_txt = (f"He is {pose}. His head position and gaze follow this action, not "
                f"{'<image1>' if host else 'a posed look'}. " if pose else "")
    return (f"A candid real photograph, {cfg['front_framing']}, {head_ok}, of {who}, front of his body toward the camera. "
            f"{pose_txt}Setting: {scene}. He wears the {color} T-shirt from {shirt}: {front}. {fit(shirt)} {tail}")


def guessed_print(views: dict, side: str) -> bool:
    """Ảnh tham chiếu lấy từ ảnh ghép nhiều góc (không phải ảnh chọn tay): chữ nhỏ trên áo dễ bị AI đoán sai."""
    v = views.get(side) or {}
    return bool(v) and not str(v.get("path", "")).startswith(str(REFS_DIR))


def build_phase1(ref_names: list[str], prompt: str, seed: int, cfg: dict) -> dict:
    """Workflow API vẽ 1 ảnh từ các ảnh tham chiếu (theo thứ tự <image1>, <image2>...)."""
    images = {f"images.image_{i}": [f"r{i}", 0] for i in range(1, len(ref_names) + 1)}
    api = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": cfg["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": cfg["clip"], "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": cfg["vae"]}},
        "4": {"class_type": "QwenImage21Cache", "inputs": {"device": cfg["cache_device"], "dtype": "default", "model": ["1", 0]}},
        "8": {"class_type": "TextEncodeQwenImage21", "inputs": {
            "prompt": prompt, "negative_prompt": cfg.get("negative", ""),
            "resolution": cfg["ref_resolution"], "clip": ["2", 0], "vae": ["3", 0], **images}},
        "9": {"class_type": "EmptyLatentImage", "inputs": {"width": cfg["width"], "height": cfg["height"], "batch_size": 1}},
        "10": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": cfg["steps"], "cfg": cfg["cfg"], "sampler_name": cfg["sampler_name"],
            "scheduler": cfg["scheduler"], "denoise": 1.0, "model": ["4", 0], "positive": ["8", 0],
            "negative": ["8", 1], "latent_image": ["9", 0]}},
        "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "SaveImage", "inputs": {"filename_prefix": "BlogShots/blog", "images": ["11", 0]}},
    }
    for i, name in enumerate(ref_names, 1):
        api[f"r{i}"] = {"class_type": "LoadImage", "inputs": {"image": name}}
    return api


def lora_available(name: str) -> bool:
    import workflow_api
    try:
        r = requests.get(f"{workflow_api.COMFYUI_URL}/object_info/LoraLoader", timeout=15)
        return name in r.json()["LoraLoader"]["input"]["required"]["lora_name"][0]
    except Exception:
        return False


def build_refiner(image_name: str, seed: int, cfg: dict, use_lora: bool) -> dict:
    """Vẽ lại cả ảnh với denoise thấp để hoà ánh sáng + da/vải thật hơn (LoRA Lenovo nếu có)."""
    model, clip = ["1", 0], ["2", 0]
    api = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": cfg["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": cfg["clip"], "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": cfg["vae"]}},
    }
    if use_lora:
        api["4"] = {"class_type": "LoraLoader", "inputs": {
            "lora_name": cfg["refiner_lora"], "strength_model": cfg["refiner_strength"],
            "strength_clip": cfg["refiner_strength"], "model": model, "clip": clip}}
        model, clip = ["4", 0], ["4", 1]
    api.update({
        "6": {"class_type": "QwenImage21Cache", "inputs": {"device": cfg["cache_device"], "dtype": "default", "model": model}},
        "7": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "8": {"class_type": "VAEEncode", "inputs": {"pixels": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "TextEncodeQwenImage21", "inputs": {
            "prompt": f"{cfg['light_prompt']} {cfg['body_prompt']} {cfg['camera_prompt']}",
            "negative_prompt": cfg.get("negative", ""),
            "resolution": cfg["ref_resolution"], "clip": clip}},
        "10": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": cfg["refiner_steps"], "cfg": cfg["refiner_cfg"], "sampler_name": cfg["sampler_name"],
            "scheduler": cfg["scheduler"], "denoise": cfg["refiner_denoise"], "model": ["6", 0],
            "positive": ["9", 0], "negative": ["9", 1], "latent_image": ["8", 0]}},
        "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "SaveImage", "inputs": {"filename_prefix": "BlogShots/blog_that", "images": ["11", 0]}},
    })
    return api


def _cancel(base: str, pid: str) -> None:
    """Huỷ đúng lệnh vẽ của mình (đang chờ thì xoá khỏi hàng, đang chạy thì dừng) để ảnh sau khỏi chậm."""
    for path, body in (("/queue", {"delete": [pid]}), ("/interrupt", {"prompt_id": pid})):
        try:
            requests.post(f"{base}{path}", json=body, timeout=10)
        except Exception:
            pass


def run_comfy(api: dict, timeout: int = 3600) -> bytes:
    """Gửi 1 workflow, đợi xong, trả ảnh đầu tiên mà workflow lưu ra.
    Chờ tối đa 1 tiếng: máy bình thường ~2 phút/ảnh, đang chơi game có ảnh mất 22 phút (22/12)."""
    import workflow_api
    base = workflow_api.COMFYUI_URL
    r = requests.post(f"{base}/prompt", json={"prompt": api, "client_id": uuid.uuid4().hex}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"ComfyUI từ chối ({r.status_code}): {r.text[:300]}")
    pid = r.json()["prompt_id"]
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(3)
        h = requests.get(f"{base}/history/{pid}", timeout=15).json().get(pid)
        if not h:
            continue
        status = h.get("status", {})
        if status.get("status_str") == "error":
            msgs = [m for m in status.get("messages", []) if m and m[0] == "execution_error"]
            raise RuntimeError(f"ComfyUI lỗi: {str(msgs[-1][1].get('exception_message', ''))[:300] if msgs else status}")
        for out in h.get("outputs", {}).values():
            for img in out.get("images", []):
                if img.get("type") == "output":
                    v = requests.get(f"{base}/view", timeout=60, params={
                        "filename": img["filename"], "subfolder": img.get("subfolder", ""), "type": "output"})
                    v.raise_for_status()
                    return v.content
        if status.get("completed"):
            raise RuntimeError("ComfyUI chạy xong nhưng không thấy ảnh")
    _cancel(base, pid)
    raise TimeoutError(f"ComfyUI quá {timeout // 60} phút chưa vẽ xong, em đã huỷ ảnh này")


def render(product: dict, scene: str, side: str, views: dict, seed: int | None = None,
           variant: int | None = None, pose: str | None = None) -> tuple[bytes, str]:
    """Vẽ 1 ảnh blog. Trả (ảnh PNG gốc 4:5, ghi chú). variant = số thứ tự ảnh để mỗi ảnh một tư thế
    (hoặc đưa thẳng `pose` đã chọn)."""
    import workflow_api
    cfg = config()
    seed = seed or random.randint(1, 10**14)
    views = with_product_color(product, views)
    shirt = crop_reference(views, side)
    if shirt is None:
        raise RuntimeError(f"không có ảnh mặt {'trước' if side == 'front' else 'sau'} của mẫu {product['id']}")
    pid = product["id"]
    with _vram_lock():
        refs = []
        model = model_path(cfg) if side == "front" else None
        host = model is not None
        if host:
            refs.append(workflow_api.upload_image(model.read_bytes(), "fitman_model.png"))
        scale = shirt_ref_scale(views, cfg)
        refs.append(workflow_api.upload_image(tone_down(shirt, scale), f"blog_{pid}_{side}.png"))
        logo = side == "front" and views.get("logo") and not _plain(views.get("front_design", ""))
        if logo:
            refs.append(workflow_api.upload_image(tone_down(crop_reference(views, "logo"), scale),
                                                  f"blog_{pid}_logo.png"))
        prompt = build_prompt_text(scene, side, views, cfg, host=host, logo=bool(logo),
                                   pose=pick_pose(cfg, side, variant) if pose is None else pose)
        img = run_comfy(build_phase1(refs, prompt, seed, cfg))
        note = "Qwen 2.1"
        if cfg.get("refiner"):
            use_lora = bool(cfg.get("refiner_lora")) and lora_available(cfg["refiner_lora"])
            try:
                base_name = workflow_api.upload_image(img, f"blog_base_{uuid.uuid4().hex[:6]}.png")
                img = run_comfy(build_refiner(base_name, seed, cfg, use_lora))
                note += " + lớp làm thật" + (" Lenovo" if use_lora else "")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Lớp làm thật lỗi, giữ ảnh gốc: {e}")
    return img, note
