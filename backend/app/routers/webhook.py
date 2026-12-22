import re
import time
import asyncio
import logging
from typing import Any, Optional
from collections import defaultdict, OrderedDict
from fastapi import APIRouter, BackgroundTasks, Request, Response
from app.config import settings
from app.storage import data_file, read_json, write_json
from app.services.llm_service import generate_response
from app.services.facebook_service import (mark_instagram, send_text_message, send_image_message, send_image_grid, get_customer_name,
                                           send_sender_action, fetch_bot_app_id)
from app.services import human_reply as hr
from app.services.handover_service import (
    is_bot_sent,
    is_recent_bot_outgoing,
    is_recent_bot_attachment,
    bot_app_id,
    learn_bot_app_id,
    record_human_message,
    is_bot_paused,
    pause_bot,
    check_human_request_intent,
    record_last_customer
)
from app.services.telegram_service import send_handover_alert
from app.services.inbox_label_service import build_ad_label, label_customer

logger = logging.getLogger(__name__)
router = APIRouter()

# Lưu lịch sử hội thoại theo từng user (sender_id)
# Tối đa 20 messages để tránh context quá dài
# Lịch sử được lưu xuống file (DATA_DIR/conversations.json) để không mất khi server khởi động lại
MAX_HISTORY = 20
_CONVERSATIONS_FILE = data_file("conversations.json")
_conversation_history: dict[str, list] = defaultdict(list, read_json(_CONVERSATIONS_FILE, {}))


def _persist_history() -> None:
    try:
        write_json(_CONVERSATIONS_FILE, {k: v[-MAX_HISTORY:] for k, v in _conversation_history.items() if v})
    except Exception as e:
        logger.warning(f"Could not persist conversation history: {e}")

# 1. Chống Facebook Webhook retry lặp lại cùng một message ID (mid)
_processed_mids: OrderedDict[str, float] = OrderedDict()
MAX_PROCESSED_MIDS = 5000
MID_TTL_SECONDS = 600.0  # 10 phút

# 2. Khóa tuần tự theo từng khách hàng (tránh race condition khi khách nhắn nhiều câu dồn dập < 1s)
_user_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

# 3. Rate limiter cho tin nhắn báo lỗi/hệ thống bận (tối đa 1 thông báo mỗi 60 giây cho mỗi khách)
_last_error_sent: dict[str, float] = {}
ERROR_SUPPRESS_WINDOW = 60.0

# 4. Khách bấm 2 lần cùng 1 câu hỏi mẫu của quảng cáo trong vài giây: chỉ trả lời 1 lần (chat thật 04/12)
_last_text_seen: dict[str, tuple] = {}
DUPLICATE_TEXT_WINDOW = 90.0


# 5. Gom tin: khách nhắn nhiều tin liền nhau thì chờ khách ngừng nhắn rồi trả lời 1 lần (kyle 05/12: khách gửi
#    địa chỉ từng chút, bot trả lời lia lịa từng tin)
_pending_texts: dict[str, list] = defaultdict(list)
_pending_images: dict[str, list] = defaultdict(list)
_pending_seq: dict[str, int] = defaultdict(int)
_ADDR_ASK_RE = re.compile(r"sđt|số điện thoại|địa chỉ|phường|quận|tỉnh")


def _gather_window(sender_id: str, text: str, image_only: bool = False) -> float:
    """Số giây chờ khách nhắn tiếp. Đang xin sđt / địa chỉ, hoặc tin giống mảnh địa chỉ / sđt: chờ lâu hơn.
    Tin chỉ có ảnh: chờ khách gõ chữ đi kèm (chat thật 22/12: 2 ảnh rồi "Đặt 2 mẫu này size a nha shop" + "S",
    bot trả lời ảnh trước rồi trả lời chữ sau, thành 3 câu hỏi liền)."""
    base = float(settings.MESSAGE_GATHER_SECONDS or 0)
    addr = float(settings.MESSAGE_GATHER_ADDRESS_SECONDS or 0)
    if base <= 0 and addr <= 0:
        return 0.0
    if image_only and not (text or "").strip():
        return max(float(getattr(settings, "MESSAGE_GATHER_IMAGE_SECONDS", 0) or 0), base)
    last_bot = ""
    for m in reversed(_conversation_history.get(sender_id, [])):
        if m.get("role") == "assistant":
            last_bot = str(m.get("content") or "").lower()
            break
    t = text or ""
    looks_contact = bool(re.search(r"\d{9,}|(?:^|\s)\d+[a-zA-Z]?(?:/\d+)*\s+\w", t)) or hr.addr_fragment(t)
    if (_ADDR_ASK_RE.search(last_bot.rsplit("\n", 1)[-1]) or looks_contact) and addr > 0:
        return max(addr, base)
    return base


def merge_gathered(parts: list) -> str:
    """Ghép các tin khách vừa nhắn liền nhau thành 1 tin (bỏ tin lặp liền nhau do bấm 2 lần)."""
    out: list = []
    for p in parts:
        p = (p or "").strip()
        if not p:
            continue
        if out and re.sub(r"\W+", "", p.lower()) == re.sub(r"\W+", "", out[-1].lower()):
            continue
        out.append(p)
    return "\n".join(out)


def _queue_message(sender_id: str, text: Optional[str], images: list) -> int:
    if text:
        _pending_texts[sender_id].append(text)
    if images:
        _pending_images[sender_id].extend(images)
    _pending_seq[sender_id] += 1
    return _pending_seq[sender_id]


async def gather_message(sender_id: str, text: Optional[str], images: list) -> Optional[tuple]:
    """Chờ khách nhắn xong (tin chữ + ảnh). Trả (cả cụm chữ, các ảnh) để trả lời 1 lần,
    hoặc None nếu tin mới hơn sẽ trả lời thay (chat thật 05/12: bấm 2 nút + gửi 1 ảnh trong 5 giây)."""
    window = _gather_window(sender_id, text or "", image_only=bool(images) and not text)
    if window <= 0:
        return text or "", list(images or [])
    mine = _queue_message(sender_id, text, images)
    await asyncio.sleep(window)
    if _pending_seq[sender_id] != mine:
        return None
    parts = _pending_texts.pop(sender_id, [])
    imgs = _pending_images.pop(sender_id, [])
    return merge_gathered(parts), imgs


async def gather_text(sender_id: str, text: str) -> Optional[str]:
    """Như gather_message, chỉ tin chữ."""
    res = await gather_message(sender_id, text, [])
    return None if res is None else (res[0] or text)


def is_duplicate_text(sender_id: str, text: str) -> bool:
    """Cùng 1 câu dài (>= 12 ký tự) khách vừa gửi trong 90 giây -> không trả lời lại lần nữa."""
    norm = re.sub(r"\s+", " ", (text or "").lower()).strip(" ?.!")
    now = time.time()
    prev = _last_text_seen.get(sender_id)
    _last_text_seen[sender_id] = (norm, now)
    return bool(prev and len(norm) >= 12 and prev[0] == norm and now - prev[1] < DUPLICATE_TEXT_WINDOW)


def _has_messaged_us(customer_id: str) -> bool:
    """Khách này đã từng nhắn page chưa (theo dữ liệu bot đang có)."""
    if any(m.get("role") == "user" for m in _conversation_history.get(customer_id, [])):
        return True
    prof = _customer_profile(customer_id)
    return bool(prof.get("last_msg_at") or prof.get("gio_hang"))


# 5. Lời chào tự động của mẫu quảng cáo tin nhắn (chủ shop tự viết, có giá + hỏi cao nặng) cũng tới webhook như 1 tin
# Page gửi cho khách, cùng lúc với tin đầu tiên của khách (trước hoặc sau vài giây). Người thật không trả lời khách mới
# nhanh vậy được, nên tin Page gửi trong 20 giây quanh tin đầu tiên của khách không làm bot tạm dừng.
GREETING_ECHO_WINDOW = 20.0
_first_contact_at: dict[str, float] = {}


def _mark_first_contact(customer_id: str) -> None:
    """Ghi lúc khách mới (bot chưa có dữ liệu gì) nhắn tin đầu tiên hoặc vừa bấm quảng cáo."""
    if not customer_id or customer_id in _first_contact_at or _has_messaged_us(customer_id):
        return
    now = time.time()
    if len(_first_contact_at) > 5000:
        for k in [k for k, t in _first_contact_at.items() if now - t > 3600]:
            _first_contact_at.pop(k, None)
    _first_contact_at[customer_id] = now


def _note_ad_reply(customer_id: str) -> None:
    """Meta báo "Khách ... đã trả lời một quảng cáo" (chat thật 04/12): khách vào từ quảng cáo dù Facebook không gửi
    thông tin quảng cáo qua webhook. Bot coi khách hỏi sản phẩm đang chạy quảng cáo chính ("default" trong
    ad_campaigns.json, hiện là áo bóng rổ), kể cả khi tin đầu tiên của khách chỉ là "hi"."""
    _mark_first_contact(customer_id)
    try:
        if _customer_profile(customer_id).get("ad_models") or _has_messaged_us(customer_id):
            return
        from app.services.ad_service import featured_models
        from app.services.customer_service import save_customer_profile
        feat = featured_models()
        if feat:
            save_customer_profile(customer_id, ad_models=feat)
    except Exception as e:
        logger.warning(f"[Ad Referral] Could not note ad reply for {customer_id}: {e}")


# Tin tự động báo trạng thái đơn (Pancake / hãng vận chuyển) gửi qua Page: không phải người thật chat
_ORDER_NOTICE_RE = re.compile(
    r"đơn hàng\s+[A-Z]{2,5}\d{6,}|đã được (?:giao thành công|chuyển tới bưu cục|chuẩn bị giao)|"
    r"cảm ơn bạn đã mua sắm cùng chúng tôi|vui lòng lưu ý điện thoại", re.I)


def _all_templates(attachments: Any) -> bool:
    atts = [a for a in (attachments or []) if isinstance(a, dict)]
    return bool(atts) and all(str(a.get("type") or "") in ("template", "fallback") for a in atts)


def _template_text(attachments: Any) -> str:
    bits = []
    for a in attachments or []:
        if not isinstance(a, dict) or a.get("type") not in ("template", "fallback"):
            continue
        p = a.get("payload") or {}
        bits.append(str(p.get("text") or a.get("title") or ""))
        for e in p.get("elements") or []:
            if isinstance(e, dict):
                bits += [str(e.get("title") or ""), str(e.get("subtitle") or "")]
    return " ".join(b for b in bits if b).strip()


def _attachment_note(app_id: Any) -> str:
    return f"[Page vừa gửi ảnh/tệp, không phải bot gửi. Ứng dụng gửi: {app_id or 'không rõ'}]"


async def _human_took_over(customer_id: str, human_text: str, only_attachment: bool = False,
                           app_id: Any = None) -> None:
    """Người thật (chủ shop / nhân viên) nhắn khách qua Page Inbox: dừng bot với khách này, báo Telegram lần đầu."""
    record_last_customer(customer_id)
    is_first = record_human_message(customer_id)
    # Lưu tin nhắn của admin vào conversation history để bot nắm được ngữ cảnh nếu sau này unpause
    if human_text:
        _conversation_history[customer_id].append({"role": "assistant", "content": human_text})
    logger.info(f"[Handover] Admin intervened for customer {customer_id}: '{human_text[:60]}'. Bot PAUSED immediately!")
    if is_first:
        customer_name = await get_customer_name(customer_id)
        await send_handover_alert(
            customer_id=customer_id,
            customer_name=customer_name,
            event_type="human_chatting",
            user_text=human_text or (_attachment_note(app_id) if only_attachment else "[Hình ảnh/Tệp đính kèm]")
        )


async def _check_unknown_echo_later(customer_id: str, human_text: str, mid: str = "", only_attachment: bool = False,
                                    app_id: Any = None) -> None:
    """Page nhắn cho khách bot chưa thấy bao giờ: chờ 20 giây. Khách nhắn tin đầu tiên ngay sau đó -> đó là lời chào
    của quảng cáo, bỏ qua. Không thấy khách nhắn -> người thật đang trả lời khách cũ (dữ liệu bot mất sau khi deploy).
    Tin bot tự gửi mà ghi nhận chậm hơn tin echo (vd nhắn riêng cho người bình luận) cũng bỏ qua."""
    await asyncio.sleep(GREETING_ECHO_WINDOW)
    if (mid and is_bot_sent(mid)) or (not only_attachment and is_recent_bot_outgoing(customer_id, human_text)):
        return
    if only_attachment and is_recent_bot_attachment(customer_id):
        return
    if customer_id in _first_contact_at:
        logger.info(f"[Handover] Echo to new customer {customer_id} was the ad greeting: '{human_text[:60]}'. Bot keeps replying.")
        return
    await _human_took_over(customer_id, human_text, only_attachment, app_id)


# 6. Không gửi lặp cho khách khi 2 lượt trả lời chạy chồng nhau (chat thật 05/12 khách Hùng Âu: 12 ảnh, hỏi cao nặng
#    5 lần trong 35 giây): cùng 1 ảnh, cùng 1 câu, hay câu hỏi cao nặng vừa gửi trong OUTGOING_DEDUPE_SECONDS thì bỏ
_sent_log: dict[str, list] = defaultdict(list)
_MEASURE_Q_RE = re.compile(r"cao nặng|chiều cao|cân nặng|nặng (?:nhiêu|bao nhiêu)")


def _norm_out(text: str) -> str:
    return re.sub(r"\W+", " ", (text or "").lower()).strip()


def _recently_sent(sender_id: str, kind: str, key: str) -> bool:
    window = float(settings.OUTGOING_DEDUPE_SECONDS or 0)
    if window <= 0:
        return False
    now = time.time()
    log = [x for x in _sent_log.get(sender_id, []) if now - x[2] < window]
    _sent_log[sender_id] = log
    return any(k == kind and v == key for k, v, t in log)


def _note_sent(sender_id: str, kind: str, key: str) -> None:
    _sent_log[sender_id].append((kind, key, time.time()))


def _is_measure_question(text: str) -> bool:
    low = (text or "").lower()
    return "?" in low and bool(_MEASURE_Q_RE.search(low)) and len(low) < 120


async def send_text_once(sender_id: str, text: str, quick_replies: Optional[list] = None) -> bool:
    """Gửi 1 tin chữ, bỏ qua nếu vừa gửi y hệt (2 lượt chạy chồng nhau) hoặc vừa hỏi cao nặng xong."""
    key = _norm_out(text)
    if not key:
        return False
    if _recently_sent(sender_id, "text", key):
        logger.info(f"[Dedupe] Bỏ tin lặp cho {sender_id}: '{text[:50]}'")
        return False
    if _is_measure_question(text) and _recently_sent(sender_id, "measure_q", "1"):
        logger.info(f"[Dedupe] Vừa hỏi cao nặng {sender_id}, bỏ: '{text[:50]}'")
        return False
    _note_sent(sender_id, "text", key)
    if _is_measure_question(text):
        _note_sent(sender_id, "measure_q", "1")
    if quick_replies:
        await send_text_message(sender_id, text, quick_replies=quick_replies)
    else:
        await send_text_message(sender_id, text)
    return True


async def send_image_once(sender_id: str, url: str) -> bool:
    """Gửi 1 ảnh, bỏ qua nếu ảnh này vừa gửi cho khách mấy giây trước."""
    if _recently_sent(sender_id, "image", str(url)):
        logger.info(f"[Dedupe] Ảnh {str(url).rsplit('/', 1)[-1]} vừa gửi cho {sender_id}, bỏ.")
        return False
    _note_sent(sender_id, "image", str(url))
    await send_image_message(sender_id, url, notification_type="SILENT_PUSH")
    return True


async def send_ad_greeting(sender_id: str, campaign: dict) -> None:
    """Khách vừa bấm quảng cáo (chưa nhắn gì): câu giới thiệu mẫu quảng cáo, ảnh mẫu, rồi câu hỏi."""
    from app.services.customer_service import save_customer_profile
    greeting = str(campaign.get("greeting_text") or "").strip()
    images = list(campaign.get("resolved_images") or [])
    lines = [x.strip() for x in greeting.split("\n") if x.strip()]
    head, tail = (lines[0], " ".join(lines[1:])) if len(lines) > 1 else (greeting, "")
    # Gửi kèm 2 ảnh ghép mẫu mới sau ảnh mẫu quảng cáo để khách thấy nhiều mẫu, dễ lấy 2 món (kyle 05/12)
    _collages = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]
    if images and not set(images) & set(_collages):
        images += _collages
        if head and "mẫu mới" not in greeting:
            head = f"{head} Em gửi thêm anh mấy mẫu mới bên em nha."
    if greeting:
        # ghi lịch sử trước khi gửi: sự kiện quảng cáo tới lần 2 trong lúc đang gửi thì không chào lại
        _conversation_history[sender_id].append({"role": "assistant", "content": greeting})
    if head:
        await send_text_once(sender_id, head)
    for img in images:
        await send_image_once(sender_id, img)
    if tail:
        await send_text_once(sender_id, tail)
    if images:
        save_customer_profile(sender_id, has_sent_product_photos=True, anh_gan_nhat=list(images))



_GET_STARTED_PAYLOADS = {"GET_STARTED", "GET_STARTED_PAYLOAD", "GETSTARTED", "BAT_DAU", "START", "<POSTBACK_PAYLOAD>"}
_GET_STARTED_TEXTS = {"bắt đầu", "bat dau", "get started", "bắt đầu.", "start"}


async def resolve_ad_names(campaign: dict) -> dict:
    """Tra tên quảng cáo, nhóm quảng cáo, chiến dịch từ ad_id qua Marketing API (nếu đã cấu hình)."""
    from app.services import meta_ads_service as ads
    ad_id = str(campaign.get("ad_id") or "").strip()
    if not ad_id or not ads.is_configured():
        return {}
    try:
        return await ads.lookup_ad(ad_id)
    except Exception:
        return {}


def is_get_started(postback: dict, message: dict) -> bool:
    """Khách bấm nút "Bắt đầu" lần đầu vào chat (postback) hoặc gõ đúng chữ "Bắt đầu"."""
    payload = str((postback or {}).get("payload") or "").strip().upper()
    title = str((postback or {}).get("title") or "").strip().lower()
    text = str((message or {}).get("text") or "").strip().lower()
    return payload in _GET_STARTED_PAYLOADS or title in _GET_STARTED_TEXTS or text in _GET_STARTED_TEXTS


async def send_welcome(sender_id: str, user_text: str = "") -> None:
    from app.services.customer_service import save_customer_profile
    from app.services.new_models_service import get_new_models
    welcome = settings.WELCOME_TEXT
    # Câu hỏi cao nặng gửi SAU ảnh, kèm nút chọn cân nặng (nút chỉ hiện dưới tin cuối cùng của shop)
    lines = [x.strip() for x in (welcome or "").split("\n") if x.strip()]
    head, tail = (lines[0], "\n".join(lines[1:])) if len(lines) > 1 else (welcome, "")
    await send_text_once(sender_id, head)
    images = [m.get("image_url") for m in get_new_models()[:2] if m.get("image_url")]
    if not images:
        images = ["/static/products/mau_moi_1.png", "/static/products/mau_moi_2.png"]
    for img in images:
        await send_image_once(sender_id, img)
    if tail:
        await send_text_once(sender_id, tail, hr.size_quick_replies() if _is_measure_question(tail) else None)
    save_customer_profile(sender_id, has_sent_product_photos=True)
    _conversation_history[sender_id].append({"role": "user", "content": user_text or "Bắt đầu"})
    _conversation_history[sender_id].append({"role": "assistant", "content": f"{welcome}\n[Đã gửi 2 ảnh mẫu mới]"})

# "có ai không", "alo shop" ở tin ĐẦU TIÊN chỉ là lời chào -> bot chào lại, không im lặng chờ người
_SOFT_CALL_RE = re.compile(
    r"^\s*(?:alo+\s*)?(?:shop\s*(?:ơi|oi)?\s*)?(?:có ai (?:không|ko|k|khong)|co ai (?:khong|ko)|alo shop(?:\s*(?:ơi|oi))?|alo+)"
    r"\s*(?:shop|ạ|a|vậy|v|ơi|oi)?\s*[?.!]*\s*$"
)


async def send_like_human(sender_id: str, text: str, started: float = 0.0, quick_replies: Optional[list] = None) -> None:
    """
    Gửi tin như người thật nhắn: hiện "đang soạn tin...", chờ chút theo độ dài tin,
    tin 2 dòng thì tách thành 2 tin liên tiếp. Chủ shop vào chat giữa chừng thì dừng.
    """
    bubbles = hr.split_bubbles(text)
    for i, bubble in enumerate(bubbles):
        if settings.HUMAN_TYPING_DELAY > 0:
            await send_sender_action(sender_id, "typing_on")
            wait = settings.HUMAN_TYPING_DELAY * min(0.8 + len(bubble) / 45.0, 3.0)
            if i == 0 and started:
                wait -= time.monotonic() - started  # thời gian bot đã nghĩ cũng tính là thời gian gõ
            if wait > 0:
                await asyncio.sleep(wait)
            paused, _ = is_bot_paused(sender_id)
            if paused:
                return
        await send_text_once(sender_id, bubble, quick_replies if i == len(bubbles) - 1 else None)


def _customer_profile(sender_id: str) -> dict:
    try:
        from app.services.customer_service import get_customer_profile
        return get_customer_profile(sender_id) or {}
    except Exception:
        return {}


def is_mid_duplicate(mid: str) -> bool:
    """Kiểm tra và ghi nhận mid. Trả về True nếu mid đã từng được xử lý trong cache."""
    if not mid:
        return False
    now = time.time()
    # Dọn dẹp cache quá hạn
    while _processed_mids and (now - next(iter(_processed_mids.values()))) > MID_TTL_SECONDS:
        _processed_mids.popitem(last=False)

    if mid in _processed_mids:
        return True

    _processed_mids[mid] = now
    if len(_processed_mids) > MAX_PROCESSED_MIDS:
        _processed_mids.popitem(last=False)
    return False


def should_suppress_error(sender_id: str) -> bool:
    """Trả về True nếu vừa gửi thông báo bận/lỗi cho khách này trong vòng 60 giây."""
    now = time.time()
    last_time = _last_error_sent.get(sender_id, 0.0)
    if (now - last_time) < ERROR_SUPPRESS_WINDOW:
        return True
    _last_error_sent[sender_id] = now
    return False


def _trim_history(history: list) -> list:
    """Giữ lại tối đa MAX_HISTORY messages gần nhất."""
    if len(history) > MAX_HISTORY:
        return history[-MAX_HISTORY:]
    return history


@router.get("/webhook")
async def verify_webhook(request: Request):
    """
    Xác thực Facebook Messenger Webhook
    Facebook gửi: GET /webhook?hub.mode=subscribe&hub.challenge=...&hub.verify_token=...
    """
    params = request.query_params
    hub_mode = params.get("hub.mode")
    hub_verify_token = params.get("hub.verify_token")
    hub_challenge = params.get("hub.challenge")

    logger.info(f"Received webhook verification: mode={hub_mode}, token={hub_verify_token}, challenge={hub_challenge}")

    if hub_mode == "subscribe" and hub_verify_token == settings.FB_VERIFY_TOKEN:
        logger.info("Webhook verification successful!")
        return Response(content=str(hub_challenge or ""), media_type="text/plain", status_code=200)

    logger.warning(f"Webhook verification failed! Expected token: {settings.FB_VERIFY_TOKEN}, got: {hub_verify_token}")
    return Response(content="Verification failed: token mismatch", media_type="text/plain", status_code=403)


@router.post("/webhook")
async def handle_webhook(request: Request, background_tasks: BackgroundTasks):
    try:
        data = await request.json()
    except Exception:
        return {"status": "INVALID_JSON"}
    # "page" = Messenger, "instagram" = tin nhắn Instagram (cùng 1 bot trả lời)
    if data.get("object") not in ("page", "instagram"):
        return {"status": "NOT_A_PAGE_EVENT"}
    # Trả 200 cho Facebook ngay, việc trả lời khách (có "đang soạn tin..." như người thật) chạy ngay sau đó.
    # Facebook chỉ chờ webhook khoảng 20 giây, chờ lâu hơn sẽ bị gửi lại / đánh dấu webhook lỗi.
    background_tasks.add_task(process_webhook_data, data)
    return {"status": "EVENT_RECEIVED"}


_comment_tasks: set = set()


async def _handle_comment(page_id: str, value: dict) -> None:
    try:
        from app.services.comment_service import handle_feed_change
        action = await handle_feed_change(page_id, value)
        logger.info(f"[Comment] {action}")
    except Exception as e:
        logger.error(f"[Comment] lỗi xử lý bình luận: {e}", exc_info=True)


# Tin kèm ảnh nói về chính ảnh đó ("áo này", "mẫu này", "cái trong hình")
_PHOTO_REF_RE = re.compile(r"(?:áo|mẫu|cái|bộ|quần|hình|ảnh|màu)\s+(?:này|nay|đó|trong (?:hình|ảnh))|(?:^|\s)này(?:\s|$|\?)")

# 7. Facebook có lúc gửi sự kiện quảng cáo 2 lần liền cho 1 khách (chat thật 05/12): chỉ xử lý 1 lần
_recent_referral: dict[str, float] = {}
REFERRAL_DEDUPE_SECONDS = 120.0


async def _ad_referral_extras(sender_id: str, campaign: dict) -> None:
    """Phần chậm khi khách vào từ quảng cáo: tra tên quảng cáo / nhóm, gắn nhãn chat, báo Telegram."""
    from app.services.customer_service import save_customer_profile
    from app.services.telegram_service import send_ad_referral_alert
    from app.services.ad_service import refine_campaign_by_names
    try:
        ad_info = await resolve_ad_names(campaign)
        refined = refine_campaign_by_names(campaign, ad_info)
        if refined is not campaign and refined.get("model_codes") != campaign.get("model_codes"):
            save_customer_profile(sender_id, ad_models=refined.get("model_codes", []),
                                  ad_campaign_name=refined.get("name", ""))
        campaign = refined
        logger.info(f"[Ad Referral] Customer {sender_id} entered via ad: "
                    f"{campaign.get('name')} (ref={campaign.get('ad_ref')}, ad_id={campaign.get('ad_id')})")
        if ad_info.get("ad_name") or ad_info.get("adset_name"):
            save_customer_profile(sender_id, ad_name=ad_info.get("ad_name", ""),
                                  adset_name=ad_info.get("adset_name", ""),
                                  meta_campaign_name=ad_info.get("campaign_name", ""))
        label = build_ad_label(ad_info.get("ad_name", ""), ad_info.get("adset_name", ""),
                               fallback=campaign.get("ad_title") or campaign.get("name") or "")
        if label:
            await label_customer(sender_id, label)
        customer_name = await get_customer_name(sender_id)
        await send_ad_referral_alert(
            customer_id=sender_id,
            customer_name=customer_name,
            campaign_name=campaign.get("name", "Quảng cáo Fitman"),
            ad_id=campaign.get("ad_id", ""),
            ad_ref=campaign.get("ad_ref", ""),
            model_codes=campaign.get("model_codes", []),
            ad_title=campaign.get("ad_title", ""),
            photo_url=campaign.get("photo_url"),
            post_id=campaign.get("post_id", ""),
            ad_name=ad_info.get("ad_name", ""),
            adset_name=ad_info.get("adset_name", ""),
            meta_campaign_name=ad_info.get("campaign_name", ""),
        )
    except Exception as ex:
        logger.warning(f"Error handling ad referral extras for {sender_id}: {ex}")


async def process_webhook_data(data: dict) -> None:
    """Xử lý các tin nhắn trong 1 lần Facebook gọi webhook (tin của cùng 1 khách chạy lần lượt theo khóa từng khách)."""
    if data.get("object") in ("page", "instagram"):
        if data.get("object") == "instagram":
            # Tin Instagram: ghi nhận khách là khách Instagram để gửi trả lời đúng kiểu Instagram
            for _entry in data.get("entry", []) or []:
                for _ev in _entry.get("messaging", []) or []:
                    _m = _ev.get("message") or {}
                    _uid = ((_ev.get("recipient") if _m.get("is_echo") else _ev.get("sender")) or {}).get("id")
                    mark_instagram(_uid)
        # Facebook có lúc gửi nhiều tin của 1 khách trong cùng 1 lần gọi: tin cuối cùng trả lời cho cả cụm
        _last_text_event: dict = {}
        for _entry in data.get("entry", []) or []:
            for _ev in _entry.get("messaging", []) or []:
                _msg = _ev.get("message") or {}
                if (_msg.get("text") or _msg.get("attachments")) and not _msg.get("is_echo"):
                    _last_text_event[(_ev.get("sender") or {}).get("id")] = id(_ev)
        _deferred_ads: list = []
        for entry in data.get("entry", []):
            # Bình luận mới trên bài / quảng cáo (webhook field "feed")
            # Chạy riêng từng bình luận (có chờ 20-60s cho giống người) để không làm chậm tin nhắn Messenger
            for change in entry.get("changes", []) or []:
                if change.get("field") == "feed":
                    task = asyncio.create_task(_handle_comment(str(entry.get("id") or ""), change.get("value") or {}))
                    _comment_tasks.add(task)
                    task.add_done_callback(_comment_tasks.discard)
            for event in entry.get("messaging", []):
                sender_id = event.get("sender", {}).get("id")
                message = event.get("message", {})

                # -------------------------------------------------------------
                # 1. Xử lý tin nhắn Echo (từ Page gửi đi)
                # -------------------------------------------------------------
                if message.get("is_echo"):
                    mid = message.get("mid")
                    app_id = message.get("app_id")
                    customer_id = event.get("recipient", {}).get("id")
                    human_text = message.get("text") or ""
                    only_attachment = bool(message.get("attachments")) and not human_text.strip()
                    # Thẻ có nút (template) chỉ phần mềm gửi được, người nhắn tay không gửi được: vd Pancake tự báo
                    # "Đơn hàng PKE... đã được chuyển tới bưu cục" + nút "Xem đơn hàng" (ảnh chat trong static/feedback)
                    template_text = _template_text(message.get("attachments"))
                    only_template = only_attachment and _all_templates(message.get("attachments"))

                    # Phân biệt tin nhắn do Bot gửi vs Người thật (Chủ shop/Admin) gửi:
                    # 1. Message ID (mid) nằm trong danh sách bot vừa gửi qua Graph API (-> nhớ luôn app_id của bot)
                    # 2. Hoặc app_id trùng app của bot (FB_APP_ID, hoặc hỏi Facebook / học từ echo của bot)
                    # 3. Hoặc cặp (customer_id, text) trùng với tin nhắn bot vừa dispatch
                    # 4. Hoặc echo chỉ có ảnh / tệp khi bot đang / vừa gửi ảnh cho khách này (kyle 12/12: echo ảnh
                    #    tới trước khi Facebook trả mid cho bot -> bot tưởng nhân viên chat, tự dừng 2 giờ)
                    is_from_bot = False
                    if mid and is_bot_sent(mid):
                        is_from_bot = True
                        learn_bot_app_id(app_id)
                    else:
                        if app_id and not bot_app_id():
                            await fetch_bot_app_id()
                        if app_id and bot_app_id() and str(app_id) == bot_app_id():
                            is_from_bot = True
                        elif customer_id and not only_attachment and is_recent_bot_outgoing(customer_id, human_text):
                            is_from_bot = True
                        elif customer_id and only_attachment and is_recent_bot_attachment(customer_id):
                            is_from_bot = True

                    if is_from_bot:
                        continue
                    if only_attachment:
                        logger.info(f"[Handover] Attachment echo to {customer_id} not from bot (app_id={app_id}, "
                                    f"bot app_id={bot_app_id() or '?'})")

                    # Bỏ qua các tin nhắn tự động từ hệ thống Facebook (Meta Automations, Ads Templates, Call Suggestion)
                    # TUYỆT ĐỐI KHÔNG coi đây là Người thật nhắn để tránh dừng bot oan!
                    is_meta_automated = only_template or _ORDER_NOTICE_RE.search(human_text or "") is not None or any(
                        k in human_text.lower() for k in [
                        "hãy gọi ngay để được phục vụ nhanh hơn",
                        "hay goi ngay de duoc phuc vu nhanh hon",
                        "gọi cho fitman",
                        "goi cho fitman",
                        "gợi ý gọi thoại",
                        "goi y goi thoai",
                        "bạn có thắc mắc nào cần trao đổi",
                        "ban co thac mac nao can trao doi",
                        "bạn đang tìm mẫu áo thun",
                        "ban dang tim mau ao thun",
                        "tin trả lời quảng cáo",
                        "tin tra loi quang cao",
                        "gọi cho",
                        # Lời chào / thông báo tự động của Meta thấy trong chat thật 04/12
                        "đã trả lời một quảng cáo",
                        "đã trả lời về một bài viết",
                        "tác nhân ai",
                        "chúng tôi có thể giúp gì cho bạn",
                        "bạn đang tìm mẫu áo",
                        "đã đặt giai đoạn",
                        # Tin nhắc tự động của Meta khi khách im lâu (chat thật 05/12)
                        "thật ngại quá",
                        "that ngai qua",
                        "có làm gì a giận",
                        "có làm gì anh giận",
                    ])
                    if is_meta_automated and only_template:
                        logger.info(f"[Handover] Ignored automated template echo to {customer_id} (app_id={app_id}): "
                                    f"'{template_text[:80]}'. Bot will NOT pause.")
                        continue
                    first_at = _first_contact_at.get(customer_id) if customer_id else None
                    if not is_meta_automated and first_at is not None and time.time() - first_at < GREETING_ECHO_WINDOW:
                        # Tới ngay sau tin đầu tiên của khách mới: lời chào tự động của mẫu quảng cáo, không phải người thật
                        is_meta_automated = True
                    if is_meta_automated:
                        if customer_id and "đã trả lời một quảng cáo" in human_text.lower():
                            _note_ad_reply(customer_id)
                        logger.info(f"[Handover] Ignored Meta automated echo: '{human_text[:60]}'. Bot will NOT pause.")
                        continue
                    if customer_id and first_at is None and not _has_messaged_us(customer_id):
                        # Khách bot chưa thấy nhắn bao giờ: có thể là lời chào quảng cáo tới trước tin đầu tiên của khách.
                        # Chờ xem (không chặn các tin khác trong cùng lần gọi webhook)
                        asyncio.create_task(_check_unknown_echo_later(customer_id, human_text, mid or "",
                                                                      only_attachment, app_id))
                        continue

                    # Nếu KHÔNG phải Bot gửi và không phải Meta auto -> Chắc chắn 100% là NGƯỜI THẬT (Admin/Chủ shop) nhắn qua Page Inbox!
                    # LẬP TỨC DỪNG BOT VỚI KHÁCH NÀY!
                    if customer_id:
                        await _human_took_over(customer_id, human_text, only_attachment, app_id)
                    continue

                # -------------------------------------------------------------
                # 1b. Ghi nhận khi Admin đọc tin nhắn của khách
                # -------------------------------------------------------------
                if "read" in event:
                    recipient_id = event.get("recipient", {}).get("id")
                    if recipient_id:
                        record_last_customer(recipient_id)

                # -------------------------------------------------------------
                # 1c. Xử lý sự kiện khách vào từ Quảng cáo Facebook (Ads Referral / CTM)
                # -------------------------------------------------------------
                postback = event.get("postback", {})
                referral = event.get("referral") or message.get("referral") or postback.get("referral")
                start_clicked = is_get_started(postback, message)
                if not referral and postback.get("payload") and not start_clicked:
                    p_load = str(postback.get("payload") or "").strip()
                    if p_load:
                        referral = {"ref": p_load, "source": "ADS"}

                # Khách bấm "Bắt đầu" (không đến từ quảng cáo): chào ngắn + hỏi ngay chiều cao cân nặng + 2 mẫu mới.
                # Bot đã chào khách rồi (khách "Alo" rồi mới gõ "Bắt đầu") thì không gửi lại y nguyên lời chào
                if sender_id and start_clicked and not referral and not postback and any(
                        m.get("role") == "assistant" for m in _conversation_history.get(sender_id, [])):
                    start_clicked = False
                if sender_id and start_clicked and not referral:
                    paused, _ = is_bot_paused(sender_id)
                    if not paused:
                        await send_welcome(sender_id, message.get("text"))
                    continue

                if sender_id and referral:
                    _mark_first_contact(sender_id)
                    from app.services.ad_service import resolve_ad_campaign
                    from app.services.customer_service import save_customer_profile
                    from datetime import datetime

                    campaign = resolve_ad_campaign(referral)
                    if campaign:
                        # Ghi ngay mẫu quảng cáo khách bấm (câu trả lời dựa vào đây); phần chậm (tra tên quảng cáo,
                        # gắn nhãn, báo Telegram) làm sau để không làm trễ tin của khách (chat thật 05/12 khách Hùng Âu:
                        # tin có kèm quảng cáo bị trễ, bot trả lời tách 2 lần)
                        _dup_ref = time.time() - _recent_referral.get(sender_id, 0.0) < REFERRAL_DEDUPE_SECONDS
                        _recent_referral[sender_id] = time.time()
                        save_customer_profile(
                            sender_id,
                            source="facebook_ads",
                            ad_id=campaign.get("ad_id", ""),
                            ad_post_id=campaign.get("post_id", ""),
                            post_id=campaign.get("post_id", ""),
                            ad_title=campaign.get("ad_title", ""),
                            ad_ref=campaign.get("ad_ref", ""),
                            ad_campaign_name=campaign.get("name", ""),
                            ad_models=campaign.get("model_codes", []),
                            ad_photo_url=campaign.get("photo_url", ""),
                            first_ad_click_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                        )
                        has_content = bool(message.get("text") or message.get("attachments"))
                        if not _dup_ref:
                            if has_content:
                                _deferred_ads.append((sender_id, campaign))
                            else:
                                await _ad_referral_extras(sender_id, campaign)

                        # Khách vừa bấm quảng cáo mà chưa nhắn gì: mẫu tin nhắn quảng cáo của Meta đã chào rồi,
                        # bot chỉ chào khi bật AD_GREETING_ON_REFERRAL (và chỉ 1 lần dù sự kiện tới 2 lần)
                        if not has_content:
                            paused, _ = is_bot_paused(sender_id)
                            if settings.AD_GREETING_ON_REFERRAL and not _dup_ref and not paused \
                                    and not _conversation_history.get(sender_id):
                                await send_ad_greeting(sender_id, campaign)
                            continue

                # -------------------------------------------------------------
                # 2. Xử lý tin nhắn từ Khách hàng
                # -------------------------------------------------------------
                user_text = message.get("text")
                mid = message.get("mid")
                attachments = message.get("attachments") or []
                is_sticker = bool(message.get("sticker_id"))

                # Chống Facebook Webhook retry xử lý lặp lại cùng một mid
                if mid and is_mid_duplicate(mid):
                    logger.info(f"[Webhook] Duplicate mid '{mid}' from sender {sender_id}. Skipping retry.")
                    continue

                image_urls = []
                if not is_sticker and attachments:
                    for att in attachments:
                        if att.get("type") == "image":
                            p_url = att.get("payload", {}).get("url")
                            if p_url:
                                image_urls.append(p_url)

                has_image = len(image_urls) > 0

                if sender_id and (user_text or has_image):
                    record_last_customer(sender_id)
                    _mark_first_contact(sender_id)
                    if _last_text_event.get(sender_id) not in (None, id(event)) and _gather_window(sender_id, user_text or "") > 0:
                        _queue_message(sender_id, user_text, image_urls)
                        continue
                    gathered = await gather_message(sender_id, user_text, image_urls)
                    if gathered is None:
                        logger.info(f"[Gather] {sender_id} nhắn tiếp, gộp '{(user_text or '[ảnh]')[:40]}' vào tin sau.")
                        continue
                    user_text, image_urls = gathered
                    has_image = bool(image_urls)
                    if not user_text and not has_image:
                        continue
                    user_lock = _user_locks[sender_id]
                    async with user_lock:
                        try:
                            try:
                                from app.services.customer_service import save_customer_profile
                                from datetime import datetime
                                save_customer_profile(sender_id, last_msg_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                                      last_msg_text=(user_text or "[ảnh]")[:200])
                            except Exception:
                                pass
                            # Kiểm tra xem Bot có đang bị tạm dừng với khách này không (do người thật đang chat hoặc mới yêu cầu)
                            paused, remaining = is_bot_paused(sender_id)
                            if paused:
                                logger.info(f"[Handover] Bot is paused for customer {sender_id} ({remaining:.0f}s left). Skipping auto-reply.")
                                continue
                            # Khách cũ nhắn lại (kyle 10/12, khách Phú Gym): báo chủ shop, chờ chủ shop trả lời trước
                            try:
                                from app.services import returning_service as _rs
                                _kc, _kc_new = await _rs.check(sender_id, bool(_conversation_history.get(sender_id)))
                            except Exception as _e:
                                logger.warning(f"[Khách cũ] Lỗi tra khách cũ {sender_id}: {type(_e).__name__}")
                                _kc, _kc_new = "normal", False
                            if _kc_new:
                                asyncio.create_task(_rs.alert(sender_id, await get_customer_name(sender_id),
                                                              user_text or "[ảnh]"))
                            if _kc == "hold":
                                _rs.add_pending(sender_id, user_text, image_urls)
                                logger.info(f"[Khách cũ] {sender_id}: giữ tin, chờ chủ shop.")
                                continue
                            if user_text and not has_image and is_duplicate_text(sender_id, user_text):
                                logger.info(f"[Webhook] Same question again from {sender_id} within {DUPLICATE_TEXT_WINDOW:.0f}s. Skipping.")
                                continue

                            # 2a. Nếu khách hàng gửi HÌNH ẢNH (mẫu áo/quần)
                            if has_image:
                                logger.info(f"[Image] Customer {sender_id} sent image(s): {len(image_urls)}")
                                customer_name = await get_customer_name(sender_id)

                                # Gửi cảnh báo ngay cho shop owner qua Telegram (kèm ảnh nếu có)
                                await send_handover_alert(
                                    customer_id=sender_id,
                                    customer_name=customer_name,
                                    event_type="customer_sent_image",
                                    user_text=user_text or "[Đã gửi ảnh mẫu]",
                                    image_url=image_urls[0] if image_urls else None,
                                    extra_image_urls=image_urls[1:5],
                                )

                                # Câu hỏi về chính ảnh vừa gửi ("áo này còn size L không"): chủ shop xem ảnh rồi trả lời
                                # "Đây b", "nè", "ảnh b gửi đó" kèm ảnh (chat thật 12/12) cũng là nói về chính ảnh đó
                                _about_photo = bool(user_text and (_PHOTO_REF_RE.search(user_text.lower())
                                                                   or hr.is_photo_deictic(user_text.lower())))
                                if not user_text or _about_photo:
                                    # Phản hồi nhẹ nhàng giữ chân khách trên Facebook Messenger
                                    prof = _customer_profile(sender_id)
                                    try:
                                        from app.services.llm_service import cart_info as _cart_info
                                        _order_done = bool(_cart_info(prof)["da_len_don"])
                                    except Exception:
                                        _order_done = False
                                    _has_measure = bool(prof.get("can_nang") or prof.get("chieu_cao"))
                                    _ut = (user_text or "").lower()
                                    if user_text and not _order_done and hr.is_photo_order(_ut):
                                        # "Đặt 2 mẫu này size S" kèm ảnh: ghi size, báo chủ shop, chỉ hỏi cao nặng khi chưa
                                        # có size lẫn số đo (chat thật 22/12)
                                        from app.services.llm_service import is_question_msg as _isq
                                        _sz = hr.size_from_message(_ut, _isq(_ut), True)
                                        if _sz and _sz != "XXL":
                                            try:
                                                from app.services.customer_service import save_customer_profile as _scp
                                                _scp(sender_id, size_ao=_sz)
                                                prof["size_ao"] = _sz
                                            except Exception:
                                                pass
                                        image_reply = hr.photo_order_reply(_ut, prof.get("size_ao"), _has_measure)
                                    else:
                                        _asked = hr.asked_size(_ut) or hr.size_from_message(_ut, False, False) if user_text else None
                                        image_reply = hr.image_received_reply(prof.get("size_ao"),
                                                                              _has_measure or bool(_asked),
                                                                              order_done=_order_done)
                                    image_reply = hr.apply_xung_ho(image_reply, prof.get("xung_ho"))

                                    _no_size = not (prof.get("size_ao") or prof.get("can_nang"))
                                    await send_like_human(sender_id, image_reply, quick_replies=hr.size_quick_replies()
                                                          if _no_size and _is_measure_question(image_reply.split("\n")[-1]) else None)
                                    _conversation_history[sender_id].append(
                                        {"role": "user", "content": f"[Khách gửi ảnh mẫu]{f': {user_text}' if user_text else ''}"})
                                    _conversation_history[sender_id].append({"role": "assistant", "content": image_reply})
                                    continue
                                # Khách gửi ảnh kèm câu hỏi trong cùng lúc: chủ shop xem ảnh qua Telegram,
                                # bot trả lời câu hỏi 1 lần, không gửi thêm câu "em nhận được ảnh" (chat thật 05/12)
                                _conversation_history[sender_id].append({"role": "user", "content": "[Khách gửi ảnh mẫu]"})

                            # Kiểm tra nếu khách hàng yêu cầu gặp người thật / nhân viên
                            wants_human = check_human_request_intent(user_text)
                            if wants_human and _SOFT_CALL_RE.match((user_text or "").lower()) and not any(
                                    m.get("role") == "assistant" for m in _conversation_history[sender_id]):
                                wants_human = False  # tin đầu tiên "có ai không shop": chào lại khách
                            if wants_human:
                                logger.info(f"[Handover] Customer {sender_id} requested human: '{user_text}'")
                                pause_bot(sender_id, reason="customer_requested")
                                customer_name = await get_customer_name(sender_id)

                                # Gửi cảnh báo ngay cho shop owner qua Telegram
                                await send_handover_alert(
                                    customer_id=sender_id,
                                    customer_name=customer_name,
                                    event_type="customer_requested",
                                    user_text=user_text
                                )

                                # Phản hồi nhẹ nhàng cho khách rồi dừng tự động
                                handoff_reply = hr.apply_xung_ho(hr.HANDOFF_REPLY, _customer_profile(sender_id).get("xung_ho"))
                                await send_text_message(sender_id, handoff_reply)
                                _conversation_history[sender_id].append({"role": "user", "content": user_text})
                                _conversation_history[sender_id].append({"role": "assistant", "content": handoff_reply})
                                continue

                            # Lấy lịch sử hội thoại của user này
                            history = _trim_history(_conversation_history[sender_id])

                            # Lấy tên khách hàng từ Facebook Graph API
                            customer_name = await get_customer_name(sender_id)

                            started = time.monotonic()
                            if settings.HUMAN_TYPING_DELAY > 0:
                                await send_sender_action(sender_id, "typing_on")
                            res = await generate_response(
                                history,
                                user_text,
                                customer_name=customer_name,
                                sender_id=sender_id
                            )
                            reply_text = res.get("reply_text", "")
                            suggested_images = res.get("suggested_images") or []
                            if not suggested_images and res.get("suggested_image"):
                                suggested_images = [res.get("suggested_image")]
                            follow_up_text = res.get("follow_up_text", "")
                            quick_replies = res.get("quick_replies") or None  # nút chọn cân nặng dưới câu hỏi cuối
                            if res.get("handover"):
                                # Khách đồng ý gặp nhân viên: dừng bot, báo chủ shop vào chat
                                pause_bot(sender_id, reason="customer_requested")
                                try:
                                    await send_handover_alert(
                                        customer_id=sender_id,
                                        customer_name=customer_name,
                                        event_type="customer_requested",
                                        user_text=user_text,
                                    )
                                except Exception as ex:
                                    logger.warning(f"handover alert failed: {ex}")
                            elif res.get("need_owner"):
                                # Bot không chắc câu trả lời -> báo chủ shop vào trả lời
                                try:
                                    await send_handover_alert(
                                        customer_id=sender_id,
                                        customer_name=customer_name,
                                        event_type="bot_unsure",
                                        user_text=user_text,
                                    )
                                except Exception as ex:
                                    logger.warning(f"bot_unsure alert failed: {ex}")

                            # Cập nhật lịch sử — chỉ lưu user + assistant có text content
                            # Bỏ: role=system, role=tool, assistant chỉ có tool_calls (không có text)
                            updated = res.get("updated_messages", [])
                            if updated:
                                clean_history = []
                                for m in updated:
                                    role = m.get("role")
                                    if role == "user":
                                        clean_history.append(m)
                                    elif role == "assistant" and m.get("content"):
                                        # Chỉ lưu assistant message có nội dung text thực sự
                                        clean_history.append({"role": "assistant", "content": m["content"]})
                                # Gán history sau khi đã duyệt hết toàn bộ updated messages
                                _conversation_history[sender_id] = clean_history

                            # KIỂM TRA LẦN CUỐI: Trong lúc bot đang suy nghĩ (gọi LLM), nếu người thật đã vào nhắn tin thì HỦY BỎ câu trả lời của bot ngay lập tức!
                            paused_now, _ = is_bot_paused(sender_id)
                            if paused_now and res.get("handover"):
                                await send_text_message(sender_id, reply_text)
                                continue
                            if paused_now:
                                logger.info(f"[Handover] Admin intervened during generation for {sender_id}. Suppressing bot reply!")
                                continue

                            # Gửi câu trả lời văn bản đầu tiên
                            if reply_text:
                                # Nếu là câu thông báo bận/lỗi hệ thống, áp dụng rate-limit để không spam khách
                                if "hệ thống đang bận" in reply_text.lower():
                                    if not should_suppress_error(sender_id):
                                        await send_text_message(sender_id, reply_text)
                                    else:
                                        logger.warning(f"[Webhook] Suppressed repeated busy error message for {sender_id}.")
                                else:
                                    await send_like_human(sender_id, reply_text, started,
                                                          quick_replies=None if follow_up_text else quick_replies)

                            # Gửi ảnh đính kèm dạng ảnh gốc (Native Photo Attachment):
                            # - Cho phép khách chạm vào là phóng to / zoom xem chi tiết từng mã số và form áo.
                            # - Không bị khung template xén ảnh, không có hộp xám thừa.
                            # - Dùng cờ notification_type="SILENT_PUSH" để toàn bộ ảnh gửi âm thầm, KHÔNG phát chuông ting ting!
                            for img in suggested_images:
                                paused_during_img, _ = is_bot_paused(sender_id)
                                if paused_during_img:
                                    logger.info(f"[Handover] Admin intervened. Suppressing image send for {sender_id}!")
                                    break
                                await send_image_once(sender_id, img)

                            if any(not str(img).endswith("bang_size.jpg") for img in suggested_images):
                                from app.services.customer_service import save_customer_profile
                                save_customer_profile(sender_id, has_sent_product_photos=True)

                            # Gửi tin nhắn câu hỏi tiếp theo sau ảnh (nếu có, ví dụ: sau khi gửi ảnh mẫu báo giá)
                            if follow_up_text:
                                paused_during_followup, _ = is_bot_paused(sender_id)
                                if not paused_during_followup:
                                    await asyncio.sleep(0.5 if settings.HUMAN_TYPING_DELAY > 0 else 0)
                                    await send_like_human(sender_id, follow_up_text, quick_replies=quick_replies)

                        except Exception as e:
                            logger.error(f"Error handling message for {sender_id}: {e}", exc_info=True)
                            if not should_suppress_error(sender_id):
                                await send_text_message(
                                    sender_id,
                                    "Dạ hệ thống đang bận chút, anh nhắn lại em sau ít phút nha!"
                                )
                            else:
                                logger.warning(f"[Webhook] Suppressed repeated exception error message for {sender_id}.")

        # Phần chậm của sự kiện quảng cáo (tra tên, gắn nhãn, báo Telegram) làm sau khi đã trả lời khách
        for _sid, _camp in _deferred_ads:
            await _ad_referral_extras(_sid, _camp)

        _persist_history()
