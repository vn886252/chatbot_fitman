"""
Nơi lưu dữ liệu của FITMAN (đơn hàng, khách, lịch sử chat, ảnh tải lên...).

- Mặc định: backend/app/data (như trước, dùng khi chạy trên máy).
- Khi deploy (Render...): đặt biến môi trường DATA_DIR trỏ tới ổ đĩa bền
  (ví dụ Render Disk mount ở /var/data). Dữ liệu ở đó KHÔNG mất khi deploy lại.
  Lần đầu chạy, các file mẫu (mẫu mới, chiến dịch ads...) được chép từ app/data sang.

Ảnh do shop/khách tải lên được lưu trong DATA_DIR/media và phục vụ ở đường dẫn /media/...
"""
import json
import os
import shutil
import logging
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

BUNDLED_DATA_DIR = Path(__file__).parent / "data"
MEDIA_URL_PREFIX = "/media/"

_lock = threading.Lock()


def get_data_dir() -> Path:
    custom = os.environ.get("DATA_DIR", "").strip()
    if not custom:
        try:
            from app.config import settings
            custom = (getattr(settings, "DATA_DIR", "") or "").strip()
        except Exception:
            custom = ""
    d = Path(custom) if custom else BUNDLED_DATA_DIR
    d.mkdir(parents=True, exist_ok=True)
    return d


def data_file(name: str) -> Path:
    """Đường dẫn tới file dữ liệu `name`. Tự chép bản mẫu từ app/data nếu DATA_DIR mới tinh."""
    d = get_data_dir()
    p = d / name
    seed = BUNDLED_DATA_DIR / name
    if d.resolve() != BUNDLED_DATA_DIR.resolve() and not p.exists() and seed.exists():
        try:
            shutil.copyfile(seed, p)
        except Exception as e:
            logger.warning(f"Could not seed {name} into DATA_DIR: {e}")
    return p


def get_media_dir() -> Path:
    m = get_data_dir() / "media"
    m.mkdir(parents=True, exist_ok=True)
    return m


def media_path_from_url(url_path: str) -> Path | None:
    """'/media/custom/a.png' -> đường dẫn file thật trên ổ đĩa (nếu tồn tại)."""
    if not url_path or not url_path.startswith(MEDIA_URL_PREFIX):
        return None
    rel = url_path[len(MEDIA_URL_PREFIX):]
    p = (get_media_dir() / rel).resolve()
    if get_media_dir().resolve() not in p.parents:
        return None
    return p if p.is_file() else None


def read_json(path: Path, default: Any) -> Any:
    try:
        if not path.exists():
            return default
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.warning(f"Error reading {path.name}: {e}")
        return default


def write_json(path: Path, data: Any) -> None:
    """Ghi an toàn: ghi ra file tạm rồi đổi tên, tránh hỏng file khi server tắt giữa chừng."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with _lock:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
