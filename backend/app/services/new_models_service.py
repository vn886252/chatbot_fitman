import json
import os
import re
import logging
from typing import Optional, Tuple, Dict, Any, List
from datetime import datetime
import httpx
from app.config import settings, ROOT_DIR

logger = logging.getLogger(__name__)

# File data: backend/app/data/new_models.json
def _get_data_path() -> str:
    from app.storage import data_file
    return str(data_file("new_models.json"))

# 2 ảnh "mẫu mới" bot gửi khi chào là ẢNH TỔNG HỢP nhiều mẫu (mã ghi trên ảnh), không phải 1 mẫu.
# Trước đây file dữ liệu gọi 2 ảnh này là mẫu "M1", "M2": chủ shop không có mã M1, M2 (2026-12-04).
ANH_TONG_HOP = {
    # kyle 06/12: "sửa ảnh mẫu mới 1 thêm 4 món đó vào": dải "MẪU BÁN CHẠY NHẤT" mẫu 4 (Mentality), 6 (vết cào),
    # 9 (mây trời), 10 (đầu lâu) ở trên, ảnh mẫu mới 1 cũ ở dưới
    "/static/products/mau_moi_1.png": {
        "id": "ANH_MOI_1",
        "description": "Ảnh tổng hợp: mẫu bán chạy 4, 6, 9, 10 + mẫu mới YL10, YL11, YL12, B1 (bóng rổ đen), B2 (bóng rổ trắng), R6, R7, R8, R9",
        "codes": ["4", "6", "9", "10", "YL10", "YL11", "YL12", "B1", "B2", "R7", "R6", "R8", "R9"],
    },
    "/static/products/mau_moi_2.png": {
        "id": "ANH_MOI_2",
        "description": "Ảnh tổng hợp mẫu mới: R1, R2, R3, R4",
        "codes": ["R3", "R4", "R2", "R1"],
    },
}


def _fix_legacy(data: Dict[str, Any]) -> Dict[str, Any]:
    """File cũ còn mẫu "M1"/"M2" trỏ vào 2 ảnh tổng hợp: đổi thành ảnh tổng hợp có danh sách mã."""
    for m in data.get("models", []) or []:
        info = ANH_TONG_HOP.get(str(m.get("image_url") or ""))
        if info:  # mã trên 2 ảnh tổng hợp theo code (file dữ liệu cũ trên server có thể còn danh sách mã cũ)
            m.update({"id": info["id"], "description": info["description"], "codes": list(info["codes"])})
    return data


def _load_models() -> Dict[str, Any]:
    data_path = _get_data_path()
    try:
        with open(data_path, "r", encoding="utf-8") as f:
            return _fix_legacy(json.load(f))
    except (FileNotFoundError, json.JSONDecodeError):
        logger.warning("Failed to load models data, returning default.")
        return {"max_display": 6, "models": []}


def model_codes(model: Dict[str, Any]) -> List[str]:
    """Mã áo khách có thể đặt trong 1 mục: ảnh tổng hợp -> các mã ghi trên ảnh; mẫu lẻ -> chính mã đó."""
    if model.get("codes"):
        return [str(c).strip().upper() for c in model["codes"] if str(c).strip()]
    mid = str(model.get("id", "")).strip().upper()
    return [mid] if mid else []


def find_model_image(code: str) -> Optional[str]:
    """Ảnh để gửi khi khách hỏi 1 mã: ảnh riêng của mẫu, không có thì ảnh tổng hợp có mã đó."""
    if not code:
        return None
    clean = str(code).strip().upper()
    models = _load_models().get("models", [])
    for m in models:
        if not m.get("codes") and str(m.get("id", "")).strip().upper() == clean and m.get("image_url"):
            return m["image_url"]
    for m in models:
        if clean in model_codes(m) and m.get("codes") and m.get("image_url"):
            return m["image_url"]
    return None

def _save_models(data: Dict[str, Any]) -> None:
    data_path = _get_data_path()
    os.makedirs(os.path.dirname(data_path), exist_ok=True)
    with open(data_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)

def parse_model_caption(caption: str) -> Tuple[Optional[str], str]:
    """
    Phân tích caption chủ shop gửi khi upload ảnh để lấy mã mẫu và mô tả.
    Ví dụ:
    - '48' -> ('48', 'Mẫu 48')
    - '48 Áo CBUM đen' -> ('48', 'Áo CBUM đen')
    - 'mã 49: áo thun' -> ('49', 'áo thun')
    - 'W8 Áo Wolves punk' -> ('W8', 'Áo Wolves punk')
    - 'Q8 Quần đùi tập gym' -> ('Q8', 'Quần đùi tập gym')
    - '' hoặc 'thêm mẫu' -> (None, '')
    """
    if not caption:
        return (None, "")

    text = caption.strip()
    # Loại bỏ các tiền tố như "mã:", "mã", "mẫu:", "mẫu", "#" ở đầu
    cleaned = re.sub(r'^(mã|mẫu|ma|mau)\s*[:\-]?\s*', '', text, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r'^#\s*', '', cleaned).strip()

    # Nếu sau khi loại bỏ tiền tố chỉ còn các từ chung chung
    if not cleaned or cleaned.lower() in ["mới", "moi", "ảnh", "anh", "thêm", "them", "mẫu mới", "mau moi", "thêm mẫu", "them mau"]:
        return (None, "")

    # Tách từ đầu tiên làm mã mẫu
    parts = cleaned.split(None, 1)
    raw_code = parts[0].strip(":-_.,;")
    # Không nhận các từ chung chung làm mã
    if raw_code.lower() in ["ảnh", "anh", "mới", "moi", "thêm", "them", "shop", "xem", "cho"]:
        return (None, "")

    model_id = raw_code.upper()

    # Phần còn lại là mô tả
    if len(parts) > 1 and parts[1].strip():
        desc = re.sub(r'^[:\-]\s*', '', parts[1].strip()).strip()
        description = desc if desc else f"Mẫu {model_id}"
    else:
        description = f"Mẫu {model_id}"

    return (model_id, description)

def get_new_models() -> List[Dict[str, Any]]:
    """Trả về tối đa max_display (6) mẫu MỚI NHẤT (cuối danh sách)."""
    data = _load_models()
    models = data.get("models", [])
    max_display = data.get("max_display", 6)
    return models[-max_display:] if models else []

def get_old_models() -> List[Dict[str, Any]]:
    """Trả về các mẫu đã bị đẩy ra khỏi sliding window (đầu danh sách)."""
    data = _load_models()
    models = data.get("models", [])
    max_display = data.get("max_display", 6)
    return models[:-max_display] if len(models) > max_display else []

def add_new_model(image_url: str, model_id: str, description: str = "") -> Dict[str, Any]:
    """
    Thêm model mới với mã do chủ shop tự đặt, hoặc cập nhật nếu mã đã tồn tại.
    Trả về model vừa thêm/cập nhật.
    """
    data = _load_models()
    clean_id = str(model_id).strip().upper()
    added_at = datetime.now().isoformat()
    desc = description if description else f"Mẫu {clean_id}"

    # Kiểm tra xem mã đã tồn tại chưa
    existing_idx = -1
    for i, m in enumerate(data.get("models", [])):
        if str(m.get("id", "")).strip().upper() == clean_id:
            existing_idx = i
            break

    new_model = {
        "id": clean_id,
        "image_url": image_url,
        "description": desc,
        "added_at": added_at
    }

    if existing_idx >= 0:
        # Cập nhật và đưa lên vị trí mới nhất
        data["models"].pop(existing_idx)
        data["models"].append(new_model)
    else:
        data.setdefault("models", []).append(new_model)

    _save_models(data)
    return new_model

def remove_model(model_id: str) -> bool:
    """Xóa model theo id (không phân biệt hoa thường). Trả về True nếu xóa thành công."""
    data = _load_models()
    models = data.get("models", [])
    clean_id = str(model_id).strip().upper()
    for i, model in enumerate(models):
        if str(model.get("id", "")).strip().upper() == clean_id:
            models.pop(i)
            _save_models(data)
            return True
    return False

def find_model_by_id(model_id: str) -> Optional[Dict[str, Any]]:
    """Tìm model theo mã (không phân biệt hoa thường). Mã nằm trong ảnh tổng hợp thì trả về ảnh tổng hợp đó."""
    if not model_id:
        return None
    data = _load_models()
    clean_id = str(model_id).strip().upper()
    for m in data.get("models", []):
        if str(m.get("id", "")).strip().upper() == clean_id and not m.get("codes"):
            return m
    for m in data.get("models", []):
        if m.get("codes") and clean_id in model_codes(m):
            return m
    return None

def list_all_models() -> Dict[str, Any]:
    """Trả về dict gồm new (6 mẫu mới nhất), old (mẫu cũ), total."""
    data = _load_models()
    models = data.get("models", [])
    max_display = data.get("max_display", 6)
    new_models = models[-max_display:] if models else []
    old_models = models[:-max_display] if len(models) > max_display else []
    return {
        "new": new_models,
        "old": old_models,
        "total": len(models)
    }

async def download_telegram_photo(file_id: str, model_id: Optional[str] = None) -> Optional[str]:
    """
    Download ảnh từ Telegram API và lưu vào DATA_DIR/media/new_models/ (ổ đĩa bền, không mất khi deploy lại).
    Trả về đường dẫn /media/new_models/model_{id}.jpg để bot upload trực tiếp qua Facebook Send API.
    """
    token = settings.TELEGRAM_BOT_TOKEN
    async with httpx.AsyncClient() as client:
        # Lấy file_path từ Telegram
        response = await client.get(f"https://api.telegram.org/bot{token}/getFile?file_id={file_id}")
        result = response.json()
        if not result.get("ok"):
            logger.error(f"Telegram getFile failed: {result}")
            return None
        tg_file_path = result["result"]["file_path"]

        # URL download từ Telegram
        telegram_url = f"https://api.telegram.org/file/bot{token}/{tg_file_path}"

        # Download và lưu vào DATA_DIR/media/new_models/
        try:
            content_resp = await client.get(telegram_url)
            if content_resp.status_code == 200:
                safe_id = re.sub(r'[^a-zA-Z0-9_-]', '_', str(model_id or "model"))
                file_name = f"model_{safe_id}.jpg"
                from app.storage import get_media_dir
                file_path_abs = os.path.join(str(get_media_dir()), "new_models", file_name)
                os.makedirs(os.path.dirname(file_path_abs), exist_ok=True)
                with open(file_path_abs, "wb") as f:
                    f.write(content_resp.content)
                logger.info(f"Downloaded Telegram photo to {file_path_abs}")
                return f"/media/new_models/{file_name}"
        except Exception as e:
            logger.warning(f"Could not save local copy of Telegram photo: {e}")

        # Fallback nếu không ghi được ổ đĩa: dùng trực tiếp Telegram URL
        return telegram_url

