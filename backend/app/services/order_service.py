import os
import re
import json
import uuid
import logging
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, Dict, Any, List

logger = logging.getLogger(__name__)

# File lưu đơn hàng tại backend/app/data/orders.json
from app.storage import data_file
ORDERS_FILE = data_file("orders.json")
ICT = timezone(timedelta(hours=7))


def _get_ict_now() -> datetime:
    """Lấy thời gian hiện tại theo múi giờ Việt Nam (UTC+7)."""
    return datetime.now(timezone.utc).astimezone(ICT)


_WEB_AD_FIELDS = (
    "utm_source", "utm_medium", "utm_campaign", "utm_content", "utm_term",
    "campaign_id", "adset_id", "ad_id", "fbclid", "landing_page", "first_seen"
)


def clean_web_ad_source(raw: dict) -> Optional[dict]:
    """Làm sạch thông tin nguồn quảng cáo gửi từ website. Trả None nếu không phải khách từ quảng cáo."""
    if not isinstance(raw, dict):
        return None
    src = {k: str(raw.get(k) or "").strip()[:200] for k in _WEB_AD_FIELDS if raw.get(k)}
    if not (src.get("campaign_id") or src.get("ad_id") or src.get("utm_campaign") or src.get("fbclid")):
        return None
    src["channel"] = "website"
    src["campaign"] = src.get("utm_campaign") or "Quảng cáo Facebook"
    if src.get("utm_content"):
        src["ad_name"] = src["utm_content"]
    if src.get("utm_term"):
        src["adset_name"] = src["utm_term"]
    src.setdefault("post_id", "")
    return src


def save_order(order_data: dict) -> dict:
    """
    Lưu đơn hàng mới vào file orders.json.
    order_data gồm:
      - ten_khach_hang: str
      - danh_sach_mon: list[str] hoặc str
      - so_luong: int
      - tong_tien: int
      - so_dien_thoai: str
      - dia_chi: str
      - sender_id: Optional[str]
    """
    ORDERS_FILE.parent.mkdir(parents=True, exist_ok=True)

    orders = []
    if ORDERS_FILE.exists():
        try:
            with open(ORDERS_FILE, "r", encoding="utf-8") as f:
                orders = json.load(f)
        except Exception as e:
            logger.error(f"Error reading orders file: {e}")
            orders = []

    now = _get_ict_now()
    date_str = now.strftime("%Y-%m-%d")
    force_new = bool(order_data.get("force_new", False))
    sender_id = str(order_data.get("sender_id") or "").strip()

    # Làm sạch tên khách hàng: chống bịa tên mẫu
    raw_name = str(order_data.get("ten_khach_hang") or "").strip()
    hallucinated_names = [
        "nguyễn văn a", "nguyễn văn tuấn", "trần văn test", "anh nam",
        "anh tuấn", "anh hùng", "anh minh", "nguyễn văn b", "test", ""
    ]
    if raw_name.lower() in hallucinated_names or not raw_name:
        clean_name = "Khách hàng"
    else:
        clean_name = raw_name

    # Làm sạch địa chỉ: chống bịa địa chỉ mẫu (như 123 Lê Lợi...)
    raw_addr = str(order_data.get("dia_chi") or "").strip()
    hallucinated_addrs = [
        "123 lê lợi", "123 đường lê lợi", "123 abc", "123 đường abc",
        "địa chỉ bạn đã cung cấp", "địa chỉ khách cung cấp", "địa chỉ của anh", ""
    ]
    if not force_new and (raw_addr.lower() in hallucinated_addrs or not raw_addr):
        clean_addr = "Chưa có địa chỉ cụ thể"
    elif not raw_addr:
        clean_addr = "Địa chỉ nhận hàng (cập nhật sau)" if force_new else "Chưa có địa chỉ cụ thể"
    else:
        clean_addr = raw_addr

    # Làm sạch SĐT
    clean_phone = re.sub(r'\D', '', str(order_data.get("so_dien_thoai") or "")).strip()

    # Kiểm tra xem có đơn hàng trùng khớp trong ngày không (trừ khi yêu cầu force_new)
    existing_order = None
    if not force_new:
        for o in orders:
            if o.get("date") != date_str:
                continue
            # Kiểm tra sender_id nếu cả 2 đều có
            if sender_id and o.get("sender_id") == sender_id:
                existing_order = o
                break
            # Kiểm tra SĐT nếu cả 2 đều có SĐT hợp lệ
            o_phone = re.sub(r'\D', '', o.get("so_dien_thoai", "")).strip()
            if clean_phone and o_phone == clean_phone:
                existing_order = o
                break

    danh_sach_mon = order_data.get("danh_sach_mon", [])
    if isinstance(danh_sach_mon, str):
        danh_sach_mon = [danh_sach_mon]

    try:
        so_luong = int(order_data.get("so_luong", len(danh_sach_mon) or 1))
    except Exception:
        so_luong = len(danh_sach_mon) or 1

    try:
        tong_tien = int(order_data.get("tong_tien", 0))
    except Exception:
        tong_tien = 0

    # Nếu đã có đơn hàng trong ngày, cập nhật đơn hàng đó
    if existing_order:
        logger.info(f"Cập nhật đơn hàng đã tồn tại: {existing_order['id']}")

        # Cập nhật các trường
        existing_order["danh_sach_mon"] = danh_sach_mon
        existing_order["so_luong"] = so_luong
        existing_order["tong_tien"] = tong_tien
        existing_order["updated_at"] = now.strftime("%Y-%m-%d %H:%M:%S")
        existing_order["is_updated"] = True
        if "phuong_thuc_thanh_toan" in order_data:
            existing_order["phuong_thuc_thanh_toan"] = order_data["phuong_thuc_thanh_toan"]
        if "items_detail" in order_data:
            existing_order["items_detail"] = order_data["items_detail"]
        if "ghi_chu" in order_data:
            existing_order["ghi_chu"] = order_data["ghi_chu"]

        # Cập nhật thông tin nếu có
        if clean_name != "Khách hàng":
            existing_order["ten_khach_hang"] = clean_name
        if clean_phone and clean_phone != "":
            existing_order["so_dien_thoai"] = str(order_data.get("so_dien_thoai") or "").strip()
        if clean_addr != "Chưa có địa chỉ cụ thể":
            existing_order["dia_chi"] = clean_addr

        # Lưu lại vào file
        try:
            with open(ORDERS_FILE, "w", encoding="utf-8") as f:
                json.dump(orders, f, ensure_ascii=False, indent=2)
            logger.info(f"Order updated successfully: {existing_order['id']}")

            # Tự động cập nhật thông tin khách hàng vào customers.json
            sid = str(existing_order.get("sender_id") or "").strip()
            if sid:
                try:
                    from app.services.customer_service import save_customer_profile
                    save_customer_profile(
                        sid,
                        ten_khach_hang=existing_order["ten_khach_hang"],
                        so_dien_thoai=existing_order["so_dien_thoai"],
                        dia_chi=existing_order["dia_chi"]
                    )
                except Exception as ex:
                    logger.warning(f"Error auto-updating customer profile: {ex}")

        except Exception as e:
            logger.error(f"Error writing orders file: {e}")

        return existing_order

    # Nếu chưa có đơn hàng, tạo mới
    today_orders = [o for o in orders if o.get("date") == date_str]
    order_number_today = len(today_orders) + 1
    order_id = f"ORD-{now.strftime('%y%m%d')}-{order_number_today:03d}"

    # Kiểm tra tính hợp lệ của đơn hàng trước khi tạo
    if tong_tien < 100000 or len(clean_phone) < 10 or (clean_addr == "Chưa có địa chỉ cụ thể" and not force_new):
        logger.warning(f"Từ chối lưu đơn hàng không hợp lệ: tiền={tong_tien}, SĐT={clean_phone}, địa chỉ={clean_addr}")
        return None

    # Kiểm tra xem khách hàng có nguồn từ quảng cáo không
    sid = str(order_data.get("sender_id") or "").strip()
    ad_source = None
    if sid:
        try:
            from app.services.customer_service import get_customer_profile
            prof = get_customer_profile(sid)
            if prof and (prof.get("ad_campaign_name") or prof.get("ad_id") or prof.get("ad_ref") or prof.get("ad_post_id") or prof.get("post_id")):
                post_id = str(prof.get("ad_post_id") or prof.get("post_id") or "").strip()
                ad_source = {
                    "channel": "messenger",
                    "campaign": prof.get("meta_campaign_name") or prof.get("ad_campaign_name") or "Quảng cáo Facebook",
                    "post_id": post_id,
                    "ad_id": prof.get("ad_id", ""),
                    "ad_name": prof.get("ad_name", ""),
                    "adset_name": prof.get("adset_name", ""),
                    "ad_ref": prof.get("ad_ref", ""),
                    "ad_models": prof.get("ad_models", [])
                }
        except Exception:
            pass

    # Đơn đặt trên website: nguồn quảng cáo do trình duyệt ghi lại từ link quảng cáo (UTM)
    if not ad_source and isinstance(order_data.get("ad_source"), dict):
        ad_source = clean_web_ad_source(order_data["ad_source"])

    order = {
        "id": order_id,
        "order_number_today": order_number_today,
        "created_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "date": date_str,
        "ten_khach_hang": clean_name,
        "danh_sach_mon": danh_sach_mon,
        "so_luong": so_luong,
        "tong_tien": tong_tien,
        "so_dien_thoai": str(order_data.get("so_dien_thoai") or "").strip(),
        "dia_chi": clean_addr,
        "sender_id": sid,
        "is_updated": False,
        "phuong_thuc_thanh_toan": order_data.get("phuong_thuc_thanh_toan", "COD"),
        "items_detail": order_data.get("items_detail", []),
        "ghi_chu": str(order_data.get("ghi_chu") or "").strip(),
        "trang_thai": str(order_data.get("trang_thai") or "Đã tiếp nhận")
    }
    if ad_source:
        order["ad_source"] = ad_source
    # Giữ lại thông tin đơn in áo tự thiết kế (màu, size, vị trí in, ảnh in)
    if order_data.get("loai_don"):
        order["loai_don"] = order_data["loai_don"]
    if order_data.get("custom_details"):
        order["custom_details"] = order_data["custom_details"]

    orders.append(order)

    try:
        with open(ORDERS_FILE, "w", encoding="utf-8") as f:
            json.dump(orders, f, ensure_ascii=False, indent=2)
        logger.info(f"Order saved successfully: {order_id} for {order['ten_khach_hang']}")

        # Tự động cập nhật thông tin khách hàng vào customers.json
        sid = str(order.get("sender_id") or "").strip()
        if sid:
            try:
                from app.services.customer_service import save_customer_profile
                save_customer_profile(
                    sid,
                    ten_khach_hang=clean_name,
                    so_dien_thoai=str(order_data.get("so_dien_thoai") or "").strip(),
                    dia_chi=clean_addr
                )
            except Exception as ex:
                logger.warning(f"Error auto-updating customer profile: {ex}")

    except Exception as e:
        logger.error(f"Error writing orders file: {e}")

    return order


def get_daily_summary(target_date: Optional[str] = None) -> dict:
    """
    Tính tổng kết doanh thu và danh sách đơn theo ngày (mặc định hôm nay ICT).
    """
    if not target_date:
        now = _get_ict_now()
        target_date = now.strftime("%Y-%m-%d")

    orders = []
    if ORDERS_FILE.exists():
        try:
            with open(ORDERS_FILE, "r", encoding="utf-8") as f:
                orders = json.load(f)
        except Exception as e:
            logger.error(f"Error reading orders file: {e}")
            orders = []

    daily_orders = [o for o in orders if o.get("date") == target_date]

    total_items = sum(o.get("so_luong", 0) for o in daily_orders)
    total_revenue = sum(o.get("tong_tien", 0) for o in daily_orders)
    total_orders = len(daily_orders)

    return {
        "date": target_date,
        "total_orders": total_orders,
        "total_items": total_items,
        "total_revenue": total_revenue,
        "orders": daily_orders
    }


def get_period_summary(period_type: str = "today") -> dict:
    """
    Tính tổng kết doanh thu và danh sách đơn theo khoảng thời gian:
    - 'today': hôm nay
    - 'week': 7 ngày gần nhất (từ today - 6 ngày đến today)
    - 'month': tháng này (từ ngày 01 đến hôm nay)
    """
    now = _get_ict_now()
    today_str = now.strftime("%Y-%m-%d")

    orders = []
    if ORDERS_FILE.exists():
        try:
            with open(ORDERS_FILE, "r", encoding="utf-8") as f:
                orders = json.load(f)
        except Exception as e:
            logger.error(f"Error reading orders file: {e}")
            orders = []

    period_type = str(period_type or "today").lower()

    if period_type in ("today", "hom nay", "hôm nay"):
        start_date = today_str
        end_date = today_str
        filtered_orders = [o for o in orders if o.get("date") == today_str]
        normalized_period = "today"
    elif period_type in ("week", "tuan", "tuần", "7 ngày", "1 tuần"):
        start_date = (now - timedelta(days=6)).strftime("%Y-%m-%d")
        end_date = today_str
        filtered_orders = [o for o in orders if start_date <= str(o.get("date", "")) <= end_date]
        normalized_period = "week"
    elif period_type in ("month", "thang", "tháng", "1 tháng", "tháng này"):
        start_date = now.strftime("%Y-%m-01")
        end_date = today_str
        filtered_orders = [o for o in orders if start_date <= str(o.get("date", "")) <= end_date]
        normalized_period = "month"
    else:
        start_date = today_str
        end_date = today_str
        filtered_orders = [o for o in orders if o.get("date") == today_str]
        normalized_period = "today"

    total_orders = len(filtered_orders)
    total_items = sum(o.get("so_luong", 0) for o in filtered_orders)
    total_revenue = sum(o.get("tong_tien", 0) for o in filtered_orders)

    daily_breakdown = {}
    for o in filtered_orders:
        d = str(o.get("date", ""))
        if not d:
            continue
        if d not in daily_breakdown:
            daily_breakdown[d] = {"orders": 0, "revenue": 0, "items": 0}
        daily_breakdown[d]["orders"] += 1
        daily_breakdown[d]["revenue"] += o.get("tong_tien", 0)
        daily_breakdown[d]["items"] += o.get("so_luong", 0)

    sorted_daily_breakdown = dict(sorted(daily_breakdown.items()))

    return {
        "period_type": normalized_period,
        "start_date": start_date,
        "end_date": end_date,
        "total_orders": total_orders,
        "total_items": total_items,
        "total_revenue": total_revenue,
        "daily_breakdown": sorted_daily_breakdown,
        "orders": filtered_orders
    }


def get_order_by_id(order_id: str) -> Optional[dict]:
    """Tìm đơn hàng theo mã order_id để hiển thị thông tin tracking trên trang Cảm ơn."""
    if not ORDERS_FILE.exists():
        return None
    try:
        with open(ORDERS_FILE, "r", encoding="utf-8") as f:
            orders = json.load(f)
        target = str(order_id).strip().upper()
        for o in orders:
            if str(o.get("id", "")).strip().upper() == target:
                return o
    except Exception as e:
        logger.error(f"Error finding order by id {order_id}: {e}")
    return None
