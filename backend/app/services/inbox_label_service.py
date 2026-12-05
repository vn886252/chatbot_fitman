"""
Gắn NHÃN vào cuộc chat trong hộp thư Page (Meta Business Suite) theo quảng cáo khách bấm vào.
Ví dụ nhãn: "QC: Video B1 | Nam 18-35". Khi anh chốt đơn trong hộp thư là thấy ngay khách từ quảng cáo nào, nhóm nào.

Dùng Custom Labels API của Messenger (Page access token):
  GET  /me/custom_labels?fields=page_label_name      liệt kê nhãn
  POST /me/custom_labels {"page_label_name": ...}    tạo nhãn
  POST /{label_id}/label {"user": PSID}              gắn nhãn cho khách
"""
import logging
from typing import Dict, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)

MAX_LABEL_LEN = 50
_LABEL_IDS: Dict[str, str] = {}
_LOADED = False


def build_ad_label(ad_name: str = "", adset_name: str = "", fallback: str = "") -> str:
    """Tên nhãn ngắn gọn: "QC: <quảng cáo> | <nhóm quảng cáo>"."""
    main = (ad_name or fallback or "").strip()
    if not main:
        return ""
    label = f"QC: {main}"
    if adset_name and adset_name.strip() and adset_name.strip() != main:
        label += f" | {adset_name.strip()}"
    return label[:MAX_LABEL_LEN].strip()


def _base() -> str:
    return f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}"


async def _load_labels(client: httpx.AsyncClient) -> None:
    global _LOADED
    url: Optional[str] = f"{_base()}/me/custom_labels"
    params: Optional[dict] = {"fields": "page_label_name", "limit": 100, "access_token": settings.FB_PAGE_ACCESS_TOKEN}
    for _ in range(10):
        if not url:
            break
        res = await client.get(url, params=params)
        data = res.json() if res.status_code == 200 else {}
        for lb in data.get("data", []):
            if lb.get("page_label_name") and lb.get("id"):
                _LABEL_IDS[lb["page_label_name"]] = lb["id"]
        url = (data.get("paging") or {}).get("next")
        params = None  # link "next" đã có sẵn tham số
    _LOADED = True


async def label_customer(psid: str, label_name: str) -> bool:
    """Gắn nhãn cho khách (tự tạo nhãn nếu chưa có). Lỗi thì chỉ ghi log, không làm hỏng luồng chat."""
    if not psid or not label_name or not settings.FB_PAGE_ACCESS_TOKEN:
        return False
    from app.services.facebook_service import is_instagram
    if is_instagram(psid):
        return False  # nhãn hộp thư chỉ có trên Messenger
    token = settings.FB_PAGE_ACCESS_TOKEN
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if not _LOADED:
                await _load_labels(client)
            label_id = _LABEL_IDS.get(label_name)
            if not label_id:
                res = await client.post(f"{_base()}/me/custom_labels", params={"access_token": token},
                                        json={"page_label_name": label_name})
                body = res.json()
                if res.status_code != 200 or not body.get("id"):
                    logger.warning(f"[Label] Không tạo được nhãn '{label_name}': {body}")
                    return False
                label_id = body["id"]
                _LABEL_IDS[label_name] = label_id
            res = await client.post(f"{_base()}/{label_id}/label", params={"access_token": token}, json={"user": psid})
            ok = res.status_code == 200 and res.json().get("success") is True
            if not ok:
                logger.warning(f"[Label] Không gắn được nhãn '{label_name}' cho {psid}: {res.text[:300]}")
            return ok
    except Exception as e:
        logger.warning(f"[Label] Lỗi gắn nhãn: {e}")
        return False
