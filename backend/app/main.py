import os
import sys

# Thêm thư mục backend vào sys.path để có thể import module 'app' khi chạy trực tiếp file main.py
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import asyncio
import logging
from datetime import datetime, timezone, timedelta
from contextlib import asynccontextmanager
from typing import List, Dict, Any, Optional
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from app.config import settings
from app.routers.webhook import router as webhook_router
from app.routers.admin_ads import router as admin_ads_router
from app.services.llm_service import generate_response
from app.services.telegram_service import (
    send_daily_revenue_report,
    send_telegram_menu,
    handle_telegram_update,
    REPLY_KEYBOARD
)
import httpx
import json
from pathlib import Path

logger = logging.getLogger(__name__)
ICT = timezone(timedelta(hours=7))
from app.storage import data_file, get_media_dir
REPORT_TRACKER_FILE = data_file("last_report.json")


def _get_last_reported_date() -> str:
    try:
        if REPORT_TRACKER_FILE.exists():
            with open(REPORT_TRACKER_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("last_reported_date", "")
    except Exception as e:
        logger.warning(f"Error reading last report file: {e}")
    return ""


def _set_last_reported_date(date_str: str):
    try:
        REPORT_TRACKER_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(REPORT_TRACKER_FILE, "w", encoding="utf-8") as f:
            json.dump({"last_reported_date": date_str}, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Error writing last report file: {e}")


async def _daily_report_scheduler():
    """Tự động gửi báo cáo doanh thu ngày tới Telegram mỗi ngày (giờ VN)."""
    target_hour = getattr(settings, "DAILY_REPORT_HOUR", 22)
    last_reported_date = _get_last_reported_date()

    while True:
        try:
            now = datetime.now(timezone.utc).astimezone(ICT)
            today_str = now.strftime("%Y-%m-%d")

            # Nếu đã đến hoặc qua target_hour và ngày hôm nay chưa báo cáo (kiểm tra cả memory và file)
            if now.hour >= target_hour and last_reported_date != today_str and _get_last_reported_date() != today_str:
                logger.info(f"Triggering automatic daily revenue report for {today_str} (hour: {now.hour}, target: {target_hour})...")
                # Đánh dấu ngày báo cáo ngay trước khi gửi để tránh race condition bắn 2 lần
                _set_last_reported_date(today_str)
                last_reported_date = today_str
                # Kéo chi phí ads thật từ Meta trước khi báo cáo (nếu đã cấu hình)
                try:
                    from app.services import meta_ads_service
                    if meta_ads_service.is_configured():
                        await meta_ads_service.sync_spend_to_reports(days=3)
                except Exception as sync_err:
                    logger.warning(f"Could not sync Meta ad spend before report: {sync_err}")
                await send_daily_revenue_report(today_str)
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error in daily report scheduler: {e}")
            await asyncio.sleep(60)


async def _stale_cart_loop():
    """Mỗi phút xem có khách chọn mẫu rồi im, chưa để lại SĐT / địa chỉ không -> báo Telegram cho chủ shop."""
    from app.services.followup_service import check_stale_carts, send_nudges
    while True:
        try:
            await asyncio.sleep(60)
            await check_stale_carts()
            await send_nudges()  # nhắc khách im 1 lần (kyle 09/12)
            try:
                from app.services.returning_service import release_due
                await release_due()  # khách cũ chờ chủ shop quá 15 phút thì bot trả lời (kyle 10/12)
            except Exception as e:
                logger.error(f"Error releasing returning customers: {e}")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Error in stale cart loop: {e}")


async def _telegram_polling_loop():
    """
    Background polling loop gọi Telegram getUpdates để nhận tin nhắn và nút bấm trực tiếp từ chủ shop.
    Chạy song song, hoạt động ngay cả khi chạy local (không cần IP public hay ngrok).
    """
    if not settings.TELEGRAM_BOT_TOKEN:
        logger.info("Telegram BOT_TOKEN not configured, polling loop skipped.")
        return

    offset = 0
    url = f"https://api.telegram.org/bot{settings.TELEGRAM_BOT_TOKEN}/getUpdates"

    async with httpx.AsyncClient(timeout=35.0) as client:
        while True:
            try:
                params = {"offset": offset, "timeout": 20, "limit": 20}
                res = await client.get(url, params=params)
                if res.status_code == 200:
                    data = res.json()
                    updates = data.get("result", [])
                    for up in updates:
                        up_id = up.get("update_id", 0)
                        offset = max(offset, up_id + 1)
                        try:
                            await handle_telegram_update(up)
                        except Exception as ex:
                            logger.error(f"Error handling telegram update: {ex}")
                elif res.status_code == 409:
                    logger.warning("Telegram getUpdates returned 409 Conflict (Webhook is set elsewhere). Sleeping 60s.")
                    await asyncio.sleep(60)
                else:
                    await asyncio.sleep(5)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in telegram polling loop: {e}")
                await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Khởi động background scheduler báo cáo doanh thu
    scheduler_task = asyncio.create_task(_daily_report_scheduler())
    logger.info("Daily revenue report scheduler started (target: 22:00 ICT daily).")

    # Khởi động background polling nhận tin nhắn & nút bấm Telegram từ admin
    telegram_task = asyncio.create_task(_telegram_polling_loop())
    logger.info("Telegram interactive polling loop started.")

    # Báo chủ shop khi khách chọn mẫu rồi im, chưa để lại SĐT / địa chỉ
    cart_task = asyncio.create_task(_stale_cart_loop())

    # app_id của bot: tin echo mang app_id này là bot tự gửi, không phải nhân viên (kyle 12/12)
    try:
        from app.services.facebook_service import fetch_bot_app_id
        asyncio.create_task(fetch_bot_app_id())
    except Exception as e:
        logger.warning(f"Could not start bot app_id lookup: {type(e).__name__}")

    yield

    scheduler_task.cancel()
    telegram_task.cancel()
    cart_task.cancel()
    try:
        await asyncio.gather(scheduler_task, telegram_task, cart_task, return_exceptions=True)
    except Exception:
        pass


app = FastAPI(title="Fitman Sportswear Chatbot API", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Nén HTML/JS/CSS/JSON để trang tải nhanh hơn trên điện thoại (tốt cho SEO)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Mount thư mục ảnh tĩnh static
root_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
static_dir = os.path.join(root_dir, "static")
if os.path.exists(static_dir):
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

# Ảnh do shop/khách tải lên (mẫu mới từ Telegram, ảnh in Custom Studio) nằm ở ổ đĩa bền DATA_DIR/media
app.mount("/media", StaticFiles(directory=str(get_media_dir())), name="media")

# Đăng ký router Facebook Webhook
app.include_router(webhook_router)
app.include_router(admin_ads_router)
from app import journey as web_journey
app.include_router(web_journey.router)


@app.get("/admin/ads")
async def admin_ads_page():
    """Trang quản lý quảng cáo Facebook (cần ADMIN_PASSWORD)."""
    page_path = os.path.join(static_dir, "admin-ads.html")
    if os.path.exists(page_path):
        return FileResponse(page_path, headers={"Cache-Control": "no-store"})
    return {"error": "Chưa có file static/admin-ads.html"}


@app.get("/admin/journey")
async def admin_journey_page():
    """Báo cáo hành trình khách trên web: phễu theo nguồn / quảng cáo (cần ADMIN_PASSWORD)."""
    page_path = os.path.join(static_dir, "admin-journey.html")
    if os.path.exists(page_path):
        return FileResponse(page_path, headers={"Cache-Control": "no-store"})
    return {"error": "Chưa có file static/admin-journey.html"}

class ChatRequest(BaseModel):
    message: str
    messages: Optional[List[Dict[str, Any]]] = []

from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, Response
from app import blog, seo

_PIXEL_PLACEHOLDER = "<!-- META_PIXEL -->"
_NO_CACHE = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}


def meta_pixel_snippet() -> str:
    """Mã Meta Pixel chuẩn (PageView). Rỗng nếu chưa cài META_PIXEL_ID hoặc ID không hợp lệ."""
    pixel_id = (settings.META_PIXEL_ID or "").strip()
    if not pixel_id.isdigit():
        return ""
    return (
        "<script>\n"
        "!function(f,b,e,v,n,t,s){if(f.fbq)return;n=f.fbq=function(){n.callMethod?"
        "n.callMethod.apply(n,arguments):n.queue.push(arguments)};if(!f._fbq)f._fbq=n;"
        "n.push=n;n.loaded=!0;n.version='2.0';n.queue=[];t=b.createElement(e);t.async=!0;"
        "t.src=v;s=b.getElementsByTagName(e)[0];s.parentNode.insertBefore(t,s)}(window,"
        "document,'script','https://connect.facebook.net/en_US/fbevents.js');\n"
        f"fbq('init', '{pixel_id}');\n"
        "fbq('track', 'PageView');\n"
        "</script>\n"
        f'<noscript><img height="1" width="1" style="display:none" alt="" '
        f'src="https://www.facebook.com/tr?id={pixel_id}&ev=PageView&noscript=1"/></noscript>'
    )


def _html_page(filename: str):
    """Trả trang HTML trong static/, chèn Meta Pixel vào chỗ <!-- META_PIXEL -->."""
    page_path = os.path.join(static_dir, filename)
    if not os.path.exists(page_path):
        return None
    with open(page_path, "r", encoding="utf-8") as f:
        html = f.read()
    html = html.replace(_PIXEL_PLACEHOLDER, meta_pixel_snippet(), 1)
    if filename == "index.html":
        html = seo.fill_home(html)
    return HTMLResponse(html, headers=_NO_CACHE)


@app.get("/")
async def root():
    page = _html_page("index.html")
    if page is not None:
        return page
    return {
        "brand": "FITMAN",
        "description": "Chatbot thời trang thể thao phong cách Gym CBUM",
        "status": "online",
        "docs": "/docs",
        "webhook_url": "/webhook",
        "chat_test_url": "/api/chat",
        "daily_report_url": "/api/report/today"
    }

@app.get("/san-pham/{slug}")
async def product_detail_page(slug: str):
    """Trang riêng cho từng mẫu (Google index được, có schema Product)."""
    product = seo.find_product_by_slug(slug)
    if not product:
        return HTMLResponse(
            '<!DOCTYPE html><html lang="vi"><head><meta charset="UTF-8"><meta name="robots" content="noindex">'
            '<title>Không tìm thấy mẫu | FITMAN</title></head><body style="font-family:sans-serif;padding:40px">'
            '<p>Mẫu này không còn bán. <a href="/#catalog">Xem các mẫu khác</a></p></body></html>',
            status_code=404,
        )
    return HTMLResponse(seo.product_page(product, meta_pixel_snippet()), headers={"Cache-Control": "public, max-age=600"})


@app.get("/blog")
async def blog_index():
    return HTMLResponse(blog.index_page(meta_pixel_snippet()), headers={"Cache-Control": "public, max-age=600"})


@app.get("/blog/{slug}")
async def blog_post(slug: str):
    post = blog.find_post(slug)
    if not post:
        return HTMLResponse(
            '<!DOCTYPE html><html lang="vi"><head><meta charset="UTF-8"><meta name="robots" content="noindex">'
            '<title>Không tìm thấy bài viết | FITMAN</title></head><body style="font-family:sans-serif;padding:40px">'
            '<p>Bài viết không còn. <a href="/blog">Xem các bài khác</a></p></body></html>',
            status_code=404,
        )
    return HTMLResponse(blog.post_page(post, meta_pixel_snippet()), headers={"Cache-Control": "public, max-age=600"})


@app.get(f"/{seo.INDEXNOW_KEY}.txt")
async def indexnow_key_file():
    return PlainTextResponse(seo.INDEXNOW_KEY)


@app.get("/sitemap.xml")
async def sitemap():
    return Response(seo.sitemap_xml(), media_type="application/xml")


@app.get("/robots.txt")
async def robots():
    return PlainTextResponse(seo.robots_txt())


@app.get("/thank-you")
@app.get("/thank-you.html")
async def thank_you():
    page = _html_page("thank-you.html")
    if page is not None:
        return page
    return {"status": "ok", "message": "Fitman Thank You Page"}

@app.get("/api/info")
async def api_info():
    return {
        "brand": "FITMAN",
        "description": "Chatbot thời trang thể thao phong cách Gym CBUM",
        "status": "online",
        "docs": "/docs",
        "webhook_url": "/webhook",
        "chat_test_url": "/api/chat",
        "daily_report_url": "/api/report/today"
    }

@app.get("/api/catalog")
async def get_catalog():
    """Endpoint trả về toàn bộ dữ liệu sản phẩm và chính sách giá."""
    catalog_path = os.path.join(os.path.dirname(__file__), "data", "catalog.json")
    new_models_path = str(data_file("new_models.json"))
    individual_path = os.path.join(os.path.dirname(__file__), "data", "catalog_individual.json")
    data = {}
    if os.path.exists(catalog_path):
        try:
            with open(catalog_path, "r", encoding="utf-8") as f:
                data["catalog"] = json.load(f)
        except Exception:
            pass
    if os.path.exists(new_models_path):
        try:
            with open(new_models_path, "r", encoding="utf-8") as f:
                data["new_models"] = json.load(f)
        except Exception:
            pass
    if os.path.exists(individual_path):
        try:
            with open(individual_path, "r", encoding="utf-8") as f:
                data["individual_products"] = json.load(f)
        except Exception:
            pass
    return data

@app.get("/api/products")
async def get_products(category: Optional[str] = None):
    """Endpoint trả về danh sách 58+ sản phẩm lẻ chuẩn SEO."""
    individual_path = os.path.join(os.path.dirname(__file__), "data", "catalog_individual.json")
    if os.path.exists(individual_path):
        try:
            with open(individual_path, "r", encoding="utf-8") as f:
                products = json.load(f)
                if category and category != "all":
                    products = [p for p in products if p.get("category") == category]
                products = [{**p, "url": seo.product_path(p)} for p in products]
                return {"success": True, "total": len(products), "products": products}
        except Exception as e:
            logger.error(f"Error reading products: {e}")
    return {"success": False, "total": 0, "products": []}

class CustomOrderRequest(BaseModel):
    ten_khach_hang: str = "Khách hàng"
    so_dien_thoai: str
    dia_chi: str
    mau_ao: str = "Trắng"
    size_ao: str = "M"
    vi_tri_in: str = "Giữa ngực"
    ten_mau_in: str = "Logo Fitman Signature"
    anh_in_url: Optional[str] = ""
    # Ảnh khách tự tải lên trong Custom Studio, dạng data URL (data:image/png;base64,...)
    anh_in_base64: Optional[str] = ""
    # Nguồn quảng cáo (UTM / mã quảng cáo) trình duyệt ghi lại khi khách vào từ link ads
    ad_source: Optional[Dict[str, Any]] = None
    tong_tien: int = 190000
    ghi_chu: Optional[str] = ""

CUSTOM_ORDER_PRICE = 190000
WEB_SIZES = {"S", "M", "L", "XL"}
MAX_WEB_ORDER_QTY = 30


def _load_catalog_by_id() -> Dict[str, Dict[str, Any]]:
    path = os.path.join(os.path.dirname(__file__), "data", "catalog_individual.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return {str(p.get("id")): p for p in json.load(f) if p.get("id")}
    except Exception as e:
        logger.error(f"Error reading catalog: {e}")
        return {}


def _digits(value: str) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


_ALLOWED_ART_TYPES = {"image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp"}
_MAX_ART_BYTES = 10 * 1024 * 1024


def _save_custom_artwork(data_url: str) -> tuple:
    """Giải mã ảnh data URL, lưu vào DATA_DIR/media/custom/ và trả về (đường dẫn file, URL /media/...)."""
    import base64
    import re as _re
    import uuid
    m = _re.match(r"^data:([\w/+.-]+);base64,(.+)$", data_url.strip(), _re.DOTALL)
    if not m or m.group(1).lower() not in _ALLOWED_ART_TYPES:
        raise ValueError("Ảnh tải lên không hợp lệ (chỉ nhận PNG, JPG, WEBP).")
    try:
        raw = base64.b64decode(m.group(2), validate=False)
    except Exception:
        raise ValueError("Ảnh tải lên bị lỗi, vui lòng chọn lại ảnh.")
    if len(raw) > _MAX_ART_BYTES:
        raise ValueError("Ảnh quá lớn, vui lòng chọn ảnh dưới 10MB.")
    ext = _ALLOWED_ART_TYPES[m.group(1).lower()]
    folder = get_media_dir() / "custom"
    folder.mkdir(parents=True, exist_ok=True)
    name = f"{datetime.now(ICT).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.{ext}"
    path = folder / name
    path.write_bytes(raw)
    return str(path), f"/media/custom/{name}"


@app.post("/api/custom-order")
async def create_custom_order(order_req: CustomOrderRequest):
    """
    Tiếp nhận đơn hàng tự thiết kế (Custom Studio) từ website.
    Lưu vào orders.json và gửi thông báo đơn hàng kèm chi tiết thiết kế qua Telegram tới chủ shop.
    """
    from app.services.order_service import save_order
    from app.services.telegram_service import send_new_order_notification, send_telegram_photo_file

    # Lưu ảnh khách tải lên vào ổ đĩa bền để xưởng in lấy được file gốc
    saved_art_path = None
    if order_req.anh_in_base64:
        try:
            saved_art_path, order_req.anh_in_url = _save_custom_artwork(order_req.anh_in_base64)
        except ValueError as e:
            return {"success": False, "error": str(e)}
    elif order_req.anh_in_url and order_req.anh_in_url.startswith("/static/"):
        candidate = os.path.join(root_dir, order_req.anh_in_url.lstrip("/"))
        if os.path.isfile(candidate):
            saved_art_path = candidate

    chi_tiet_mon = f"Áo tự thiết kế ({order_req.mau_ao}, Size {order_req.size_ao}, In {order_req.vi_tri_in}: {order_req.ten_mau_in})"
    if order_req.ghi_chu:
        chi_tiet_mon += f" [Ghi chú: {order_req.ghi_chu}]"

    order_payload = {
        "ten_khach_hang": order_req.ten_khach_hang,
        "so_dien_thoai": order_req.so_dien_thoai,
        "dia_chi": order_req.dia_chi,
        "so_luong": 1,
        # Giá áo in theo yêu cầu do server quyết định, không tin số trình duyệt gửi lên
        "tong_tien": CUSTOM_ORDER_PRICE,
        "danh_sach_mon": [chi_tiet_mon],
        "loai_don": "custom_design",
        "ad_source": order_req.ad_source,
        "custom_details": {
            "mau_ao": order_req.mau_ao,
            "size_ao": order_req.size_ao,
            "vi_tri_in": order_req.vi_tri_in,
            "ten_mau_in": order_req.ten_mau_in,
            "anh_in_url": order_req.anh_in_url
        }
    }

    try:
        saved_order = save_order(order_payload)
        await send_new_order_notification(saved_order)
        if saved_art_path:
            await send_telegram_photo_file(
                saved_art_path,
                caption=f"🎨 Ảnh in cho đơn <code>{saved_order.get('id')}</code> ({order_req.mau_ao}, size {order_req.size_ao}, {order_req.vi_tri_in})"
            )
        return {
            "success": True,
            "order_id": saved_order.get("id"),
            "order_number": saved_order.get("order_number_today"),
            "message": "Đơn hàng tự thiết kế đã được ghi nhận thành công! Shop sẽ liên hệ xác nhận và tiến hành in ngay."
        }
    except Exception as e:
        logger.error(f"Error creating custom order: {e}")
        return {
            "success": False,
            "error": str(e)
        }

class QuickOrderItem(BaseModel):
    id: Optional[str] = ""
    name: str
    size: str = "L"
    qty: int = 1
    price: int = 150000
    image: Optional[str] = ""

class QuickOrderRequest(BaseModel):
    customer_name: str
    customer_phone: str
    shipping_address: str
    payment_method: str = "COD"  # "COD" | "TECHCOMBANK" | "MOMO"
    items: List[QuickOrderItem] = []
    total_amount: int = 0
    note: Optional[str] = ""
    ad_source: Optional[Dict[str, Any]] = None
    journey: Optional[Dict[str, Any]] = None  # vid/sid/fbc/fbp của static/js/journey.js

@app.post("/api/quick-order")
async def create_quick_order(order_req: QuickOrderRequest, request: Request):
    """
    Tiếp nhận đơn hàng nhanh trực tiếp từ website không cần chuyển qua Facebook.
    Chỉ cần: Họ tên người nhận, Số điện thoại và Địa chỉ giao hàng.
    Thanh toán: COD, Chuyển khoản Techcombank, hoặc MoMo.
    Tự động đồng bộ vào hệ thống đơn hàng và gửi thông báo Telegram cho chủ shop.
    """
    from app.services.order_service import save_order
    from app.services.telegram_service import send_new_order_notification

    from app.tools.business_rules import tinh_gia

    # Chuẩn hoá danh sách món & chi tiết size. Tên, ảnh, giá lấy từ catalog trên server,
    # tổng tiền tính lại bằng đúng bảng giá của chatbot (không tin số trình duyệt gửi lên).
    catalog = _load_catalog_by_id()
    danh_sach_mon = []
    items_detail = []
    so_luong = 0
    for it in order_req.items:
        prod = catalog.get(str(it.id or "").strip())
        if not prod:
            return {"success": False, "error": "Có mẫu trong giỏ không còn bán. Anh/chị xoá mẫu đó rồi đặt lại giúp shop nhé."}
        qty = min(MAX_WEB_ORDER_QTY, max(1, int(it.qty)))
        size_str = (it.size or "L").strip().upper()
        if size_str not in WEB_SIZES:
            size_str = "L"
        danh_sach_mon.append(f"[{prod['id']}] {prod.get('name', '')} (Size {size_str}) x{qty}")
        items_detail.append({
            "id": prod["id"],
            "name": prod.get("name", ""),
            "size": size_str,
            "qty": qty,
            "price": int(prod.get("price") or 150000),
            "image": prod.get("image", "")
        })
        so_luong += qty

    if not items_detail:
        return {"success": False, "error": "Giỏ hàng đang trống."}
    if so_luong > MAX_WEB_ORDER_QTY:
        return {"success": False, "error": f"Đơn trên {MAX_WEB_ORDER_QTY} món anh/chị nhắn Messenger để shop báo giá sỉ nhé."}

    tong_tien = tinh_gia(so_luong)["tong_tien"]

    payment_method_display = {
        "COD": "💵 COD (Thanh toán khi nhận)",
        "TECHCOMBANK": "🏦 Techcombank (3386111168 - HO KINH DOANH CUA HANG FITMAN)",
        "MOMO": "📱 Ví MoMo (0794763225 - HO KINH DOANH CUA HANG FITMAN)"
    }.get(order_req.payment_method.upper(), order_req.payment_method)

    note_text = f"[{payment_method_display}]"
    if order_req.note:
        note_text += f" {order_req.note}"

    order_payload = {
        "ten_khach_hang": order_req.customer_name,
        "so_dien_thoai": order_req.customer_phone,
        "dia_chi": order_req.shipping_address,
        "so_luong": so_luong,
        "tong_tien": tong_tien,
        "danh_sach_mon": danh_sach_mon,
        "items_detail": items_detail,
        "phuong_thuc_thanh_toan": order_req.payment_method.upper(),
        "ghi_chu": note_text,
        "trang_thai": "Đã tiếp nhận",
        "ad_source": order_req.ad_source,
        "force_new": True
    }

    try:
        saved_order = save_order(order_payload)
        if not saved_order:
            return {"success": False, "error": "Thông tin đặt hàng không hợp lệ. Vui lòng kiểm tra lại số điện thoại hoặc địa chỉ."}

        web_journey.record_purchase(order_req.journey, saved_order, order_req.ad_source,
                                    request.headers.get("user-agent", ""))
        await send_new_order_notification(saved_order)
        return {
            "success": True,
            "order_id": saved_order.get("id"),
            "order_number": saved_order.get("order_number_today"),
            "order": saved_order,
            "message": "Đơn hàng của bạn đã được ghi nhận thành công! Fitman sẽ đóng gói và gửi hàng sớm nhất."
        }
    except Exception as e:
        logger.error(f"Error creating quick order: {e}")
        return {
            "success": False,
            "error": str(e)
        }

@app.get("/api/order/{order_id}")
async def get_order_tracking(order_id: str, phone: Optional[str] = None):
    """Lấy thông tin đơn hàng để hiển thị trên trang Cảm ơn.

    Mã đơn dễ đoán (ORD-ngày-số thứ tự), nên chỉ trả SĐT, địa chỉ, tên đầy đủ khi
    người xem gửi đúng SĐT của đơn. Không có SĐT thì che thông tin cá nhân.
    """
    from app.services.order_service import get_order_by_id
    order = get_order_by_id(order_id)
    if not order:
        return {"success": False, "error": "Không tìm thấy đơn hàng với mã này."}
    order_phone = _digits(order.get("so_dien_thoai", ""))
    if phone and order_phone and _digits(phone)[-9:] == order_phone[-9:]:
        return {"success": True, "order": order, "verified": True}

    public_keys = ("id", "created_at", "date", "so_luong", "tong_tien", "danh_sach_mon",
                   "items_detail", "phuong_thuc_thanh_toan", "trang_thai", "loai_don", "order_number_today")
    masked = {k: order.get(k) for k in public_keys if k in order}
    name = str(order.get("ten_khach_hang") or "").strip()
    masked["ten_khach_hang"] = (name.split()[-1] if name else "Khách hàng")
    masked["so_dien_thoai"] = ("*******" + order_phone[-3:]) if order_phone else "--"
    masked["dia_chi"] = "(đã ẩn để bảo mật)"
    masked["ghi_chu"] = ""
    return {"success": True, "order": masked, "verified": False}


@app.get("/api/payment/vietqr")
async def get_vietqr_info(amount: int = 190000, memo: str = "FITMAN CUST"):
    """Sinh URL mã QR VietQR tự động để thanh toán trước đơn in theo yêu cầu."""
    bank_bin = getattr(settings, "BANK_BIN", "MB")
    acc_no = getattr(settings, "BANK_ACCOUNT_NO", "0901234567")
    acc_name = getattr(settings, "BANK_ACCOUNT_NAME", "FITMAN SPORTSWEAR")
    qr_url = f"https://img.vietqr.io/image/{bank_bin}-{acc_no}-compact2.png?amount={amount}&addInfo={memo}&accountName={acc_name}"
    return {
        "bank_bin": bank_bin,
        "account_no": acc_no,
        "account_name": acc_name,
        "amount": amount,
        "memo": memo,
        "qr_image_url": qr_url
    }

@app.get("/health")
async def health():
    return {
        "status": "ok",
        "mode": "local_qwen" if settings.USE_LOCAL_LLM else "openai"
    }

@app.get("/ping")
async def ping():
    return {
        "status": "pong",
        "timestamp": datetime.now(timezone.utc).astimezone(ICT).isoformat()
    }

@app.post("/api/chat")
async def chat(request: ChatRequest):
    result = await generate_response(request.messages or [], request.message)
    return result

@app.api_route("/api/report/today", methods=["GET", "POST"])
async def trigger_daily_report(force: bool = False):
    """Endpoint thủ công để kích hoạt gửi báo cáo doanh thu hôm nay qua Telegram."""
    now = datetime.now(timezone.utc).astimezone(ICT)
    today_str = now.strftime("%Y-%m-%d")

    # Nếu không phải force và hôm nay đã báo cáo rồi thì không gửi lặp
    if not force and _get_last_reported_date() == today_str:
        return {
            "status": "ok",
            "message": f"Báo cáo doanh thu ngày {today_str} đã được gửi trước đó rồi (thêm ?force=true nếu muốn gửi lại)."
        }

    _set_last_reported_date(today_str)
    sent = await send_daily_revenue_report(today_str)
    return {
        "status": "ok" if sent else "error",
        "message": "Báo cáo doanh thu hôm nay đã được gửi qua Telegram!" if sent else "Gửi báo cáo qua Telegram thất bại, vui lòng kiểm tra cấu hình!"
    }

@app.post("/api/telegram/webhook")
async def telegram_webhook(update: Dict[str, Any]):
    """Endpoint Webhook tiếp nhận tin nhắn & sự kiện bấm nút từ Telegram Bot."""
    handled = await handle_telegram_update(update)
    return {"status": "ok", "handled": handled}

@app.api_route("/api/telegram/status", methods=["GET", "POST"])
@app.api_route("/api/telegram/test", methods=["GET", "POST"])
async def test_telegram_connection():
    """
    Endpoint kiểm tra trực tiếp kết nối Telegram Bot và gửi tin nhắn test tới chủ shop.
    Phát hiện và hướng dẫn chi tiết nếu bị lỗi 403 (bị user chặn) hoặc thiếu cấu hình.
    """
    token = settings.TELEGRAM_BOT_TOKEN
    chat_id = settings.TELEGRAM_CHAT_ID

    if not token:
        return {
            "success": False,
            "error": "TELEGRAM_BOT_TOKEN chưa được cấu hình!",
            "solution": "Vui lòng kiểm tra TELEGRAM_BOT_TOKEN trong file .env hoặc trên Render Dashboard."
        }

    # 1. Kiểm tra getMe với Telegram API
    bot_info = {}
    async with httpx.AsyncClient(timeout=10.0) as client:
        try:
            me_res = await client.get(f"https://api.telegram.org/bot{token}/getMe")
            if me_res.status_code == 200:
                bot_info = me_res.json().get("result", {})
            else:
                return {
                    "success": False,
                    "error": f"Token Telegram không hợp lệ hoặc lỗi API ({me_res.status_code})",
                    "details": me_res.text
                }
        except Exception as ex:
            return {
                "success": False,
                "error": f"Không thể kết nối tới api.telegram.org: {ex}"
            }

    if not chat_id:
        return {
            "success": False,
            "bot_username": bot_info.get("username"),
            "bot_name": bot_info.get("first_name"),
            "error": "TELEGRAM_CHAT_ID chưa được cấu hình!",
            "solution": f"Vui lòng mở Telegram, nhắn tin cho @{bot_info.get('username')} để nhận Chat ID của bạn, rồi cấu hình TELEGRAM_CHAT_ID."
        }

    # 2. Thử gửi tin nhắn test tới chat_id
    test_msg = (
        "🔔 <b>[FITMAN TEST] KẾT NỐI TELEGRAM BOT THÀNH CÔNG!</b>\n\n"
        "✅ Facebook Chatbot và Website Fitman đã kết nối thông suốt với Telegram của bạn.\n"
        f"🤖 <b>Bot:</b> @{bot_info.get('username', 'Fitman_chatbot')}\n"
        f"🆔 <b>Chat ID của bạn:</b> <code>{chat_id}</code>\n\n"
        "Khi có khách đặt hàng hoặc khách cần hỗ trợ trên Fanpage, bot sẽ thông báo ngay tại đây! 💪"
    )

    send_url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {
        "chat_id": str(chat_id),
        "text": test_msg,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": REPLY_KEYBOARD
    }

    async with httpx.AsyncClient(timeout=15.0) as client:
        try:
            send_res = await client.post(send_url, json=payload)
            if send_res.status_code == 200:
                return {
                    "success": True,
                    "message": f"Đã gửi tin nhắn test thành công tới Telegram Chat ID {chat_id}!",
                    "bot_username": bot_info.get("username"),
                    "bot_name": bot_info.get("first_name"),
                    "chat_id": chat_id
                }
            elif send_res.status_code == 403:
                return {
                    "success": False,
                    "error_code": 403,
                    "bot_username": bot_info.get("username"),
                    "chat_id": chat_id,
                    "error": "Forbidden: bot was blocked by the user",
                    "solution": f"Bạn đang chặn (hoặc chưa bấm Bắt đầu) bot @{bot_info.get('username')} trên Telegram. Hãy mở Telegram, vào bot @{bot_info.get('username')} (https://t.me/{bot_info.get('username')}) và bấm 'Start' (hoặc 'Khởi động lại') để mở chặn!"
                }
            else:
                return {
                    "success": False,
                    "error_code": send_res.status_code,
                    "bot_username": bot_info.get("username"),
                    "chat_id": chat_id,
                    "error": send_res.text
                }
        except Exception as ex:
            return {
                "success": False,
                "error": f"Lỗi khi gửi tin nhắn test: {ex}"
            }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app.main:app", host=settings.HOST, port=settings.PORT, reload=True, app_dir=os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
