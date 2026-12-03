"""
Ghép ĐƠN HÀNG THẬT với QUẢNG CÁO FACEBOOK: đơn nào, ai mua, bao nhiêu tiền, đến từ quảng cáo nào,
và mỗi chiến dịch / quảng cáo tốn bao nhiêu tiền trên mỗi đơn (CPA), thu về bao nhiêu (ROAS).

Nguồn của đơn:
- Đơn Messenger: khách bấm quảng cáo "Gửi tin nhắn" → Facebook gửi ad_id qua webhook.
- Đơn Website: khách bấm link quảng cáo có tham số URL (UTM + fm_cid/fm_asid/fm_aid) → trình duyệt ghi lại.
"""
import logging
from typing import Any, Dict, List

from app.services import meta_ads_service as ads
from app.services.order_service import get_period_summary

logger = logging.getLogger(__name__)


def _key(campaign_id: str, campaign_name: str) -> str:
    return campaign_id or f"name:{(campaign_name or 'Không rõ chiến dịch').strip().lower()}"


async def build_attribution(period: str = "week") -> Dict[str, Any]:
    summary = get_period_summary(period)
    start, end = summary["start_date"], summary["end_date"]
    orders = summary.get("orders", [])

    # 1. Chi phí thật theo từng quảng cáo từ Meta (nếu đã kết nối)
    ad_rows: List[Dict[str, Any]] = []
    meta_error = ""
    if ads.is_configured():
        try:
            ad_rows = await ads.fetch_ad_insights(start, end)
        except Exception as e:
            meta_error = str(e)
            logger.warning(f"Attribution: could not fetch ad insights: {e}")

    ad_index = {r["ad_id"]: r for r in ad_rows if r.get("ad_id")}

    campaigns: Dict[str, Dict[str, Any]] = {}
    ads_map: Dict[str, Dict[str, Any]] = {}

    def camp_bucket(cid: str, cname: str) -> Dict[str, Any]:
        k = _key(cid, cname)
        if k not in campaigns:
            campaigns[k] = {"campaign_id": cid, "campaign_name": cname or "Không rõ chiến dịch",
                            "spend": 0, "messages": 0, "orders": 0, "revenue": 0,
                            "meta_purchases": 0, "meta_purchase_value": 0}
        elif cname and campaigns[k]["campaign_name"] == "Không rõ chiến dịch":
            campaigns[k]["campaign_name"] = cname
        return campaigns[k]

    def ad_bucket(aid: str, info: Dict[str, Any]) -> Dict[str, Any]:
        k = aid or f"name:{info.get('ad_name') or info.get('campaign_name') or '?'}"
        if k not in ads_map:
            ads_map[k] = {"ad_id": aid, "ad_name": info.get("ad_name") or "(không rõ tên)",
                          "adset_name": info.get("adset_name", ""), "campaign_name": info.get("campaign_name", ""),
                          "campaign_id": info.get("campaign_id", ""),
                          "spend": 0, "messages": 0, "orders": 0, "revenue": 0,
                          "meta_purchases": 0, "meta_purchase_value": 0}
        return ads_map[k]

    for r in ad_rows:
        c = camp_bucket(r["campaign_id"], r["campaign_name"])
        c["spend"] += r["spend"]
        c["messages"] += r["messages"]
        a = ad_bucket(r["ad_id"], r)
        a["spend"] += r["spend"]
        a["messages"] += r["messages"]
        for b in (c, a):
            b["meta_purchases"] += r.get("meta_purchases", 0)
            b["meta_purchase_value"] += r.get("meta_purchase_value", 0)

    # 2. Gắn từng đơn có nguồn quảng cáo vào chiến dịch / quảng cáo
    attributed_orders: List[Dict[str, Any]] = []
    organic_orders = 0
    organic_revenue = 0
    for o in orders:
        src = o.get("ad_source")
        amount = int(o.get("tong_tien", 0) or 0)
        if not isinstance(src, dict):
            organic_orders += 1
            organic_revenue += amount
            continue
        ad_id = str(src.get("ad_id") or "").strip()
        info: Dict[str, Any] = dict(ad_index.get(ad_id) or {})
        if ad_id and not info and ads.is_configured():
            info = await ads.lookup_ad(ad_id)
        campaign_id = info.get("campaign_id") or str(src.get("campaign_id") or "")
        campaign_name = info.get("campaign_name") or src.get("campaign") or src.get("utm_campaign") or ""
        ad_name = info.get("ad_name") or src.get("ad_name") or src.get("utm_content") or ""

        c = camp_bucket(campaign_id, campaign_name)
        c["orders"] += 1
        c["revenue"] += amount
        if ad_id or ad_name:
            a = ad_bucket(ad_id, {**info, "ad_name": ad_name, "campaign_name": campaign_name, "campaign_id": campaign_id})
            a["orders"] += 1
            a["revenue"] += amount

        attributed_orders.append({
            "id": o.get("id"),
            "date": o.get("date"),
            "created_at": o.get("created_at"),
            "customer": o.get("ten_khach_hang"),
            "phone": o.get("so_dien_thoai"),
            "amount": amount,
            "items": o.get("danh_sach_mon", []),
            "channel": src.get("channel") or "messenger",
            "campaign_name": campaign_name or "Không rõ chiến dịch",
            "ad_name": ad_name,
            "ad_id": ad_id,
        })

    def finish(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for r in rows:
            r["cpa"] = round(r["spend"] / r["orders"]) if r["orders"] else None
            r["roas"] = round(r["revenue"] / r["spend"], 2) if r["spend"] else None
            r["cost_per_message"] = round(r["spend"] / r["messages"]) if r["messages"] else None
            r["close_rate"] = round(100 * r["orders"] / r["messages"], 1) if r["messages"] else None
            # Theo số mua Meta ghi nhận (đơn tạo trong hộp thư Business Suite)
            r["meta_cpa"] = round(r["spend"] / r["meta_purchases"]) if r.get("meta_purchases") else None
        return sorted(rows, key=lambda x: (-x["revenue"], -x["spend"]))

    total_spend = sum(c["spend"] for c in campaigns.values())
    ad_revenue = sum(o["amount"] for o in attributed_orders)
    attributed_orders.sort(key=lambda x: x.get("created_at") or "", reverse=True)

    return {
        "period": summary.get("period_type"),
        "start_date": start,
        "end_date": end,
        "meta_connected": ads.is_configured() and not meta_error,
        "meta_error": meta_error,
        "totals": {
            "orders": len(orders),
            "revenue": int(summary.get("total_revenue", 0) or 0),
            "ad_orders": len(attributed_orders),
            "ad_revenue": ad_revenue,
            "organic_orders": organic_orders,
            "organic_revenue": organic_revenue,
            "ad_spend": total_spend,
            "cpa": round(total_spend / len(attributed_orders)) if attributed_orders and total_spend else None,
            "roas": round(ad_revenue / total_spend, 2) if total_spend else None,
            "meta_purchases": sum(c["meta_purchases"] for c in campaigns.values()),
            "meta_purchase_value": sum(c["meta_purchase_value"] for c in campaigns.values()),
        },
        "campaigns": finish(list(campaigns.values())),
        "ads": finish(list(ads_map.values())),
        "orders": attributed_orders,
    }
