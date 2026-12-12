import os
import json
import logging
import httpx
import time
from typing import Optional
from app.config import settings, ROOT_DIR
from app.services.handover_service import record_bot_sent, record_bot_outgoing, mark_bot_attachment

logger = logging.getLogger(__name__)

# URL gốc của ảnh — ưu tiên SERVER_BASE_URL từ env (Render),
# fallback về fitman.vn nếu không cấu hình
def _get_base_url() -> str:
    if settings.SERVER_BASE_URL and "your-app-name" not in settings.SERVER_BASE_URL:
        return settings.SERVER_BASE_URL.rstrip("/")
    return "https://chatbot-fitman.onrender.com"


# ---------------------------------------------------------------------------
# Khách nhắn qua Instagram (webhook object "instagram", kyle 05/12: "khách bên instagram vào bot ko có chat").
# Cùng 1 bot trả lời, gửi qua cùng Send API (me/messages) bằng Page token của trang đã liên kết Instagram,
# chỉ khác: không có notification_type, ảnh gửi bằng URL (không upload file), tên khách lấy fields=name,username.
# ---------------------------------------------------------------------------
_instagram_ids: set = set()


def mark_instagram(user_id: str) -> None:
    """Ghi nhận khách này nhắn từ Instagram (mỗi sự kiện Instagram đều ghi lại, nên khởi động lại server vẫn đúng)."""
    if not user_id or str(user_id) in _instagram_ids:
        return
    _instagram_ids.add(str(user_id))
    try:
        from app.services.customer_service import save_customer_profile
        save_customer_profile(str(user_id), kenh="instagram")
    except Exception:
        pass


def is_instagram(user_id: str) -> bool:
    if not user_id:
        return False
    if str(user_id) in _instagram_ids:
        return True
    try:
        from app.services.customer_service import get_customer_profile
        if (get_customer_profile(str(user_id)) or {}).get("kenh") == "instagram":
            _instagram_ids.add(str(user_id))
            return True
    except Exception:
        pass
    return False


def _resolve_image_url(image_path: str) -> str:
    """Chuyển đường dẫn /static/... thành URL đầy đủ để Facebook tải được."""
    if image_path.startswith("http://") or image_path.startswith("https://"):
        return image_path
    base = _get_base_url()
    return f"{base}{image_path}"


async def get_customer_name(recipient_id: str) -> str:
    """
    Lấy tên thật của khách hàng:
    1. Kiểm tra trong bộ nhớ hồ sơ khách hàng (customer_profile).
    2. Gọi Facebook Graph API (fields=first_name,last_name,profile_pic).
    3. Fallback tìm trong danh sách người tham gia hội thoại gần nhất (/me/conversations).
    """
    if not recipient_id:
        return "Khách hàng"

    # 1. Kiểm tra trong customer_profile
    try:
        from app.services.customer_service import get_customer_profile, save_customer_profile
        prof = get_customer_profile(recipient_id)
        if prof and prof.get("ten_khach_hang") and prof["ten_khach_hang"] != "Khách hàng":
            return prof["ten_khach_hang"]
    except Exception:
        pass

    if not settings.FB_PAGE_ACCESS_TOKEN:
        return "Khách hàng"

    # 2a. Khách Instagram: User Profile API của Instagram (name, username)
    if is_instagram(recipient_id):
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                res = await client.get(
                    f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/{recipient_id}",
                    params={"fields": "name,username", "access_token": settings.FB_PAGE_ACCESS_TOKEN})
                if res.status_code == 200:
                    data = res.json()
                    name = str(data.get("name") or "").strip() or (
                        f"@{data['username']}" if data.get("username") else "")
                    if name:
                        save_customer_profile(recipient_id, ten_khach_hang=name)
                        return name
                else:
                    logger.info(f"[Instagram Profile] Could not fetch profile for {recipient_id}: status={res.status_code}")
        except Exception as e:
            logger.warning(f"Could not fetch Instagram profile for {recipient_id}: {e}")
        return "Khách hàng"

    # 2. Thử truy vấn Graph API User Profile theo chuẩn Messenger
    url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/{recipient_id}?fields=first_name,last_name,profile_pic&access_token={settings.FB_PAGE_ACCESS_TOKEN}"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            res = await client.get(url)
            if res.status_code == 200:
                data = res.json()
                first = str(data.get("first_name") or "").strip()
                last = str(data.get("last_name") or "").strip()
                full_name = f"{last} {first}".strip() if (last or first) else str(data.get("name") or "").strip()
                if full_name and full_name != "Khách hàng":
                    save_customer_profile(recipient_id, ten_khach_hang=full_name)
                    return full_name
            else:
                logger.info(f"[Facebook Profile] Could not fetch profile for {recipient_id}: status={res.status_code}")
    except Exception as e:
        logger.warning(f"Could not fetch Facebook profile for {recipient_id}: {e}")

    # 3. Fallback: tìm qua hội thoại gần nhất /me/conversations
    try:
        conv_url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/me/conversations?fields=participants&access_token={settings.FB_PAGE_ACCESS_TOKEN}&limit=15"
        async with httpx.AsyncClient(timeout=8.0) as client:
            c_res = await client.get(conv_url)
            if c_res.status_code == 200:
                c_data = c_res.json()
                for thread in c_data.get("data", []):
                    for p in thread.get("participants", {}).get("data", []):
                        if str(p.get("id")) == str(recipient_id) and p.get("name"):
                            found_name = str(p["name"]).strip()
                            if found_name and found_name != "Khách hàng":
                                save_customer_profile(recipient_id, ten_khach_hang=found_name)
                                return found_name
    except Exception:
        pass

    return "Khách hàng"


async def fetch_bot_app_id() -> str:
    """Hỏi Facebook token Trang của bot thuộc ứng dụng nào (GET /app). Echo do bot gửi mang app_id này.
    Không ghi token ra log. Thử lại tối đa 10 phút 1 lần."""
    from app.services import handover_service as hs
    if hs.bot_app_id():
        return hs.bot_app_id()
    token = settings.FB_PAGE_ACCESS_TOKEN
    now = time.time()
    if not token or now - hs._bot_app["checked_at"] < 600:
        return ""
    hs._bot_app["checked_at"] = now
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            r = await client.get(f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/app",
                                 params={"access_token": token, "fields": "id,name"})
        data = r.json() if r.status_code == 200 else {}
        if data.get("id"):
            hs._bot_app["id"] = str(data["id"])
            logger.info(f"[Handover] Bot app_id = {data['id']} ({data.get('name', '')})")
        else:
            logger.warning(f"[Handover] Could not read bot app_id (HTTP {r.status_code})")
    except Exception as e:
        logger.warning(f"[Handover] Could not read bot app_id: {type(e).__name__}")
    return hs.bot_app_id()


async def send_sender_action(recipient_id: str, action: str = "typing_on") -> bool:
    """Hiện "đang soạn tin..." cho khách (typing_on / typing_off / mark_seen). Lỗi thì bỏ qua."""
    if not settings.FB_PAGE_ACCESS_TOKEN:
        return False
    url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/me/messages?access_token={settings.FB_PAGE_ACCESS_TOKEN}"
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            response = await client.post(url, json={"recipient": {"id": recipient_id}, "sender_action": action})
            return response.status_code == 200
    except Exception as e:
        logger.warning(f"sender_action {action} failed: {e}")
        return False


async def send_text_message(recipient_id: str, text: str, notification_type: str = "REGULAR",
                            quick_replies: Optional[list] = None) -> bool:
    """quick_replies: nút bấm nhanh dưới tin (vd nút chọn cân nặng), Messenger và Instagram đều hiện."""
    record_bot_outgoing(recipient_id, text)
    url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/me/messages?access_token={settings.FB_PAGE_ACCESS_TOKEN}"
    payload = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "notification_type": notification_type,
        "message": {"text": text}
    }
    if quick_replies:
        payload["message"]["quick_replies"] = list(quick_replies)[:13]
    if is_instagram(recipient_id):
        payload.pop("notification_type", None)
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload)
            if response.status_code == 200:
                try:
                    res_json = response.json()
                    mid = res_json.get("message_id")
                    if mid:
                        record_bot_sent(mid)
                except Exception:
                    pass
                return True
            else:
                logger.error(f"Failed to send text message: {response.status_code} - {response.text}")
                return False
    except Exception as e:
        logger.error(f"Exception occurred while sending text message: {e}")
        return False


async def send_image_message(recipient_id: str, image_url: str, notification_type: str = "REGULAR") -> bool:
    """
    Gửi ảnh cho khách qua Facebook Messenger Send API.
    1. Ưu tiên: Nếu ảnh có file cục bộ trên máy chủ (ví dụ /static/products/...),
       upload trực tiếp bằng multipart/form-data (filedata).
       -> Hoạt động 100% tin cậy trên cả Localhost, Render, Ngrok mà không phụ thuộc vào domain ngoài!
    2. Fallback: Nếu không tìm thấy file cục bộ hoặc là URL http/https, gửi qua URL payload.
    """
    mark_bot_attachment(recipient_id)
    try:
        return await _send_image_message(recipient_id, image_url, notification_type)
    finally:
        mark_bot_attachment(recipient_id)  # echo tới muộn sau khi gửi xong vẫn nhận ra là ảnh của bot


async def _send_image_message(recipient_id: str, image_url: str, notification_type: str = "REGULAR") -> bool:
    url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/me/messages?access_token={settings.FB_PAGE_ACCESS_TOKEN}"
    record_bot_outgoing(recipient_id, image_url)

    # 1. Xác định đường dẫn file cục bộ trên server
    local_path = None
    from app.storage import media_path_from_url
    media_file = media_path_from_url(image_url)
    if media_file:
        local_path = str(media_file)
    elif os.path.isabs(image_url) and os.path.isfile(image_url):
        local_path = image_url
    elif image_url.startswith("/") or not (image_url.startswith("http://") or image_url.startswith("https://")):
        clean_rel = image_url.lstrip("/")
        candidate = os.path.join(ROOT_DIR, clean_rel)
        if os.path.exists(candidate) and os.path.isfile(candidate):
            local_path = candidate
        else:
            base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            candidate2 = os.path.join(base_dir, clean_rel)
            if os.path.exists(candidate2) and os.path.isfile(candidate2):
                local_path = candidate2
    elif os.path.isabs(image_url) and os.path.exists(image_url) and os.path.isfile(image_url):
        local_path = image_url

    instagram = is_instagram(recipient_id)

    # 2. Upload trực tiếp filedata nếu file tồn tại trên ổ đĩa (Instagram: gửi bằng URL, không upload ở đây)
    if local_path and not instagram and os.path.exists(local_path) and os.path.isfile(local_path):
        logger.info(f"Directly uploading local image to Facebook: {local_path}")
        try:
            filename = os.path.basename(local_path)
            content_type = "image/png" if filename.lower().endswith(".png") else "image/jpeg"
            with open(local_path, "rb") as f:
                file_bytes = f.read()

            data = {
                "recipient": json.dumps({"id": recipient_id}),
                "messaging_type": "RESPONSE",
                "notification_type": notification_type,
                "message": json.dumps({
                    "attachment": {
                        "type": "image",
                        "payload": {"is_reusable": True}
                    }
                })
            }
            files = {
                "filedata": (filename, file_bytes, content_type)
            }
            async with httpx.AsyncClient(timeout=45.0) as client:
                response = await client.post(url, data=data, files=files)
                if response.status_code == 200:
                    try:
                        res_json = response.json()
                        mid = res_json.get("message_id")
                        if mid:
                            record_bot_sent(mid)
                    except Exception:
                        pass
                    logger.info(f"Local image uploaded successfully to {recipient_id}.")
                    return True
                else:
                    logger.warning(f"Direct file upload to Facebook returned {response.status_code}: {response.text}. Falling back to URL payload.")
        except Exception as e:
            logger.warning(f"Error during local file upload to Facebook: {e}. Falling back to URL payload.")

    # 3. Fallback: Gửi qua URL payload
    full_url = _resolve_image_url(image_url)
    logger.info(f"Sending image via URL payload: {full_url}")

    payload = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "notification_type": notification_type,
        "message": {
            "attachment": {
                "type": "image",
                "payload": {
                    "url": full_url,
                    "is_reusable": True
                }
            }
        }
    }
    if instagram:
        payload.pop("notification_type", None)
        payload["message"]["attachment"]["payload"].pop("is_reusable", None)
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload)
            if response.status_code == 200:
                try:
                    res_json = response.json()
                    mid = res_json.get("message_id")
                    if mid:
                        record_bot_sent(mid)
                except Exception:
                    pass
                return True
            else:
                logger.error(f"Failed to send image message: {response.status_code} - {response.text}")
                return False
    except Exception as e:
        logger.error(f"Exception occurred while sending image message: {e}")
        return False


async def send_image_grid(recipient_id: str, images: list[str]) -> bool:
    mark_bot_attachment(recipient_id)
    try:
        return await _send_image_grid(recipient_id, images)
    finally:
        mark_bot_attachment(recipient_id)


async def _send_image_grid(recipient_id: str, images: list[str]) -> bool:
    """
    Gửi cụm ảnh dạng Image Grid / Attachments Album của Facebook Messenger (2 đến 6 ảnh).
    Facebook tự động xếp các ảnh thành cụm lưới / album trong 1 tin nhắn duy nhất:
    - Chỉ phát đúng 1 tiếng chuông (ting) duy nhất.
    - Khách chạm vào ảnh nào là mở to toàn màn hình ảnh đó để phóng to/zoom rõ nét.
    - Không bị cắt xén, không có card chữ vướng víu như Carousel.
    """
    if not settings.FB_PAGE_ACCESS_TOKEN or not recipient_id or not images:
        return False

    url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/me/messages?access_token={settings.FB_PAGE_ACCESS_TOKEN}"
    for u in images[:6]:
        record_bot_outgoing(recipient_id, u)
    resolved_urls = [_resolve_image_url(img) for img in images[:6]]
    if len(resolved_urls) < 2:
        return False

    # 1. Thử gửi dạng Image Grid Template
    grid_images = [{"url": u} for u in resolved_urls]
    payload_grid = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "message": {
            "attachment": {
                "type": "template",
                "payload": {
                    "template_type": "image_grid",
                    "elements": [
                        {
                            "images": grid_images
                        }
                    ]
                }
            }
        }
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload_grid)
            if response.status_code == 200:
                try:
                    res_json = response.json()
                    mid = res_json.get("message_id")
                    if mid:
                        record_bot_sent(mid)
                except Exception:
                    pass
                logger.info(f"Image grid ({len(grid_images)} images) sent successfully to {recipient_id}.")
                return True
            else:
                logger.warning(f"Facebook image_grid returned {response.status_code}: {response.text}. Trying attachments array fallback.")
    except Exception as e:
        logger.warning(f"Exception sending image_grid: {e}")

    # 2. Thử gửi dạng attachments array (Official Messenger Multi-image Album)
    payload_attachments = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "message": {
            "attachments": [
                {
                    "type": "image",
                    "payload": {
                        "url": u,
                        "is_reusable": True
                    }
                }
                for u in resolved_urls
            ]
        }
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload_attachments)
            if response.status_code == 200:
                try:
                    res_json = response.json()
                    mid = res_json.get("message_id")
                    if mid:
                        record_bot_sent(mid)
                except Exception:
                    pass
                logger.info(f"Attachments album ({len(resolved_urls)} images) sent successfully to {recipient_id}.")
                return True
            else:
                logger.warning(f"Facebook attachments array returned {response.status_code}: {response.text}")
                return False
    except Exception as e:
        logger.warning(f"Exception sending attachments array: {e}")
        return False


async def send_quick_replies(recipient_id: str, text: str, options: list[dict]) -> bool:
    url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/me/messages?access_token={settings.FB_PAGE_ACCESS_TOKEN}"
    payload = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "message": {
            "text": text,
            "quick_replies": options
        }
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload)
            if response.status_code == 200:
                return True
            else:
                logger.error(f"Failed to send quick replies: {response.status_code} - {response.text}")
                return False
    except Exception as e:
        logger.error(f"Exception occurred while sending quick replies: {e}")
        return False


async def send_image_carousel(recipient_id: str, images: list[str]) -> bool:
    mark_bot_attachment(recipient_id)
    try:
        return await _send_image_carousel(recipient_id, images)
    finally:
        mark_bot_attachment(recipient_id)


async def _send_image_carousel(recipient_id: str, images: list[str]) -> bool:
    """
    Gửi cụm ảnh dạng Generic Template (Carousel) của Facebook Messenger.
    Giúp gộp các ảnh vào 1 tin nhắn duy nhất trượt ngang, không spam nhiều thông báo cho khách.
    """
    if not settings.FB_PAGE_ACCESS_TOKEN or not recipient_id or not images:
        return False

    url = f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}/me/messages?access_token={settings.FB_PAGE_ACCESS_TOKEN}"
    elements = []
    for idx, img in enumerate(images[:10], 1):
        full_url = _resolve_image_url(img)
        title = f"Mẫu {idx}"
        subtitle = "Cotton 100% 260GSM, Form Oversize Gym Bro"
        img_low = img.lower()
        if "mau_moi_1" in img_low or "moi1" in img_low:
            title = "Bán chạy: mẫu 4, 6, 9, 10 + mẫu mới B1, B2, YL10-YL12, R6-R9"
            subtitle = "Form Oversize CBUM, Cotton 260GSM"
        elif "mau_moi_2" in img_low or "moi2" in img_low:
            title = "Mẫu mới: R1-R4"
            subtitle = "Form Oversize CBUM, Cotton 260GSM"
        elif "model_b1" in img_low:
            title = "Mẫu B1: Basketball Đen"
        elif "model_b2" in img_low:
            title = "Mẫu B2: Basketball Trắng"
        elif "nhom_1" in img_low:
            title = "Áo CBUM Đen (Mẫu 1-20)"
        elif "nhom_2" in img_low:
            title = "Áo CBUM Trắng (Mẫu 2-14)"
        elif "nhom_3" in img_low:
            title = "Quần short CBUM (Q1-Q4)"
        elif "nhom_4" in img_low:
            title = "Áo Wolves / Punk"
        elif "nhom_5" in img_low:
            title = "Áo CBUM & Quần (Q6-Q7)"
        elif "nhom_6" in img_low:
            title = "Áo CBUM (Mẫu 43-47)"

        elements.append({
            "title": title,
            "image_url": full_url,
            "subtitle": subtitle
        })

    payload = {
        "recipient": {"id": recipient_id},
        "messaging_type": "RESPONSE",
        "message": {
            "attachment": {
                "type": "template",
                "payload": {
                    "template_type": "generic",
                    "elements": elements
                }
            }
        }
    }

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(url, json=payload)
            if response.status_code == 200:
                try:
                    res_json = response.json()
                    mid = res_json.get("message_id")
                    if mid:
                        record_bot_sent(mid)
                except Exception:
                    pass
                logger.info(f"Image carousel ({len(elements)} items) sent successfully to {recipient_id}.")
                return True
            else:
                logger.warning(f"Facebook carousel returned {response.status_code}: {response.text}")
                return False
    except Exception as e:
        logger.warning(f"Exception sending image carousel: {e}")
        return False

