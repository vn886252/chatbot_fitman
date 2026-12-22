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
  - Ảnh quay lưng chỉ đưa ảnh mặt sau áo (không đưa ảnh mặt host, đỡ bị dán mặt/ánh sáng studio).
  - Lớp làm thật (tuỳ chọn, mặc định tắt): vẽ lại cả ảnh với denoise thấp, có LoRA Lenovo
    UltraReal nếu máy có file. KHÔNG dùng LoRA fedor_bypass.
Tham số chỉnh được trong blog_image_config.json (cùng thư mục), không cần sửa code.
"""
import io
import os
import json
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
    "refiner": False, "refiner_lora": "lenovo_qwen21.safetensors", "refiner_strength": 0.6,
    "refiner_denoise": 0.35, "refiner_steps": 20, "refiner_cfg": 1.0,
    "photo_prompt": ("Real candid photograph taken on location with a full-frame camera and 50mm lens. "
                     "The man is lit by the same natural light as the scene: matching light direction, color "
                     "temperature and soft shadows on his face, arms and shirt, consistent exposure between him and "
                     "the background, light bouncing from the ground, no studio lighting, no rim light, no cutout "
                     "edges. Natural skin texture, real cotton fabric with natural wrinkles, true-to-life colors."),
    "framing_prompt": ("Vertical 4:5 three-quarter shot framed from mid-thigh up, his whole head and hair inside the "
                       "frame, natural relaxed pose, natural hands, natural body proportions."),
    "negative": "",  # cfg 1 thì câu phủ định không có tác dụng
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
# ẢNH THAM CHIẾU MẶT TRƯỚC / MẶT SAU
# ------------------------------------------------------------------
def reference_sources(product: dict, static_dir: Path) -> list[Path]:
    """Ảnh sản phẩm + ảnh người mẫu riêng của mẫu đó nếu có (vd new_models/model_B1.jpg có mặt trước)."""
    out = [Path(product["image_path"])]
    extra = static_dir / "products" / "new_models" / f"model_{product['id']}.jpg"
    if extra.exists():
        out.append(extra)
    return out


VISION_PROMPT = """Các ảnh dưới đây là ảnh sản phẩm của 1 chiếc áo thun (ảnh số 0, 1...). Một ảnh có thể ghép nhiều góc
(áo trải phẳng mặt trước, mặt sau, người mẫu mặc). Tìm khung chứa rõ nhất:
- "front": MẶT TRƯỚC của áo (ngực áo, cổ áo tròn phía trước),
- "back": MẶT SAU của áo (lưng áo).
Ưu tiên ảnh áo trải phẳng, nếu không có thì người mẫu mặc nhưng khung bắt đầu từ cổ áo (không lấy đầu/mặt/mũ).
Khung lấy trọn áo: cả 2 tay áo và gấu áo. Toạ độ chuẩn hoá 0-1 theo ảnh đó: [ymin, xmin, ymax, xmax].
Góc nào không có trong ảnh nào thì để null. Chỉ trả JSON:
{"front": {"image": 0, "box": [ymin, xmin, ymax, xmax]} hoặc null, "back": {...} hoặc null}"""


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
        b64 = base64.b64encode(_small_jpeg(p.read_bytes())).decode()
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


def _valid_box(v, n_images: int):
    try:
        i = int(v["image"])
        y1, x1, y2, x2 = [float(x) for x in v["box"]]
        if 0 <= i < n_images and 0 <= y1 < y2 <= 1 and 0 <= x1 < x2 <= 1 and (y2 - y1) * (x2 - x1) > 0.04:
            return {"image": i, "box": [y1, x1, y2, x2]}
    except Exception:
        pass
    return None


def find_views(product: dict, static_dir: Path, back_print: bool) -> dict:
    """{"front": {"image", "box"} | None, "back": ... , "sources": [paths]} có cache theo mã mẫu."""
    paths = reference_sources(product, static_dir)
    key = product["id"].upper()
    try:
        seed = json.loads(VIEWS_SEED_PATH.read_text(encoding="utf-8"))
    except Exception:
        seed = {}
    cache = _load_views()
    if key in seed and seed[key].get("n") == len(paths):
        v = seed[key]
    elif key in cache and cache[key].get("n") == len(paths):
        v = cache[key]
    else:
        try:
            raw = _ask_vision(paths)
            v = {"front": _valid_box(raw.get("front"), len(paths)) if raw.get("front") else None,
                 "back": _valid_box(raw.get("back"), len(paths)) if raw.get("back") else None,
                 "n": len(paths)}
            cache[key] = v
            _save_views(cache)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Không tìm được mặt trước/sau cho {key}: {e}")
            # Không hỏi được AI: ảnh sản phẩm chính coi như mặt có hình in
            whole = {"image": 0, "box": [0.0, 0.0, 1.0, 1.0]}
            v = {"front": None if back_print else whole, "back": whole if back_print else None, "n": len(paths)}
    return {**v, "sources": [str(x) for x in paths]}


def crop_reference(views: dict, side: str) -> bytes | None:
    from PIL import Image
    v = views.get(side)
    if not v:
        return None
    im = Image.open(views["sources"][v["image"]]).convert("RGB")
    w, h = im.size
    y1, x1, y2, x2 = v["box"]
    pad_x, pad_y = 0.03 * (x2 - x1), 0.03 * (y2 - y1)
    box = (max(0, int((x1 - pad_x) * w)), max(0, int((y1 - pad_y) * h)),
           min(w, int((x2 + pad_x) * w)), min(h, int((y2 + pad_y) * h)))
    crop = im.crop(box)
    if min(crop.size) < 768:
        s = 768 / min(crop.size)
        crop = crop.resize((int(crop.width * s), int(crop.height * s)), Image.LANCZOS)
    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    return buf.getvalue()


# ------------------------------------------------------------------
# CÂU LỆNH + CHẠY COMFYUI
# ------------------------------------------------------------------
def build_prompt_text(scene: str, side: str, cfg: dict) -> str:
    scene = scene.strip().rstrip(".")
    if side == "back":
        who = ("A fit Asian man with short dark hair, seen from behind, turned away from the camera, his face not "
               "visible. He wears the t-shirt from <image1>: same color, same relaxed drop-shoulder oversized cut, and "
               "the exact back print from <image1> on his upper back.")
    else:
        who = ("The fit Asian man from <image1>, facing the camera, same face, mustache, goatee and short dark hair "
               "as <image1>. He wears the t-shirt from <image2> seen from the front: same color, same relaxed "
               "drop-shoulder oversized cut, with only the small front design from <image2> at the same place and "
               "size, no other print on the front.")
    return (f"{scene}. {who} Dark athletic shorts. One person only. {cfg['framing_prompt']} {cfg['photo_prompt']}")


def build_phase1(shirt_name: str, scene: str, side: str, seed: int, cfg: dict, host_name: str) -> dict:
    """Workflow API vẽ 1 ảnh: mặt trước = <image1> mặt host + <image2> áo; mặt sau = chỉ <image1> áo."""
    images = {"images.image_1": ["7", 0]} if side == "back" else {"images.image_1": ["6", 0], "images.image_2": ["7", 0]}
    api = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": cfg["unet"], "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": cfg["clip"], "type": "qwen_image", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": cfg["vae"]}},
        "4": {"class_type": "QwenImage21Cache", "inputs": {"device": cfg["cache_device"], "dtype": "default", "model": ["1", 0]}},
        "5": {"class_type": "ModelAttentionBackend", "inputs": {"attention": "comfy kitchen attention", "model": ["4", 0]}},
        "7": {"class_type": "LoadImage", "inputs": {"image": shirt_name}},
        "8": {"class_type": "TextEncodeQwenImage21", "inputs": {
            "prompt": build_prompt_text(scene, side, cfg), "negative_prompt": cfg.get("negative", ""),
            "resolution": cfg["ref_resolution"], "clip": ["2", 0], "vae": ["3", 0], **images}},
        "9": {"class_type": "EmptyLatentImage", "inputs": {"width": cfg["width"], "height": cfg["height"], "batch_size": 1}},
        "10": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": cfg["steps"], "cfg": cfg["cfg"], "sampler_name": cfg["sampler_name"],
            "scheduler": cfg["scheduler"], "denoise": 1.0, "model": ["5", 0], "positive": ["8", 0],
            "negative": ["8", 1], "latent_image": ["9", 0]}},
        "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "SaveImage", "inputs": {"filename_prefix": "BlogShots/blog", "images": ["11", 0]}},
    }
    if side != "back":
        api["6"] = {"class_type": "LoadImage", "inputs": {"image": host_name}}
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
        "5": {"class_type": "QwenImage21Cache", "inputs": {"device": cfg["cache_device"], "dtype": "default", "model": model}},
        "6": {"class_type": "ModelAttentionBackend", "inputs": {"attention": "comfy kitchen attention", "model": ["5", 0]}},
        "7": {"class_type": "LoadImage", "inputs": {"image": image_name}},
        "8": {"class_type": "VAEEncode", "inputs": {"pixels": ["7", 0], "vae": ["3", 0]}},
        "9": {"class_type": "TextEncodeQwenImage21", "inputs": {
            "prompt": cfg["photo_prompt"], "negative_prompt": cfg.get("negative", ""),
            "resolution": cfg["ref_resolution"], "clip": clip}},
        "10": {"class_type": "KSampler", "inputs": {
            "seed": seed, "steps": cfg["refiner_steps"], "cfg": cfg["refiner_cfg"], "sampler_name": cfg["sampler_name"],
            "scheduler": cfg["scheduler"], "denoise": cfg["refiner_denoise"], "model": ["6", 0],
            "positive": ["9", 0], "negative": ["9", 1], "latent_image": ["8", 0]}},
        "11": {"class_type": "VAEDecode", "inputs": {"samples": ["10", 0], "vae": ["3", 0]}},
        "12": {"class_type": "SaveImage", "inputs": {"filename_prefix": "BlogShots/blog_that", "images": ["11", 0]}},
    })
    return api


def run_comfy(api: dict, timeout: int = 900) -> bytes:
    """Gửi 1 workflow, đợi xong, trả ảnh đầu tiên mà workflow lưu ra."""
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
    raise TimeoutError(f"ComfyUI quá {timeout}s chưa xong")


def render(product: dict, scene: str, side: str, views: dict, seed: int | None = None) -> tuple[bytes, str]:
    """Vẽ 1 ảnh blog. Trả (ảnh PNG gốc 4:5, ghi chú)."""
    import workflow_api
    from config import HOST_IMAGE_NAME
    cfg = config()
    seed = seed or random.randint(1, 10**14)
    ref = crop_reference(views, side)
    if ref is None:
        raise RuntimeError(f"không có ảnh mặt {'trước' if side == 'front' else 'sau'} của mẫu {product['id']}")
    with _vram_lock():
        name = workflow_api.upload_image(ref, f"blog_{product['id']}_{side}.png")
        img = run_comfy(build_phase1(name, scene, side, seed, cfg, HOST_IMAGE_NAME))
        note = "Qwen"
        if cfg.get("refiner"):
            use_lora = bool(cfg.get("refiner_lora")) and lora_available(cfg["refiner_lora"])
            try:
                base_name = workflow_api.upload_image(img, f"blog_base_{uuid.uuid4().hex[:6]}.png")
                img = run_comfy(build_refiner(base_name, seed, cfg, use_lora))
                note = "Qwen + lớp làm thật" + (" Lenovo" if use_lora else "")
            except Exception as e:  # noqa: BLE001
                logger.warning(f"Lớp làm thật lỗi, giữ ảnh gốc: {e}")
                note = "Qwen (lớp làm thật lỗi)"
    return img, note
