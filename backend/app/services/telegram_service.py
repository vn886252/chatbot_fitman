import os
import re
import html
import logging
import time
from typing import Optional, Dict, Any, List
import httpx
from app.config import settings
from app.services.order_service import get_daily_summary, get_period_summary

logger = logging.getLogger(__name__)

# Bàn phím nút bấm thường trực dưới màn hình chat Telegram (Reply Keyboard)
REPLY_KEYBOARD = {
    "keyboard": [
        [{"text": "📊 Doanh thu Hôm nay"}, {"text": "📅 Doanh thu 7 Ngày"}],
        [{"text": "🗓️ Doanh thu Tháng này"}, {"text": "👕 Quản lý Mẫu mới"}],
        [{"text": "📦 Tạo đơn thủ công"}, {"text": "❓ Hướng dẫn"}],
        [{"text": "⏸️ Tạm dừng Bot"}, {"text": "▶️ Bật lại Bot"}]
    ],
    "resize_keyboard": True,
    "persistent": True
}

# Cụm nút bấm đính kèm ngay dưới tin nhắn báo cáo (Inline Keyboard)
INLINE_KEYBOARD = {
    "inline_keyboard": [
        [
            {"text": "📊 Hôm nay", "callback_data": "report_today"},
            {"text": "📅 7 Ngày", "callback_data": "report_week"},
            {"text": "🗓️ Tháng này", "callback_data": "report_month"}
        ],
        [
            {"text": "🔄 Làm mới", "callback_data": "report_refresh"}
        ]
    ]
}


def _chat_button(customer_id: str) -> dict:
    """Nút mở đúng hộp thư: khách Instagram mở hộp thư Instagram, khách Messenger mở chat Fanpage."""
    try:
        from app.services.facebook_service import is_instagram
        if is_instagram(customer_id):
            return {"text": "📸 Mở chat Instagram", "url": "https://business.facebook.com/latest/inbox/instagram_direct"}
    except Exception:
        pass
    return {"text": "💬 Mở chat trên Fanpage",
            "url": f"https://business.facebook.com/latest/inbox/messenger?selected_item_id={customer_id}"}


async def send_telegram_message(
    text: str,
    parse_mode: str = "HTML",
    reply_markup: Optional[dict] = None,
    chat_id: Optional[str] = None
) -> bool:
    """Gửi tin nhắn qua Telegram Bot API tới shop owner (hỗ trợ kèm bàn phím nút bấm)."""
    target_chat_id = str(chat_id or settings.TELEGRAM_CHAT_ID)
    if not settings.TELEGRAM_BOT_TOKEN or not target_chat_id:
        logger.warning("Telegram Bot Token or Chat ID not configured. Skipping notification.")
        return False

    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": target_chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code == 200:
                logger.info(f"Telegram message sent successfully to {target_chat_id}.")
                return True
            elif res.status_code == 400 and "can't parse entities" in res.text.lower():
                # Lỗi định dạng HTML entity -> Fallback gửi text thô không parse_mode
                logger.warning(f"Telegram HTML parse error to {target_chat_id}, retrying as plain text...")
                plain_payload = {
                    "chat_id": target_chat_id,
                    "text": re.sub(r'<[^>]+>', '', text),
                    "disable_web_page_preview": True
                }
                if reply_markup:
                    plain_payload["reply_markup"] = reply_markup
                res_plain = await client.post(url, json=plain_payload)
                if res_plain.status_code == 200:
                    logger.info(f"Telegram plain text message sent successfully to {target_chat_id}.")
                    return True
                else:
                    logger.error(f"Telegram plain text fallback error {res_plain.status_code}: {res_plain.text}")
                    return False
            elif res.status_code == 403:
                logger.error(
                    f"[Telegram 403] Bot @Fitman_chatbot đang bị CHẶN bởi user chat_id={target_chat_id}! "
                    f"Chủ shop cần mở Telegram, vào bot @Fitman_chatbot (https://t.me/Fitman_chatbot) "
                    f"và bấm 'Start' (hoặc 'Khởi động lại') để cho phép bot gửi tin nhắn. Chi tiết: {res.text}"
                )
                return False
            else:
                logger.error(f"Telegram API error {res.status_code}: {res.text}")
                return False
    except Exception as e:
        logger.error(f"Exception sending Telegram message: {e}")
        return False


async def answer_callback_query(callback_query_id: str, text: Optional[str] = None) -> bool:
    """Xác nhận callback query để tắt trạng thái loading trên nút bấm Telegram."""
    if not settings.TELEGRAM_BOT_TOKEN:
        return False

    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/answerCallbackQuery"
    payload: Dict[str, Any] = {"callback_query_id": callback_query_id}
    if text:
        payload["text"] = text

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            res = await client.post(url, json=payload)
            return res.status_code == 200
    except Exception as e:
        logger.warning(f"Error answering callback query: {e}")
        return False


async def edit_telegram_message(
    message_id: int,
    text: str,
    parse_mode: str = "HTML",
    reply_markup: Optional[dict] = None,
    chat_id: Optional[str] = None
) -> bool:
    """
    Chỉnh sửa nội dung tin nhắn Telegram đã gửi (dùng khi bấm nút inline, tránh gửi lặp tin mới).
    """
    target_chat_id = str(chat_id or settings.TELEGRAM_CHAT_ID)
    if not settings.TELEGRAM_BOT_TOKEN or not target_chat_id or not message_id:
        return False

    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/editMessageText"
    payload: Dict[str, Any] = {
        "chat_id": target_chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": True
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code == 200:
                logger.info(f"Telegram message {message_id} edited successfully.")
                return True
            elif "message is not modified" in res.text.lower():
                # Nội dung giống hệt tin cũ (ví dụ bấm Làm mới nhưng chưa có đơn mới)
                logger.info(f"Telegram message {message_id} not modified (already latest).")
                return True
            elif res.status_code == 400 and "can't parse entities" in res.text.lower():
                plain_payload: Dict[str, Any] = {
                    "chat_id": target_chat_id,
                    "message_id": message_id,
                    "text": re.sub(r'<[^>]+>', '', text),
                    "disable_web_page_preview": True
                }
                if reply_markup:
                    plain_payload["reply_markup"] = reply_markup
                res_plain = await client.post(url, json=plain_payload)
                return res_plain.status_code == 200 or "message is not modified" in res_plain.text.lower()
            else:
                logger.warning(f"Telegram editMessageText error {res.status_code}: {res.text}")
                return False
    except Exception as e:
        logger.error(f"Exception editing Telegram message: {e}")
        return False


async def send_new_order_notification(order: Dict[str, Any]) -> bool:
    """
    Format và gửi thông báo đơn hàng mới tới Telegram kèm số thứ tự đơn trong ngày.
    """
    order_id = html.escape(str(order.get("id", "")))
    order_num = order.get("order_number_today", 1)
    ten_khach = html.escape(str(order.get("ten_khach_hang", "Khách hàng")))
    sdt = html.escape(str(order.get("so_dien_thoai", "")))
    dia_chi = html.escape(str(order.get("dia_chi", "")))
    so_luong = order.get("so_luong", 0)
    tong_tien = order.get("tong_tien", 0)
    created_at = html.escape(str(order.get("created_at", "")))
    is_updated = order.get("is_updated", False)

    formatted_tien = f"{tong_tien:,}".replace(",", ".")

    danh_sach = order.get("danh_sach_mon", [])
    if isinstance(danh_sach, str):
        danh_sach = [danh_sach]

    items_html = "\n".join([f"  • {html.escape(str(m))}" for m in danh_sach])

    freeship_text = " (Freeship)" if so_luong >= 2 else " (+30k ship)"

    # Xử lý tiêu đề và lời kết
    if is_updated:
        title = f"🔄 <b>ĐƠN HÀNG ĐÃ ĐƯỢC CẬP NHẬT (ĐƠN #{order_num} TRONG NGÀY)</b> 🔄"
        footer = f"<i>Chatbot đã cập nhật lại chi tiết món và tổng tiền cho đơn #{order_num}!</i> 💪"
    else:
        title = f"🔥 <b>ĐƠN HÀNG MỚI (ĐƠN #{order_num} TRONG NGÀY)</b> 🔥"
        footer = f"<i>Chatbot đã ghi nhận đơn #{order_num} trong ngày và lưu hệ thống!</i> 💪"

    # Xử lý phần hiển thị khách hàng: xóa 'Khách hàng: Khách hàng', thay bằng định danh SĐT
    if not ten_khach or ten_khach.strip() == "" or ten_khach == "Khách hàng":
        customer_info = f"👤 <b>Khách hàng:</b> <code>{sdt}</code>"
    else:
        customer_info = f"👤 <b>Khách hàng:</b> {ten_khach} (<code>{sdt}</code>)"

    ad_src = order.get("ad_source")
    ad_line = ""
    if ad_src and isinstance(ad_src, dict):
        camp = html.escape(str(ad_src.get("campaign") or "Facebook Ads"))
        p_id = html.escape(str(ad_src.get("post_id") or ""))
        p_str = f" - Bài viết: <code>{p_id}</code>" if p_id else ""
        ad_name = html.escape(str(ad_src.get("ad_name") or ""))
        ad_name_str = f" - QC: {ad_name}" if ad_name else ""
        kenh = "Website" if ad_src.get("channel") == "website" else "Messenger"
        ad_line = f"\n🎯 <b>Nguồn đơn:</b> Quảng cáo Facebook → {kenh} (<b>{camp}</b>{ad_name_str}{p_str})"

    _note = str(order.get("ghi_chu") or "").strip()
    note_line = f"\n📝 <b>Ghi chú:</b> {html.escape(_note)}" if _note else ""

    msg = f"""{title}
🔖 <b>Mã đơn:</b> <code>{order_id}</code>

{customer_info}{ad_line}
📍 <b>Địa chỉ:</b> {dia_chi}{note_line}
📦 <b>Số lượng:</b> {so_luong} món
📋 <b>Chi tiết món:</b>
{items_html}

💰 <b>Tổng tiền:</b> <b>{formatted_tien}đ</b>{freeship_text}
⏰ <b>Thời gian:</b> {created_at}

{footer}"""

    order_sid = str(order.get("sender_id") or "").strip()
    order_keyboard = {
        "inline_keyboard": [
            [
                _chat_button(order_sid)
            ]
        ]
    } if order_sid else None

    sent = await send_telegram_message(msg, reply_markup=order_keyboard)
    try:
        from app.services.pancake_pos_service import schedule_new_order
        schedule_new_order(order)
    except Exception as e:
        logger.warning(f"[Pancake] Không xếp lịch xem trước đơn: {type(e).__name__}")
    return sent


def _vnd(n: int) -> str:
    return f"{int(n or 0):,}".replace(",", ".")


async def meta_orders_block(since: str, until: str) -> tuple:
    """Khối "Meta ghi nhận" cho báo cáo: số đơn anh tạo trong hộp thư Meta (khách từ quảng cáo) + tiền quảng cáo.
    Trả về (html, số đơn Meta hoặc None nếu không đọc được). Kyle 05/12: "hôm nay có 3-4 đơn sao báo cáo 22h vẫn báo 0 đơn"
    (báo cáo cũ chỉ đếm orders.json: đơn chốt tay không có trong đó, và file bị xoá mỗi lần cập nhật bot)."""
    try:
        from app.services import meta_ads_service
        if not meta_ads_service.is_configured():
            return ("⚠️ <i>Chưa đọc được số đơn Meta: trên Render chưa đặt FB_AD_ACCOUNT_ID và FB_ADS_ACCESS_TOKEN.</i>", None)
        m = await meta_ads_service.fetch_period_purchases(since, until)
    except Exception as e:
        logger.warning(f"Could not read Meta purchases for report: {e}")
        return (f"⚠️ <i>Chưa đọc được số đơn Meta ({html.escape(str(e))[:120]}).</i>", None)
    n, val, spend = m.get("meta_purchases", 0), m.get("meta_purchase_value", 0), m.get("spend", 0)
    lines = ["🎯 <b>META GHI NHẬN</b> (đơn anh tạo trong hộp thư, khách từ quảng cáo):",
             f"• <b>Đơn:</b> <b>{n}</b> đơn" + (f" – <b>{_vnd(val)}đ</b>" if val else "")]
    if spend:
        lines.append(f"• <b>Tiền quảng cáo:</b> {_vnd(spend)}đ" + (f" ({m.get('messages', 0)} tin nhắn)" if m.get("messages") else ""))
        if n:
            lines.append(f"• <b>Chi phí / đơn:</b> <b>{_vnd(spend // n)}đ</b>")
    return ("\n".join(lines), n)


async def send_daily_revenue_report(target_date: Optional[str] = None) -> bool:
    """
    Format và gửi báo cáo tổng kết doanh thu ngày tới Telegram lúc 22:00.
    Số đơn chính lấy theo Meta (đơn anh tạo trong hộp thư); đơn bot tự lên (orders.json) ghi riêng bên dưới.
    """
    summary = get_daily_summary(target_date)
    meta_html, meta_n = await meta_orders_block(summary.get("date", ""), summary.get("date", ""))
    bot_note = ("<i>(Đơn bot tự lên lưu trên server: đơn chốt tay không nằm ở đây, và danh sách bị xoá mỗi lần cập nhật bot.)</i>")
    date_str = summary.get("date", "")
    total_orders = summary.get("total_orders", 0)
    total_items = summary.get("total_items", 0)
    total_revenue = summary.get("total_revenue", 0)
    orders = summary.get("orders", [])

    formatted_rev = f"{total_revenue:,}".replace(",", ".")

    if total_orders == 0:
        tail = ("<i>Hôm nay chưa ghi nhận đơn nào. Chúc shop ngày mai bội thu đơn! 🔥</i>" if not meta_n
                else "💪 <i>FITMAN chúc shop ngày mai bội thu đơn!</i> 🔥")
        msg = f"""📊 <b>BÁO CÁO DOANH THU NGÀY {date_str} (LÚC 22:00)</b>

{meta_html}

🤖 <b>Đơn bot tự lên:</b> 0 đơn
{bot_note}

{tail}"""
        return await send_telegram_message(msg)

    orders_detail = []
    for idx, o in enumerate(orders, 1):
        t_tien = f"{o.get('tong_tien', 0):,}".replace(",", ".")
        khach = html.escape(str(o.get('ten_khach_hang', 'Khách hàng')))
        sdt = html.escape(str(o.get('so_dien_thoai', '')))
        sl = o.get('so_luong', 0)
        ad_src = o.get("ad_source")
        ad_tag = ""
        if ad_src and isinstance(ad_src, dict):
            p_id = ad_src.get("post_id") or ad_src.get("ad_id") or ""
            ad_tag = f" 🎯 <i>[Ads: {p_id}]</i>" if p_id else " 🎯 <i>[Ads]</i>"

        if not khach or khach.strip() == "" or khach == "Khách hàng":
            orders_detail.append(f"{idx}. <b>Đơn #{idx}</b> (<code>{sdt}</code>): {sl} món - <b>{t_tien}đ</b>{ad_tag}")
        else:
            orders_detail.append(f"{idx}. <b>Đơn #{idx}</b> ({khach} - <code>{sdt}</code>): {sl} món - <b>{t_tien}đ</b>{ad_tag}")

    detail_str = "\n".join(orders_detail)

    ad_section = ""
    try:
        from app.services.ad_service import calculate_ad_performance
        perf = calculate_ad_performance(orders, date_str, date_str)
        if perf.get("ad_orders_count", 0) > 0 or perf.get("ad_spend", 0) > 0:
            spend_fmt = f"{perf['ad_spend']:,}".replace(",", ".")
            cpa_fmt = f"{perf['cpa']:,}".replace(",", ".")
            ad_rev_fmt = f"{perf['ad_revenue']:,}".replace(",", ".")
            ad_lines = [
                f"🎯 <b>HIỆU QUẢ QUẢNG CÁO FACEBOOK:</b>",
                f"• <b>Đơn từ Ads:</b> <b>{perf['ad_orders_count']}/{total_orders}</b> đơn (Doanh thu: {ad_rev_fmt}đ)"
            ]
            if perf["ad_spend"] > 0:
                ad_lines.append(f"• <b>Tiền Ads đã chi:</b> {spend_fmt}đ")
                ad_lines.append(f"• <b>Chi phí / đơn (CPA):</b> <b>{cpa_fmt}đ/đơn</b>")
                ad_lines.append(f"• <b>Chỉ số ROAS:</b> <b>{perf['roas']}x</b>")
            else:
                ad_lines.append("• <i>(Chưa nhập tiền ads: gõ <code>/ads [số tiền]</code> để tính CPA & ROAS)</i>")

            if perf.get("post_breakdown"):
                ad_lines.append("• <b>Chi tiết theo bài viết:</b>")
                for pid, pdata in perf["post_breakdown"].items():
                    p_rev = f"{pdata.get('revenue', 0):,}".replace(",", ".")
                    p_camp = pdata.get('campaign', 'Facebook Ads')
                    ad_lines.append(f"  - Post <code>{pid}</code> ({p_camp}): {pdata.get('orders', 0)} đơn - {p_rev}đ")
            ad_section = "\n" + "\n".join(ad_lines) + "\n"
    except Exception as e:
        logger.warning(f"Error computing ad metrics for daily report: {e}")

    msg = f"""📊 <b>TỔNG KẾT DOANH THU NGÀY {date_str} (LÚC 22:00)</b> 📊

{meta_html}

🤖 <b>Đơn bot tự lên:</b> <b>{total_orders}</b> đơn, <b>{total_items}</b> món, <b>{formatted_rev}đ</b>
{bot_note}
{ad_section}
📋 <b>Đơn bot tự lên hôm nay:</b>
{detail_str}

💪 <i>FITMAN chúc shop ngày mai bội thu đơn!</i> 🔥"""

    return await send_telegram_message(msg)


async def send_telegram_photo(
    photo_url: str,
    caption: str = "",
    parse_mode: str = "HTML",
    reply_markup: Optional[dict] = None,
    chat_id: Optional[str] = None
) -> bool:
    """Gửi ảnh qua Telegram Bot API (hỗ trợ URL ảnh đính kèm)."""
    target_chat_id = str(chat_id or settings.TELEGRAM_CHAT_ID)
    if not settings.TELEGRAM_BOT_TOKEN or not target_chat_id:
        logger.warning("Telegram Bot Token or Chat ID not configured. Skipping photo.")
        return False

    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendPhoto"
    payload: Dict[str, Any] = {
        "chat_id": target_chat_id,
        "photo": photo_url,
    }
    if caption:
        payload["caption"] = caption[:1024]
        payload["parse_mode"] = parse_mode
    if reply_markup:
        payload["reply_markup"] = reply_markup

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            res = await client.post(url, json=payload)
            if res.status_code == 200:
                logger.info("Telegram photo sent successfully.")
                return True
            else:
                logger.warning(f"Telegram sendPhoto failed ({res.status_code}): {res.text}")
                return False
    except Exception as e:
        logger.warning(f"Exception sending Telegram photo: {e}")
        return False


async def send_telegram_photo_file(
    file_path: str,
    caption: str = "",
    parse_mode: str = "HTML",
    chat_id: Optional[str] = None
) -> bool:
    """Gửi ảnh từ file trên máy chủ lên Telegram (upload trực tiếp, không cần URL công khai)."""
    target_chat_id = str(chat_id or settings.TELEGRAM_CHAT_ID)
    if not settings.TELEGRAM_BOT_TOKEN or not target_chat_id:
        return False
    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/sendPhoto"
    data: Dict[str, Any] = {"chat_id": target_chat_id}
    if caption:
        data["caption"] = caption[:1024]
        data["parse_mode"] = parse_mode
    try:
        with open(file_path, "rb") as f:
            files = {"photo": (os.path.basename(file_path), f.read())}
        async with httpx.AsyncClient(timeout=30.0) as client:
            res = await client.post(url, data=data, files=files)
            if res.status_code == 200:
                return True
            logger.warning(f"Telegram sendPhoto (file) failed ({res.status_code}): {res.text}")
            return False
    except Exception as e:
        logger.warning(f"Exception sending Telegram photo file: {e}")
        return False


async def send_handover_alert(
    customer_id: str,
    customer_name: str,
    event_type: str,
    user_text: str = "",
    image_url: Optional[str] = None,
    extra_image_urls: Optional[List[str]] = None,
) -> bool:
    """
    Gửi thông báo Telegram khi có sự kiện chuyển giao hoặc người thật can thiệp chat / khách gửi ảnh.
    Khách gửi nhiều ảnh: gửi đủ ảnh (trước đây chỉ ảnh đầu, chat thật 22/12 khách đặt 2 mẫu bằng 2 ảnh).
    """
    c_name = html.escape(str(customer_name or "Khách hàng"))
    c_id = html.escape(str(customer_id or ""))
    u_text = html.escape(str(user_text or ""))

    timeout_h = getattr(settings, "HANDOVER_TIMEOUT_HOURS", 2)

    # Đọc thêm thông tin định danh từ hồ sơ khách hàng (nếu có)
    extra_details = []
    try:
        from app.services.customer_service import get_customer_profile
        prof = get_customer_profile(customer_id) or {}
        if (not customer_name or customer_name == "Khách hàng") and prof.get("ten_khach_hang"):
            c_name = html.escape(str(prof["ten_khach_hang"]))
        if prof.get("so_dien_thoai"):
            extra_details.append(f"📞 <b>SĐT:</b> <code>{html.escape(str(prof['so_dien_thoai']))}</code>")
        body_info = []
        if prof.get("chieu_cao"):
            body_info.append(f"{prof['chieu_cao']}cm")
        if prof.get("can_nang"):
            body_info.append(f"{prof['can_nang']}kg")
        if prof.get("size_ao"):
            body_info.append(f"Size {prof['size_ao']}")
        if body_info:
            extra_details.append(f"📏 <b>Số đo / Size:</b> {', '.join(body_info)}")
        if prof.get("ad_campaign_name") or prof.get("ad_post_id"):
            ad_camp = prof.get("ad_campaign_name") or "Quảng cáo Facebook"
            ad_post = prof.get("ad_post_id") or ""
            p_str = f" (Post: <code>{ad_post}</code>)" if ad_post else ""
            extra_details.append(f"🎯 <b>Nguồn Ads:</b> {html.escape(ad_camp)}{p_str}")
    except Exception:
        pass

    extra_info_block = ("\n" + "\n".join(extra_details)) if extra_details else ""

    if event_type == "customer_requested":
        msg = f"""🔔 <b>YÊU CẦU GẶP NGƯỜI THẬT!</b>
👤 <b>Khách hàng:</b> {c_name}
🆔 <b>ID:</b> <code>{c_id}</code>
💬 <b>Tin nhắn của khách:</b> <i>"{u_text}"</i>{extra_info_block}

⚠️ <i>Bot đã tạm dừng tự động với khách này trong {timeout_h} giờ. Bạn bấm <b>💬 Mở chat trên Fanpage</b> bên dưới để vào tư vấn nhé!</i>"""

    elif event_type == "human_chatting":
        msg = f"""👤 <b>NHÂN VIÊN ĐANG CHAT VỚI KHÁCH</b>
👤 <b>Khách hàng:</b> {c_name}
🆔 <b>ID:</b> <code>{c_id}</code>
💬 <b>Nội dung vừa gửi:</b> <i>"{u_text}"</i>{extra_info_block}

⏸️ <i>Bot đã tạm dừng tự động với khách này trong {timeout_h} giờ.</i>"""

    elif event_type == "auto_resumed":
        msg = f"""▶️ <b>BOT ĐÃ TỰ ĐỘNG BẬT LẠI VỚI KHÁCH</b>
👤 <b>Khách hàng:</b> {c_name}
🆔 <b>ID:</b> <code>{c_id}</code>

ℹ️ <i>Đã quá {timeout_h} giờ không có người thật chat. Bot đã tự động hoạt động trở lại!</i>"""

    elif event_type == "customer_sent_image":
        u_info = f'\n💬 <b>Lời nhắn của khách:</b> <i>"{u_text}"</i>' if u_text and u_text not in ["[Đã gửi ảnh]", "[Đã gửi ảnh mẫu]"] else ""
        msg = f"""📸 <b>KHÁCH HÀNG VỪA GỬI ẢNH MẪU!</b>
👤 <b>Khách hàng:</b> {c_name}
🆔 <b>ID:</b> <code>{c_id}</code>{u_info}{extra_info_block}

💡 <i>Khách vừa gửi ảnh mẫu qua Messenger. Bấm <b>💬 Mở chat trên Fanpage</b> bên dưới để mở ngay cuộc trò chuyện này trên Meta Business Suite nhé!</i>"""

    elif event_type == "bot_unsure":
        msg = f"""❓ <b>KHÁCH HỎI CÂU BOT KHÔNG CÓ CÂU TRẢ LỜI</b>
👤 <b>Khách hàng:</b> {c_name}
🆔 <b>ID:</b> <code>{c_id}</code>
💬 <b>Khách hỏi:</b> <i>"{u_text}"</i>{extra_info_block}

💡 <i>Bot đã nhắn khách "em hỏi lại chủ shop". Anh vào trả lời giúp, bot sẽ tự dừng với khách này.</i>"""

    else:
        msg = f"🔔 <b>THÔNG BÁO TỪ KHÁCH HÀNG</b>\n👤 <b>{c_name}</b> (<code>{c_id}</code>): {u_text}{extra_info_block}"

    handover_keyboard = {
        "inline_keyboard": [
            [
                _chat_button(customer_id)
            ],
            [
                {"text": "⏸️ Tắt bot khách này", "callback_data": f"pause_user_{customer_id}"},
                {"text": "▶️ Bật lại bot", "callback_data": f"resume_user_{customer_id}"}
            ],
            [
                {"text": "📦 Tạo đơn khách này", "callback_data": f"create_order_{customer_id}"}
            ]
        ]
    } if customer_id else None

    # Nếu có ảnh đính kèm, thử gửi ảnh trực tiếp vào Telegram trước
    if image_url and event_type == "customer_sent_image":
        photo_sent = await send_telegram_photo(image_url, caption=msg, reply_markup=handover_keyboard)
        extra = [u for u in (extra_image_urls or []) if u]
        for i, url in enumerate(extra, 2):
            try:
                await send_telegram_photo(url, caption=f"🖼️ Ảnh {i}/{len(extra) + 1} của {c_name}")
            except Exception as e:
                logger.warning(f"[Telegram] Gửi ảnh {i} của khách lỗi: {type(e).__name__}")
        if photo_sent:
            return True

    return await send_telegram_message(msg, reply_markup=handover_keyboard)


async def send_stale_cart_alert(customer_id: str, customer_name: str, profile: Dict[str, Any], items: List[str],
                                missing: List[str], minutes: int) -> bool:
    """Khách đã chọn mẫu mà im lặng, chưa để lại SĐT / địa chỉ: báo chủ shop vào nhắn chốt (chat thật 04/12)."""
    c_name = html.escape(str(customer_name or profile.get("ten_khach_hang") or "Khách hàng"))
    c_id = html.escape(str(customer_id or ""))
    ten = {"áo B1": "áo B1 (bóng rổ đen)", "áo B2": "áo B2 (bóng rổ trắng)"}
    items_txt = html.escape(", ".join(ten.get(x, x) for x in items))
    size = profile.get("size_ao")
    so_do = []
    try:
        h = float(profile.get("chieu_cao") or 0)
    except (TypeError, ValueError):
        h = 0
    if 1.3 <= h < 2.3:
        so_do.append(f"1m{int(round((h - 1) * 100)):02d}")
    if profile.get("can_nang"):
        so_do.append(f"{float(profile['can_nang']):g}kg")
    size_line = f"\n📏 <b>Size:</b> {html.escape(str(size))}" if size else ""
    if so_do:
        size_line += f" ({html.escape(' '.join(so_do))})" if size else f"\n📏 <b>Số đo:</b> {html.escape(' '.join(so_do))}"
    gio = profile.get("gio_hang") or {}
    have = []
    if gio.get("sdt"):
        have.append(f"📞 <b>SĐT:</b> <code>{html.escape(str(gio['sdt']))}</code>")
    if gio.get("dia_chi"):
        have.append(f"🏠 <b>Địa chỉ:</b> {html.escape(str(gio['dia_chi']))}")
    have_block = ("\n" + "\n".join(have)) if have else ""
    last = html.escape(str(profile.get("last_msg_text") or ""))
    last_line = f'\n💬 <b>Tin cuối của khách:</b> <i>"{last}"</i>' if last else ""
    msg = f"""🛒 <b>KHÁCH ĐÃ CHỌN MẪU NHƯNG CHƯA CHỐT ĐƠN</b>
👤 <b>Khách hàng:</b> {c_name}
🆔 <b>ID:</b> <code>{c_id}</code>
👕 <b>Đã chọn:</b> {items_txt}{size_line}{have_block}
❗ <b>Còn thiếu:</b> {html.escape(" và ".join(missing) or "xác nhận đơn")}
⏱️ Khách im lặng {int(minutes)} phút.{last_line}

💡 <i>Anh vào nhắn xin {html.escape(" và ".join(missing) or "xác nhận")} để chốt đơn giúp em nha. Anh nhắn thì bot tự dừng với khách này.</i>"""
    keyboard = {
        "inline_keyboard": [
            [_chat_button(customer_id)],
            [{"text": "📦 Tạo đơn khách này", "callback_data": f"create_order_{customer_id}"}],
        ]
    } if customer_id else None
    return await send_telegram_message(msg, reply_markup=keyboard)


async def send_ad_referral_alert(
    customer_id: str,
    customer_name: str,
    campaign_name: str,
    ad_id: str = "",
    ad_ref: str = "",
    model_codes: Optional[List[str]] = None,
    ad_title: str = "",
    photo_url: Optional[str] = None,
    post_id: str = "",
    ad_name: str = "",
    adset_name: str = "",
    meta_campaign_name: str = "",
) -> bool:
    """
    Gửi thông báo Telegram khi có khách hàng mới bấm vào từ bài quảng cáo Facebook.
    """
    c_name = html.escape(str(customer_name or "Khách hàng"))
    c_id = html.escape(str(customer_id or ""))
    camp = html.escape(str(campaign_name or "Quảng cáo Fitman"))
    ref_txt = html.escape(str(ad_ref or "Không có"))
    aid_txt = html.escape(str(ad_id or "Không có"))
    pid_txt = html.escape(str(post_id or ""))
    models_txt = html.escape(', '.join(model_codes)) if model_codes else "Mẫu mới"

    post_line = f"\n📝 <b>Post ID bài viết:</b> <code>{pid_txt}</code>" if pid_txt else ""
    if meta_campaign_name:
        camp = html.escape(meta_campaign_name)
    if ad_name or adset_name:
        post_line += (f"\n🎬 <b>Quảng cáo:</b> <b>{html.escape(ad_name or '?')}</b>"
                      f"\n👥 <b>Nhóm quảng cáo:</b> {html.escape(adset_name or '?')}")

    msg = f"""🎯 <b>KHÁCH HÀNG VÀO TỪ QUẢNG CÁO FACEBOOK!</b>
👤 <b>Khách hàng:</b> {c_name}
🆔 <b>ID:</b> <code>{c_id}</code>
📢 <b>Chiến dịch:</b> <b>{camp}</b>{post_line}
🏷️ <b>Mã Ref:</b> <code>{ref_txt}</code>
🆔 <b>Ad ID:</b> <code>{aid_txt}</code>
🖼️ <b>Mẫu gửi cho khách:</b> <b>{models_txt}</b>

💡 <i>Bot đã tự động gửi ảnh mẫu quảng cáo và mời khách chọn size/chốt đơn!</i>"""

    ad_keyboard = {
        "inline_keyboard": [
            [
                _chat_button(customer_id)
            ],
            [
                {"text": "⏸️ Tắt bot khách này", "callback_data": f"pause_user_{customer_id}"},
                {"text": "📦 Tạo đơn", "callback_data": f"create_order_{customer_id}"}
            ]
        ]
    } if customer_id else None

    if photo_url and str(photo_url).startswith("http"):
        try:
            photo_sent = await send_telegram_photo(photo_url, caption=msg, reply_markup=ad_keyboard)
            if photo_sent:
                return True
        except Exception:
            pass

    return await send_telegram_message(msg, reply_markup=ad_keyboard)


def format_period_report(summary: dict) -> str:
    """Format báo cáo doanh thu theo khoảng thời gian thành HTML đẹp mắt cho Telegram."""
    period_type = summary.get("period_type", "today")
    start_date = summary.get("start_date", "")
    end_date = summary.get("end_date", "")
    total_orders = summary.get("total_orders", 0)
    total_items = summary.get("total_items", 0)
    total_revenue = summary.get("total_revenue", 0)
    rev_formatted = f"{total_revenue:,}".replace(",", ".")
    orders = summary.get("orders", [])
    daily_breakdown = summary.get("daily_breakdown", {})

    ad_section = ""
    try:
        from app.services.ad_service import calculate_ad_performance
        perf = calculate_ad_performance(orders, start_date, end_date)
        if perf.get("ad_orders_count", 0) > 0 or perf.get("ad_spend", 0) > 0:
            spend_fmt = f"{perf['ad_spend']:,}".replace(",", ".")
            cpa_fmt = f"{perf['cpa']:,}".replace(",", ".")
            ad_rev_fmt = f"{perf['ad_revenue']:,}".replace(",", ".")
            ad_lines = [
                f"\n🎯 <b>HIỆU QUẢ QUẢNG CÁO FACEBOOK:</b>",
                f"• <b>Đơn từ Ads:</b> <b>{perf['ad_orders_count']}/{total_orders}</b> đơn (Doanh thu: {ad_rev_fmt}đ)"
            ]
            if perf["ad_spend"] > 0:
                ad_lines.append(f"• <b>Tiền Ads đã chi:</b> {spend_fmt}đ")
                ad_lines.append(f"• <b>Chi phí / đơn (CPA):</b> <b>{cpa_fmt}đ/đơn</b>")
                ad_lines.append(f"• <b>Chỉ số ROAS:</b> <b>{perf['roas']}x</b>")
            else:
                ad_lines.append("• <i>(Chưa nhập tiền ads: gõ <code>/ads [số tiền]</code> để tính CPA & ROAS)</i>")

            if perf.get("post_breakdown"):
                ad_lines.append("• <b>Chi tiết theo bài viết:</b>")
                for pid, pdata in perf["post_breakdown"].items():
                    p_rev = f"{pdata.get('revenue', 0):,}".replace(",", ".")
                    p_camp = pdata.get('campaign', 'Facebook Ads')
                    ad_lines.append(f"  - Post <code>{pid}</code> ({p_camp}): {pdata.get('orders', 0)} đơn - {p_rev}đ")
            ad_section = "\n" + "\n".join(ad_lines) + "\n"
    except Exception as e:
        logger.warning(f"Error computing ad metrics for period report: {e}")

    if period_type == "today":
        title = f"📊 <b>BÁO CÁO DOANH THU HÔM NAY ({end_date})</b>"
        body = f"""🛒 <b>Tổng đơn hôm nay:</b> <b>{total_orders}</b> đơn
👕 <b>Tổng sản phẩm:</b> <b>{total_items}</b> món
💰 <b>Tổng doanh thu:</b> <b>{rev_formatted}đ</b>
{ad_section}"""
        if orders:
            body += "\n📋 <b>Chi tiết đơn hàng hôm nay:</b>\n"
            for idx, o in enumerate(orders, 1):
                khach = html.escape(str(o.get("ten_khach_hang", "Khách hàng")))
                sdt = html.escape(str(o.get("so_dien_thoai", "")))
                sl = o.get("so_luong", 0)
                tien = f"{o.get('tong_tien', 0):,}".replace(",", ".")
                ad_src = o.get("ad_source")
                ad_tag = ""
                if ad_src and isinstance(ad_src, dict):
                    p_id = ad_src.get("post_id") or ad_src.get("ad_id") or ""
                    ad_tag = f" 🎯 <i>[Ads: {p_id}]</i>" if p_id else " 🎯 <i>[Ads]</i>"

                if not khach or khach.strip() == "" or khach == "Khách hàng":
                    body += f"{idx}. <b>Đơn #{idx}</b> (<code>{sdt}</code>): {sl} món - <b>{tien}đ</b>{ad_tag}\n"
                else:
                    body += f"{idx}. <b>Đơn #{idx}</b> ({khach} - <code>{sdt}</code>): {sl} món - <b>{tien}đ</b>{ad_tag}\n"
        else:
            body += "\n<i>Hôm nay bot chưa tự lên đơn nào.</i>"

        return f"{title}\n\n{body}"

    elif period_type == "week":
        title = f"📅 <b>TỔNG KẾT DOANH THU 7 NGÀY QUA</b>\n<i>({start_date} đến {end_date})</i>"
        body = f"""🛒 <b>Tổng số đơn:</b> <b>{total_orders}</b> đơn
👕 <b>Tổng sản phẩm:</b> <b>{total_items}</b> món
💰 <b>Tổng doanh thu:</b> <b>{rev_formatted}đ</b>
{ad_section}"""
        if daily_breakdown:
            body += "\n📆 <b>Thống kê theo từng ngày:</b>\n"
            for d, data in daily_breakdown.items():
                d_rev = f"{data.get('revenue', 0):,}".replace(",", ".")
                body += f"  • <b>{d}</b>: {data.get('orders', 0)} đơn ({data.get('items', 0)} món) - <b>{d_rev}đ</b>\n"
        else:
            body += "\n<i>Trong 7 ngày qua chưa ghi nhận đơn hàng nào.</i>"

        return f"{title}\n\n{body}"

    elif period_type == "month":
        title = f"🗓️ <b>TỔNG KẾT DOANH THU THÁNG NÀY</b>\n<i>({start_date} đến {end_date})</i>"
        body = f"""🛒 <b>Tổng số đơn:</b> <b>{total_orders}</b> đơn
👕 <b>Tổng sản phẩm:</b> <b>{total_items}</b> món
💰 <b>Tổng doanh thu:</b> <b>{rev_formatted}đ</b>
{ad_section}"""
        if daily_breakdown:
            body += "\n📆 <b>Thống kê các ngày có đơn:</b>\n"
            for d, data in daily_breakdown.items():
                d_rev = f"{data.get('revenue', 0):,}".replace(",", ".")
                body += f"  • <b>{d}</b>: {data.get('orders', 0)} đơn ({data.get('items', 0)} món) - <b>{d_rev}đ</b>\n"
        else:
            body += "\n<i>Tháng này chưa ghi nhận đơn hàng nào.</i>"

        return f"{title}\n\n{body}"

    return f"📊 <b>DOANH THU:</b> {rev_formatted}đ ({total_orders} đơn)"


async def send_period_report(chat_id: Optional[str] = None, period_type: str = "today", message_id: Optional[int] = None) -> bool:
    """
    Gửi hoặc chỉnh sửa báo cáo doanh thu theo mốc thời gian kèm cụm nút bấm Inline.
    Nếu có message_id (từ callback query), sửa trực tiếp tin nhắn cũ thay vì gửi tin mới.
    """
    target_chat_id = str(chat_id or settings.TELEGRAM_CHAT_ID)
    summary = get_period_summary(period_type)
    msg = format_period_report(summary)
    if summary.get("start_date") and summary.get("end_date"):
        # Đơn chốt tay không nằm trong orders.json (bị xoá mỗi lần cập nhật bot): kèm số đơn Meta ghi nhận
        meta_html, _ = await meta_orders_block(summary["start_date"], summary["end_date"])
        msg = f"{msg}\n\n{meta_html}\n<i>(Số đơn ở trên là đơn bot tự lên lưu trên server.)</i>"
    if message_id:
        edited = await edit_telegram_message(message_id, msg, reply_markup=INLINE_KEYBOARD, chat_id=target_chat_id)
        if edited:
            return True
    return await send_telegram_message(msg, reply_markup=INLINE_KEYBOARD, chat_id=target_chat_id)


async def send_telegram_menu(chat_id: Optional[str] = None) -> bool:
    """Gửi tin nhắn chào mừng kèm bàn phím Reply Keyboard thường trực."""
    target_chat_id = str(chat_id or settings.TELEGRAM_CHAT_ID)
    welcome_msg = """👋 <b>BẢNG ĐIỀU KHIỂN FITMAN CHATBOT</b> 🏋️‍♂️

Bạn có thể bấm các nút menu bên dưới màn hình hoặc gõ lệnh trực tiếp:
• <b>📊 Doanh thu Hôm nay</b> (hoặc gõ <code>hôm nay</code>, <code>/today</code>)
• <b>📅 Doanh thu 7 Ngày</b> (hoặc gõ <code>1 tuần</code>, <code>/week</code>)
• <b>🗓️ Doanh thu Tháng này</b> (hoặc gõ <code>tháng này</code>, <code>/month</code>)
• <b>👕 Quản lý Mẫu mới</b> (hoặc gõ <code>mẫu mới</code>, <code>/newmodel</code>)
• <b>⏸️ Tạm dừng Bot</b> (hoặc gõ <code>/pause</code>): Tắt bot trong 2h để bạn trực tiếp vào chat với khách
• <b>▶️ Bật lại Bot</b> (hoặc gõ <code>/resume</code>): Bật lại bot tự động tư vấn
• <b>📦 Lên đơn từ chat khách</b>: gõ <code>lên đơn [tên khách]</code> (ví dụ <code>lên đơn Nghiệp</code>), bot đọc chat
  Messenger lấy mẫu, size, SĐT, địa chỉ rồi gửi bản xem trước Pancake. Hoặc trả lời tin báo khách bằng <code>lên đơn</code>.

📸 <b>Thêm mẫu mới 2026:</b>
Gửi ảnh sản phẩm trực tiếp vào chat này kèm mã mẫu (ví dụ: <code>48</code> hoặc <code>48 Áo CBUM đen</code>)!

<i>Bấm nút bên dưới để sử dụng ngay!</i> 💪"""
    return await send_telegram_message(welcome_msg, reply_markup=REPLY_KEYBOARD, chat_id=target_chat_id)


async def send_model_management_info(chat_id: Optional[str] = None) -> bool:
    """Gửi danh sách mẫu mới đang hiển thị và hướng dẫn quản lý."""
    target_chat_id = str(chat_id or settings.TELEGRAM_CHAT_ID)
    from app.services.new_models_service import list_all_models
    info = list_all_models()
    new_m = info.get("new", [])
    old_m = info.get("old", [])
    total = info.get("total", 0)

    lines = [
        "👕 <b>DANH SÁCH MẪU MỚI (SLIDING WINDOW)</b>\n",
        f"📊 Tổng số mẫu trong hệ thống: <b>{total}</b>",
        f"🔥 Đang hiển thị khi khách hỏi 'mẫu mới': <b>{len(new_m)}/6 mẫu</b>\n"
    ]

    if new_m:
        lines.append("<b>Mẫu mới đang hiển thị (tối đa 6):</b>")
        for i, m in enumerate(new_m, 1):
            desc = f" ({html.escape(m['description'])})" if m.get("description") else ""
            lines.append(f"{i}. Mã: <code>{m['id']}</code>{desc}")
            lines.append(f"   🖼️ {m['image_url']}")
    else:
        lines.append("<i>Chưa có mẫu mới nào được thêm. Khi khách hỏi mẫu mới, bot sẽ gửi tất cả mẫu hiện có.</i>")

    if old_m:
        lines.append(f"\n📦 <b>Mẫu cũ (đã trượt khỏi cửa sổ 6 mẫu mới nhất):</b>")
        for m in old_m:
            lines.append(f"• Mã: <code>{m['id']}</code> ({m['image_url']})")

    lines.append("\n" + "—" * 20)
    lines.append("📸 <b>Cách thêm mẫu mới:</b>")
    lines.append("Gửi ảnh vào chat này kèm <b>mã mẫu bạn muốn đặt</b> vào ghi chú (caption).")
    lines.append("• <i>Chỉ đặt mã:</i> <code>48</code> hoặc <code>W8</code>, <code>Q8</code>")
    lines.append("• <i>Kèm mô tả:</i> <code>48 Áo CBUM 2026</code> hoặc <code>W8 Áo Wolves punk</code>")
    lines.append("\n❌ <b>Cách xóa mẫu:</b>")
    lines.append("Gửi lệnh: <code>/xoa_mau [mã]</code> (ví dụ: <code>/xoa_mau 48</code>).")

    text = "\n".join(lines)
    return await send_telegram_message(text, reply_markup=REPLY_KEYBOARD, chat_id=target_chat_id)


async def handle_manual_order_command(text: str, user_chat_id: str) -> bool:
    """
    Xử lý lệnh tạo đơn thủ công từ chủ shop trên Telegram:
    Cú pháp:
      /don [SĐT] [Tiền] [Món] [Địa chỉ]
      hoặc nhiều dòng:
      /don
      SĐT: 0901234567
      Tiền: 300k
      Món: 2 áo size L
      Địa chỉ: 123 Lê Lợi, Q1
    """
    from app.services.order_service import save_order
    from app.services.customer_service import _load_customers
    from app.services.handover_service import _global_state

    # Cắt bỏ tên lệnh ở đầu
    clean_text = re.sub(
        r'^(?:/don|/order|/chot|/taodon|tạo đơn thủ công|tao don thu cong|tạo đơn|tao don|chốt đơn|chot don)\b',
        '',
        text.strip(),
        flags=re.IGNORECASE
    ).strip()

    if not clean_text:
        help_text = (
            "📦 <b>HƯỚNG DẪN TẠO ĐƠN HÀNG THỦ CÔNG:</b>\n\n"
            "Khi bạn vào chat và chốt đơn cho khách trên Fanpage, chỉ cần gửi tin nhắn theo cú pháp:\n\n"
            "<code>/don [SĐT] [Tiền] [Món hàng] [Địa chỉ]</code>\n\n"
            "💡 <b>Ví dụ 1 dòng nhanh:</b>\n"
            "• <code>/don 0901234567 300k 2 áo size L 123 Lê Lợi, P. Bến Nghé, Q.1, HCM</code>\n"
            "• <code>/don 0988776655 400k 3 áo mẫu 45 46 size XL KĐT Ciputra Tây Hồ Hà Nội</code>\n\n"
            "Hoặc gửi dạng nhiều dòng:\n"
            "<code>/don\n"
            "SĐT: 0901234567\n"
            "Tiền: 300k\n"
            "Món: 2 áo mẫu 46 (size L)\n"
            "Địa chỉ: 123 Lê Lợi, Q1, HCM</code>\n\n"
            "🎯 <b>Hệ thống sẽ tự động:</b>\n"
            "1. Lưu đơn vào hệ thống.\n"
            "2. Dò tìm khách hàng trên Fanpage để <b>gắn đúng bài quảng cáo Facebook Ads</b> (tính ROAS chuẩn xác).\n"
            "3. Cộng doanh thu vào báo cáo hôm nay ngay lập tức! 💪"
        )
        return await send_telegram_message(help_text, chat_id=user_chat_id)

    # 1. Trích xuất SĐT (10-11 số)
    phone_match = re.search(r'\b(0\d{9,10})\b', clean_text)
    phone = phone_match.group(1) if phone_match else ""

    # 2. Trích xuất tiền
    money = 0
    k_match = re.search(r'\b(\d+)\s*[kK]\b', clean_text)
    dot_match = re.search(r'\b(\d{1,3}(?:\.\d{3})+)\s*(?:đ|vnd|k)?\b', clean_text, re.IGNORECASE)
    raw_num_match = re.search(r'\b(\d{5,7})\s*(?:đ|vnd)?\b', clean_text, re.IGNORECASE)

    if k_match:
        money = int(k_match.group(1)) * 1000
    elif dot_match:
        money = int(dot_match.group(1).replace(".", ""))
    elif raw_num_match:
        money = int(raw_num_match.group(1))

    if not phone or money < 100000:
        err_msg = (
            "⚠️ <b>THIẾU THÔNG TIN ĐƠN HÀNG!</b>\n\n"
            "Vui lòng cung cấp tối thiểu <b>Số điện thoại (10 số)</b> và <b>Số tiền (từ 100k)</b>.\n\n"
            "💡 <i>Ví dụ:</i> <code>/don 0901234567 300k 2 áo size L 123 Lê Lợi, Q1</code>"
        )
        return await send_telegram_message(err_msg, chat_id=user_chat_id)

    # 3. Phân tách Món và Địa chỉ
    items = ""
    address = ""
    customer_name = "Khách hàng"

    lines = clean_text.split("\n")
    if len(lines) > 1:
        for line in lines:
            l_str = line.strip()
            if re.match(r'^(?:tên|ten|khách|khach)\s*:', l_str, re.IGNORECASE):
                customer_name = re.sub(r'^(?:tên|ten|khách|khach)\s*:\s*', '', l_str, flags=re.IGNORECASE).strip()
            elif re.match(r'^(?:món|mon|sp|sản phẩm|san pham|hàng|hang)\s*:', l_str, re.IGNORECASE):
                items = re.sub(r'^(?:món|mon|sp|sản phẩm|san pham|hàng|hang)\s*:\s*', '', l_str, flags=re.IGNORECASE).strip()
            elif re.match(r'^(?:địa chỉ|dia chi|đc|dc|giao về|ship về)\s*:', l_str, re.IGNORECASE):
                address = re.sub(r'^(?:địa chỉ|dia chi|đc|dc|giao về|ship về)\s*:\s*', '', l_str, flags=re.IGNORECASE).strip()

    if not items or not address:
        rem_text = clean_text
        if phone:
            rem_text = re.sub(re.escape(phone), ' ', rem_text, count=1)
        if k_match:
            rem_text = re.sub(r'\b\d+\s*[kK]\b', ' ', rem_text, count=1)
        elif dot_match:
            rem_text = re.sub(r'\b\d{1,3}(?:\.\d{3})+\s*(?:đ|vnd|k)?\b', ' ', rem_text, count=1, flags=re.IGNORECASE)
        elif raw_num_match:
            rem_text = re.sub(r'\b\d{5,7}\s*(?:đ|vnd)?\b', ' ', rem_text, count=1, flags=re.IGNORECASE)

        rem_text = " ".join(rem_text.split()).strip()

        addr_match = re.search(r'(?:địa chỉ|dia chi|đc|dc|ship về|giao về|về)?\s*(\b\d+[\w/]*\s+[^,]+(?:,.*)?)$', rem_text, re.IGNORECASE)
        if addr_match:
            if not address:
                address = addr_match.group(1).strip()
            if not items:
                items = rem_text[:addr_match.start()].strip()
        else:
            if not items:
                items = rem_text
            if not address:
                address = "Địa chỉ nhận hàng (cập nhật sau)"

    if not items:
        items = "Quần áo thể thao Fitman"
    if not address:
        address = "Địa chỉ nhận hàng (cập nhật sau)"

    # 4. Tìm khách hàng tương ứng để gắn đúng nguồn Facebook Ads
    customers = _load_customers()
    sender_id = ""
    ad_source = None
    matching_profile = None

    for sid, prof in customers.items():
        p_clean = re.sub(r'\D', '', str(prof.get("so_dien_thoai") or "")).strip()
        if p_clean and p_clean == phone:
            sender_id = sid
            matching_profile = prof
            break

    if not sender_id:
        last_cid = str(_global_state.get("last_customer_id") or "").strip()
        if last_cid and last_cid in customers:
            sender_id = last_cid
            matching_profile = customers[last_cid]

    if matching_profile:
        if customer_name == "Khách hàng" and matching_profile.get("ten_khach_hang"):
            customer_name = matching_profile["ten_khach_hang"]
        if matching_profile.get("ad_campaign_name") or matching_profile.get("ad_id") or matching_profile.get("post_id"):
            ad_source = {
                "campaign": matching_profile.get("ad_campaign_name") or "Quảng cáo Facebook",
                "post_id": str(matching_profile.get("ad_post_id") or matching_profile.get("post_id") or ""),
                "ad_id": matching_profile.get("ad_id", ""),
                "ad_ref": matching_profile.get("ad_ref", "")
            }

    # 5. Lưu đơn hàng
    danh_sach_mon = [items] if isinstance(items, str) else items
    so_luong = 1
    qty_m = re.search(r'\b(\d+)\s*(?:áo|quần|cái|món|bộ)', items, re.IGNORECASE)
    if qty_m:
        so_luong = int(qty_m.group(1))

    order_payload = {
        "ten_khach_hang": customer_name,
        "so_dien_thoai": phone,
        "dia_chi": address,
        "so_luong": so_luong,
        "tong_tien": money,
        "danh_sach_mon": danh_sach_mon,
        "sender_id": sender_id,
        "ghi_chu": "[Chủ shop lên đơn thủ công qua Telegram]",
        "force_new": True
    }
    if ad_source:
        order_payload["ad_source"] = ad_source

    saved = save_order(order_payload)
    if not saved:
        return await send_telegram_message("❌ Lưu đơn hàng thất bại. Vui lòng kiểm tra lại thông tin!", chat_id=user_chat_id)

    # 6. Gửi tin nhắn xác nhận thành công
    money_fmt = f"{money:,}".replace(",", ".")
    ad_line = ""
    if ad_source:
        camp_name = ad_source.get("campaign", "Quảng cáo Facebook")
        p_id = ad_source.get("post_id", "")
        p_str = f" (Bài viết: <code>{p_id}</code>)" if p_id else ""
        ad_line = f"\n🎯 <b>Nguồn Ads:</b> {html.escape(camp_name)}{p_str}"

    resp_msg = f"""✅ <b>ĐÃ LƯU ĐƠN HÀNG THÀNH CÔNG!</b>

🆔 <b>Mã đơn:</b> <code>{saved['id']}</code> (Đơn #{saved.get('order_number_today', 1)} hôm nay)
👤 <b>Khách hàng:</b> {html.escape(customer_name)}
📞 <b>SĐT:</b> <code>{phone}</code>
📍 <b>Địa chỉ:</b> {html.escape(address)}
👕 <b>Sản phẩm:</b> {html.escape(items)}
💰 <b>Tổng tiền:</b> <b>{money_fmt}đ</b>{ad_line}

📊 <i>Doanh thu hôm nay đã được cập nhật thành công! 💪</i>"""
    sent = await send_telegram_message(resp_msg, chat_id=user_chat_id)
    try:
        from app.services.pancake_pos_service import schedule_new_order
        schedule_new_order(saved)
    except Exception:
        pass
    return sent


async def handle_pancake_callback(data: str, msg_id: Optional[int], user_chat_id: str) -> bool:
    """Nút dưới tin xem trước đơn Pancake: pos_ok_<mã đơn> tạo đơn, pos_re_<mã đơn> xem lại."""
    from app.services import pancake_pos_service as pos
    from app.services.order_service import get_order_by_id
    order_id = data[len("pos_ok_"):]
    if not pos.enabled():
        return await send_telegram_message("⚠️ Chưa bật Pancake: thiếu PANCAKE_API_KEY / PANCAKE_SHOP_ID trên Render.",
                                           chat_id=user_chat_id)
    if data.startswith("pos_re_"):
        order = get_order_by_id(order_id)
        if not order:
            return await send_telegram_message(f"Không tìm thấy đơn bot {html.escape(order_id)}.", chat_id=user_chat_id)
        try:
            pv = await pos.build_preview(order)
        except pos.PancakeError as e:
            return await send_telegram_message(f"⚠️ Chưa đọc được Pancake: {html.escape(e.vi())}", chat_id=user_chat_id)
        text = pos.format_preview(order, pv)
        kb = pos.preview_keyboard(order_id, pv["ok"])
        if msg_id:
            return await edit_telegram_message(msg_id, text, reply_markup=kb, chat_id=user_chat_id)
        return await send_telegram_message(text, reply_markup=kb, chat_id=user_chat_id)
    res = await pos.create_order(order_id)
    order = get_order_by_id(order_id) or {"id": order_id}
    pv = res.get("preview")
    head = pos.format_preview(order, pv) if pv else f"📦 <b>ĐƠN PANCAKE</b> (đơn bot <code>{html.escape(order_id)}</code>)"
    text = f"{head}\n\n{res['text']}"
    kb = None if res.get("ok") else pos.preview_keyboard(order_id, bool(pv and pv.get("ok")))
    if msg_id:
        ok = await edit_telegram_message(msg_id, text, reply_markup=kb, chat_id=user_chat_id)
        if ok:
            return True
    return await send_telegram_message(text, reply_markup=kb, chat_id=user_chat_id)


async def handle_pancake_command(text: str, user_chat_id: str) -> bool:
    """/pos: liệt kê đơn bot hôm nay và đơn nào đã lên Pancake. /pos ORD-...: xem trước đơn đó kèm nút lên đơn."""
    from app.services import pancake_pos_service as pos
    from app.services.order_service import get_order_by_id, get_daily_summary
    if not pos.enabled():
        return await send_telegram_message(
            "⚠️ Chưa bật lên đơn Pancake. Anh thêm 2 biến <code>PANCAKE_API_KEY</code> và <code>PANCAKE_SHOP_ID</code> "
            "trên Render (Environment) rồi thử lại nha.", chat_id=user_chat_id)
    m = re.search(r"\b(ORD-\d{6}-\d{3})\b", text, re.I)
    if m:
        order = get_order_by_id(m.group(1).upper())
        if not order:
            return await send_telegram_message(f"Không tìm thấy đơn {html.escape(m.group(1))}.", chat_id=user_chat_id)
        try:
            pv = await pos.build_preview(order)
        except pos.PancakeError as e:
            return await send_telegram_message(f"⚠️ Chưa đọc được Pancake: {html.escape(e.vi())}", chat_id=user_chat_id)
        if order.get("pancake_order_id"):
            return await send_telegram_message(pos.format_preview(order, pv) +
                                               f"\n\nĐã lên Pancake: #{html.escape(str(order['pancake_order_id']))}",
                                               chat_id=user_chat_id)
        return await send_telegram_message(pos.format_preview(order, pv),
                                           reply_markup=pos.preview_keyboard(order["id"], pv["ok"]),
                                           chat_id=user_chat_id)
    orders = (get_daily_summary() or {}).get("orders") or []
    if not orders:
        return await send_telegram_message("Hôm nay bot chưa có đơn nào. Gõ <code>/pos ORD-...</code> để xem 1 đơn.",
                                           chat_id=user_chat_id)
    lines = ["📦 <b>ĐƠN BOT HÔM NAY</b>"]
    rows = []
    for o in orders[-10:]:
        oid = str(o.get("id", ""))
        st = f"đã lên POS #{o['pancake_order_id']}" if o.get("pancake_order_id") else "chưa lên POS"
        lines.append(f"• <code>{html.escape(oid)}</code> {html.escape(str(o.get('ten_khach_hang', '')))}: {html.escape(st)}")
        if not o.get("pancake_order_id"):
            rows.append([{"text": f"Xem trước {oid}", "callback_data": f"pos_re_{oid}"}])
    return await send_telegram_message("\n".join(lines), reply_markup={"inline_keyboard": rows} if rows else None,
                                       chat_id=user_chat_id)


_processed_updates: Dict[str, float] = {}
_last_user_command: Dict[str, Dict[str, Any]] = {}


async def handle_telegram_update(update: dict) -> bool:
    """
    Xử lý update từ Telegram: tin nhắn văn bản, lệnh gõ hoặc sự kiện click nút bấm (callback_query).
    Tích hợp bộ lọc chống trùng lặp update_id và chống bấm đúp (double-tap) nút bấm.
    """
    now_ts = time.time()

    # 0. Chống xử lý trùng lặp update_id (nếu Telegram retry hoặc polling nhận lại)
    up_id = update.get("update_id")
    if up_id is not None:
        up_str = str(up_id)
        if up_str in _processed_updates:
            logger.info(f"[Telegram] Suppressed duplicate update_id: {up_id}")
            return True
        _processed_updates[up_str] = now_ts
        if len(_processed_updates) > 1000:
            cutoff = now_ts - 300
            for k in list(_processed_updates.keys()):
                if _processed_updates[k] < cutoff:
                    del _processed_updates[k]

    if "callback_query" in update:
        cb = update["callback_query"]
        cb_id = str(cb.get("id", ""))
        data = str(cb.get("data", ""))
        user_chat_id = str(cb.get("from", {}).get("id", "") or cb.get("message", {}).get("chat", {}).get("id", ""))
        msg_obj = cb.get("message") or {}
        msg_id = msg_obj.get("message_id")

        if cb_id:
            await answer_callback_query(cb_id)

        # Kiểm tra quyền admin
        if str(user_chat_id) != str(settings.TELEGRAM_CHAT_ID):
            logger.warning(f"Unauthorized Telegram callback attempt from chat_id={user_chat_id}")
            return False

        if data == "report_today":
            return await send_period_report(user_chat_id, "today", message_id=msg_id) if msg_id else await send_period_report(user_chat_id, "today")
        elif data == "report_week":
            return await send_period_report(user_chat_id, "week", message_id=msg_id) if msg_id else await send_period_report(user_chat_id, "week")
        elif data == "report_month":
            return await send_period_report(user_chat_id, "month", message_id=msg_id) if msg_id else await send_period_report(user_chat_id, "month")
        elif data == "report_refresh":
            return await send_period_report(user_chat_id, "today", message_id=msg_id) if msg_id else await send_period_report(user_chat_id, "today")
        elif data.startswith("create_order_"):
            target_id = data.replace("create_order_", "")
            from app.services.handover_service import record_last_customer
            record_last_customer(target_id)
            # Đọc chat Messenger của khách rồi lên đơn (kyle 22/12), không bắt gõ /don
            from app.services import chat_order_service as cos
            return await cos.handle(user_chat_id, psid=target_id)
        elif data.startswith("lendon_"):
            from app.services import chat_order_service as cos
            return await cos.handle_choice(user_chat_id, data[len("lendon_"):])
        elif data.startswith("kc_bot_"):
            target_id = data.replace("kc_bot_", "")
            from app.services.returning_service import release
            ok = await release(target_id, force=True)
            return await send_telegram_message(
                "🤖 Bot đang trả lời khách cũ này." if ok else "Khách này không còn tin nào chờ (anh đã nhắn khách, hoặc bot đã trả lời).",
                chat_id=user_chat_id)
        elif data.startswith("pos_ok_") or data.startswith("pos_re_"):
            return await handle_pancake_callback(data, msg_id, user_chat_id)
        elif data.startswith("pause_user_"):
            target_id = data.replace("pause_user_", "")
            from app.services.handover_service import pause_bot
            pause_bot(target_id, reason="telegram_inline_button")
            return await send_telegram_message(
                f"⏸️ <b>ĐÃ TẠM DỪNG BOT VỚI KHÁCH {target_id}!</b>\n\n"
                f"Bot sẽ im lặng trong 2 giờ để bạn vào Page Inbox tư vấn cho khách nhé! 💪\n"
                f"Bấm <b>▶️ Bật lại Bot</b> nếu bạn muốn bật lại sớm hơn.",
                chat_id=user_chat_id
            )
        elif data.startswith("resume_user_"):
            target_id = data.replace("resume_user_", "")
            from app.services.handover_service import unpause_bot
            unpause_bot(target_id)
            return await send_telegram_message(
                f"▶️ <b>ĐÃ BẬT LẠI BOT VỚI KHÁCH {target_id}!</b>\n\n"
                f"Bot đã sẵn sàng tự động trả lời cho khách này. 💪",
                chat_id=user_chat_id
            )

    elif "message" in update:
        msg = update["message"]
        user_chat_id = str(msg.get("chat", {}).get("id", ""))
        text = str(msg.get("text", "")).strip()

        # Kiểm tra quyền admin
        if str(user_chat_id) != str(settings.TELEGRAM_CHAT_ID):
            logger.warning(f"Unauthorized Telegram message from chat_id={user_chat_id}")
            if not settings.TELEGRAM_CHAT_ID or any(cmd in text.lower() for cmd in ["/start", "/id", "/myid", "id", "chat_id"]):
                reply_txt = (
                    f"👋 <b>Xin chào!</b> Bot Fitman Sportswear đã nhận được tin nhắn từ bạn.\n\n"
                    f"🆔 <b>Chat ID Telegram của bạn là:</b> <code>{user_chat_id}</code>\n\n"
                    f"⚙️ <i>Để kích hoạt quyền Admin nhận thông báo đơn hàng và báo cáo doanh thu, "
                    f"vui lòng cấu hình ID này vào <b>TELEGRAM_CHAT_ID={user_chat_id}</b> trên Render nhé!</i>"
                )
                await send_telegram_message(reply_txt, chat_id=user_chat_id)
            return False

        # Chống double-tap: Nếu cùng admin gửi cùng một text command trong vòng 1.5 giây
        if text:
            last_cmd = _last_user_command.get(user_chat_id)
            if last_cmd and last_cmd.get("text") == text and (now_ts - last_cmd.get("time", 0)) < 1.5:
                logger.info(f"[Telegram] Suppressed rapid double-tap command '{text}' from {user_chat_id}")
                return True
            _last_user_command[user_chat_id] = {"text": text, "time": now_ts}

        # 1. Xử lý khi admin gửi ẢNH để thêm mẫu mới
        if "photo" in msg:
            photos = msg.get("photo", [])
            if photos:
                best_photo = photos[-1]
                file_id = best_photo.get("file_id")
                caption = str(msg.get("caption", "")).strip()

                from app.services.new_models_service import parse_model_caption, download_telegram_photo, add_new_model, list_all_models

                model_id, description = parse_model_caption(caption)
                if not model_id:
                    # Chủ shop chưa nhập mã mẫu
                    guide_text = (
                        "⚠️ <b>THIẾU MÃ MẪU!</b>\n\n"
                        "Vui lòng gửi lại ảnh và nhập <b>mã mẫu bạn muốn đặt</b> vào phần ghi chú (caption) của ảnh nha anh.\n\n"
                        "💡 <i>Ví dụ:</i>\n"
                        "• <code>48</code> (chỉ cần nhập số mã)\n"
                        "• <code>48 Áo CBUM 2026</code> (mã + mô tả)\n"
                        "• <code>W8 Áo Wolves punk</code>\n"
                        "• <code>Q8 Quần đùi CBUM đen</code>"
                    )
                    return await send_telegram_message(guide_text, chat_id=user_chat_id)

                saved_url = await download_telegram_photo(file_id, model_id=model_id)
                if saved_url:
                    new_item = add_new_model(saved_url, model_id=model_id, description=description)
                    all_info = list_all_models()
                    new_count = len(all_info.get("new", []))
                    old_count = len(all_info.get("old", []))

                    push_msg = ""
                    if old_count > 0:
                        pushed = all_info["old"][-1]
                        push_msg = f"\nℹ️ <i>Mẫu cũ <code>{pushed['id']}</code> đã được chuyển vào danh mục mẫu cũ.</i>"

                    success_text = (
                        f"✅ <b>ĐÃ LƯU MẪU {new_item['id']} THÀNH CÔNG!</b>\n\n"
                        f"🆔 Mã mẫu: <b>{new_item['id']}</b>\n"
                        f"📝 Mô tả: {html.escape(new_item.get('description', ''))}\n"
                        f"🖼️ Đường dẫn: <code>{new_item['image_url']}</code>\n"
                        f"🔥 Đang hiển thị: <b>{new_count}/6 mẫu mới nhất</b>"
                        f"{push_msg}\n\n"
                        f"💡 Khi khách hỏi 'mẫu mới' hoặc mã '{new_item['id']}', bot sẽ tự động gửi mẫu này!"
                    )
                    return await send_telegram_message(success_text, chat_id=user_chat_id)
                else:
                    return await send_telegram_message("❌ Tải ảnh từ Telegram thất bại. Vui lòng thử lại!", chat_id=user_chat_id)

        text_lower = text.lower()

        # Lên đơn Pancake POS: /pos (đơn bot hôm nay), /pos ORD-... (xem trước 1 đơn)
        if re.match(r"^/(?:pos|pancake)\b", text_lower):
            return await handle_pancake_command(text, user_chat_id)

        # Lên đơn từ chat khách (kyle 22/12): "lên đơn Nghiệp", trả lời tin báo khách bằng "lên đơn",
        # "chốt đơn Nghiệp" (không có SĐT), hoặc tin bổ sung phần còn thiếu. Đặt trước "tuần"/"tháng" vì tên khách
        # như Thắng, Tuấn cũng chứa các chữ đó.
        from app.services import chat_order_service as cos
        _reply_psid = cos.psid_from_reply(msg)
        if cos.is_command(text) or (_reply_psid and cos.is_reply_order(text)):
            return await cos.handle(user_chat_id, text, psid=_reply_psid)
        if cos.soft_command_rest(text) and cos.split_command(text)[0]:
            return await cos.handle(user_chat_id, text)
        if cos.pending_for(user_chat_id, text):
            return await cos.handle_pending(user_chat_id, text)

        # Nhận diện lệnh xem Hôm nay
        if any(k in text_lower for k in ["hôm nay", "hom nay", "today", "/today"]):
            return await send_period_report(user_chat_id, "today")

        # Nhận diện lệnh xem 7 ngày / 1 tuần
        elif any(k in text_lower for k in ["7 ngày", "7 ngay", "tuần", "tuan", "1 tuần", "1 tuan", "week", "/week"]):
            return await send_period_report(user_chat_id, "week")

        # Nhận diện lệnh xem Tháng này / 1 tháng
        elif any(k in text_lower for k in ["tháng", "thang", "1 tháng", "1 thang", "tháng này", "thang nay", "month", "/month"]):
            return await send_period_report(user_chat_id, "month")

        # Nhận diện lệnh Quản lý mẫu mới
        elif any(k in text_lower for k in ["mẫu mới", "mau moi", "quản lý mẫu", "quan ly mau", "/newmodel", "/mau_moi"]):
            return await send_model_management_info(user_chat_id)

        # Nhận diện lệnh Tạm dừng Bot
        elif any(k in text_lower for k in ["tạm dừng bot", "tam dung bot", "dừng bot", "dung bot", "tắt bot", "tat bot", "/pause"]):
            clean_cmd = re.sub(r'^[^\w/]+', '', text.strip())
            parts = clean_cmd.split()
            target_id = ""
            if len(parts) > 1 and parts[0].lower() in ["/pause", "pause", "tắt", "tat", "dừng", "dung"]:
                candidate = parts[1].strip(".,:;")
                if re.match(r'^[a-zA-Z0-9_-]+$', candidate) and candidate.lower() not in ["bot", "khách", "khach", "all"]:
                    target_id = candidate

            from app.services.handover_service import pause_bot, pause_global
            if target_id:
                pause_bot(target_id, reason="admin_telegram_command")
                return await send_telegram_message(
                    f"⏸️ <b>ĐÃ TẠM DỪNG BOT VỚI KHÁCH {target_id}!</b>\n\n"
                    f"Bot sẽ im lặng với khách này trong 2 giờ để bạn vào chat tư vấn.\n"
                    f"Bấm <b>▶️ Bật lại Bot</b> nếu bạn muốn bật lại sớm hơn nha! 💪",
                    chat_id=user_chat_id
                )
            else:
                pause_global(reason="admin_telegram_command")
                return await send_telegram_message(
                    "⏸️ <b>ĐÃ TẠM DỪNG TOÀN BỘ BOT!</b>\n\n"
                    "Bot sẽ <b>KHÔNG tự động trả lời bất kỳ khách hàng nào</b> trong 2 giờ tới để bạn thoải mái trực tiếp chat.\n"
                    "Khi tư vấn xong, bạn chỉ cần bấm nút <b>▶️ Bật lại Bot</b> (hoặc gõ <code>/resume</code>) để bot tự động trực tiếp khách nhé! 💪",
                    chat_id=user_chat_id
                )

        # Nhận diện lệnh Bật lại Bot
        elif any(k in text_lower for k in ["bật lại bot", "bat lai bot", "bật bot", "bat bot", "/resume", "/unpause"]):
            from app.services.handover_service import unpause_all
            unpause_all()
            return await send_telegram_message(
                "▶️ <b>ĐÃ BẬT LẠI BOT HOẠT ĐỘNG BÌNH THƯỜNG!</b>\n\n"
                "Bot đã sẵn sàng tự động tư vấn size, báo giá và chốt đơn cho khách hàng. 💪",
                chat_id=user_chat_id
            )

        # Nhận diện lệnh xem trạng thái handover
        elif any(k in text_lower for k in ["trạng thái bot", "trang thai bot", "/handover", "/status"]):
            from app.services.handover_service import get_handover_status
            status = get_handover_status()
            lines = ["🤖 <b>TRẠNG THÁI HOẠT ĐỘNG CỦA BOT</b>\n"]
            if status.get("global_paused"):
                rem_min = int(status["global_remaining"] // 60)
                lines.append(f"⏸️ <b>Đang tạm dừng TOÀN BỘ bot</b> (còn {rem_min} phút)")
            else:
                lines.append("▶️ <b>Trạng thái chung:</b> Đang bật (Online)")

            paused_c = status.get("paused_customers", [])
            if paused_c:
                lines.append(f"\n👤 <b>Khách đang bị tạm dừng ({len(paused_c)} khách):</b>")
                for c in paused_c:
                    c_rem = int(c["remaining_seconds"] // 60)
                    lines.append(f"• ID: <code>{c['customer_id']}</code> (còn {c_rem} phút)")
            else:
                lines.append("<i>Không có khách hàng nào đang bị tạm dừng riêng lẻ.</i>")

            lines.append("\n💡 <i>Bạn có thể bấm '⏸️ Tạm dừng Bot' hoặc '▶️ Bật lại Bot' bất kỳ lúc nào!</i>")
            return await send_telegram_message("\n".join(lines), chat_id=user_chat_id)

        # Nhận diện lệnh xóa mẫu: /xoa_mau [mã] hoặc xóa mẫu [mã]
        elif text_lower.startswith("/xoa_mau") or text_lower.startswith("/deletemodel") or "xóa mẫu" in text_lower or "xoa mau" in text_lower:
            parts = text.split()
            target_id = ""
            for p in parts:
                p_clean = p.strip(".,:;").upper()
                if p_clean not in ["/XOA_MAU", "/DELETEMODEL", "XÓA", "XOA", "MẪU", "MAU"]:
                    target_id = p_clean
                    break
            if target_id:
                from app.services.new_models_service import remove_model
                success = remove_model(target_id)
                if success:
                    return await send_telegram_message(f"✅ Đã xóa mẫu <code>{target_id}</code> thành công!", chat_id=user_chat_id)
                else:
                    return await send_telegram_message(f"❌ Không tìm thấy mẫu <code>{target_id}</code> trong danh sách!", chat_id=user_chat_id)
            else:
                return await send_telegram_message("⚠️ Vui lòng ghi rõ mã mẫu cần xóa. Ví dụ: <code>/xoa_mau 48</code>", chat_id=user_chat_id)

        # Nhận diện lệnh nhập chi phí quảng cáo: /ads [số tiền] hoặc /chiphi [số tiền]
        elif text_lower.startswith(("/ads", "/chiphi", "/adcost", "chi phí ads", "chiphi ads")):
            from app.services.ad_service import parse_currency_amount, record_ad_spend, calculate_ad_performance
            from app.services.order_service import get_daily_summary
            from datetime import datetime

            parts = text.strip().split()
            amount = None
            target_post_id = ""
            today_str = datetime.now().strftime("%Y-%m-%d")

            for p in parts[1:]:
                if re.match(r"^\d{10,}$", p):
                    target_post_id = p
                else:
                    parsed = parse_currency_amount(p)
                    if parsed and not amount:
                        amount = parsed

            if not amount:
                help_text = (
                    "ℹ️ <b>HƯỚNG DẪN NHẬP CHI PHÍ QUẢNG CÁO:</b>\n\n"
                    "Cú pháp: <code>/ads [số tiền]</code> hoặc <code>/ads [post_id] [số tiền]</code>\n\n"
                    "💡 <b>Ví dụ:</b>\n"
                    "• <code>/ads 200k</code> (ghi nhận 200.000đ tiền ads hôm nay)\n"
                    "• <code>/ads 350000</code>\n"
                    "• <code>/ads 1523979186418810 200k</code> (ghi nhận riêng cho bài viết)\n\n"
                    "Hệ thống sẽ tự động tính <b>CPA (chi phí trên mỗi đơn)</b> và <b>ROAS</b> trong báo cáo hôm nay!"
                )
                return await send_telegram_message(help_text, chat_id=user_chat_id)

            record_ad_spend(amount=amount, date_str=today_str, post_id=target_post_id)

            summary = get_daily_summary(today_str)
            daily_orders = summary.get("orders", [])
            perf = calculate_ad_performance(daily_orders, today_str, today_str)

            spend_fmt = f"{perf['ad_spend']:,}".replace(",", ".")
            cpa_fmt = f"{perf['cpa']:,}".replace(",", ".")
            ad_rev_fmt = f"{perf['ad_revenue']:,}".replace(",", ".")
            entered_fmt = f"{amount:,}".replace(",", ".")

            post_info = f"\n📝 <b>Gắn cho bài viết:</b> <code>{target_post_id}</code>" if target_post_id else ""

            msg_res = f"""✅ <b>ĐÃ GHI NHẬN CHI PHÍ ADS NGÀY {today_str}!</b>

💰 <b>Số tiền vừa nhập:</b> <b>{entered_fmt}đ</b>{post_info}
📊 <b>Tổng tiền Ads hôm nay:</b> <b>{spend_fmt}đ</b>

🛒 <b>Số đơn từ Ads hôm nay:</b> <b>{perf['ad_orders_count']}</b> đơn
🎯 <b>Chi phí / mỗi đơn (CPA):</b> <b>{cpa_fmt}đ/đơn</b>
📈 <b>Doanh thu từ Ads:</b> <b>{ad_rev_fmt}đ</b> (ROAS: <b>{perf['roas']}x</b>)

<i>Hệ thống đã cập nhật số liệu này vào Báo cáo doanh thu hôm nay! 💪</i>"""
            return await send_telegram_message(msg_res, chat_id=user_chat_id)

        # Nhận diện lệnh tạo đơn thủ công: /don, /order, /chot, /taodon, tạo đơn, chốt đơn
        elif text_lower.startswith(("/don", "/order", "/chot", "/taodon", "tạo đơn thủ công", "tao don thu cong", "tạo đơn", "tao don", "chốt đơn", "chot don")):
            return await handle_manual_order_command(text, user_chat_id)

        # Các trường hợp khác: hiển thị menu chính kèm bàn phím
        else:
            return await send_telegram_menu(user_chat_id)

    return False
