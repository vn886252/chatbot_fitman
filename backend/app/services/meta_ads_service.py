"""
Quản lý quảng cáo Facebook (Meta Marketing API) cho trang /admin/ads.

Cần cấu hình trong .env:
- FB_AD_ACCOUNT_ID: ID tài khoản quảng cáo (ví dụ act_1234567890 hoặc 1234567890)
- FB_ADS_ACCESS_TOKEN: token có quyền ads_read + ads_management
  (nên dùng token System User trong Business Manager để không hết hạn)
- ADMIN_PASSWORD: mật khẩu vào trang quản lý

Tiền tệ VND không có số lẻ nên Meta trả ngân sách/chi phí đúng bằng số đồng.
"""
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from app.config import settings

logger = logging.getLogger(__name__)
ICT = timezone(timedelta(hours=7))

# Hành động "bắt đầu cuộc trò chuyện" trên Messenger trong báo cáo của Meta
MESSAGING_ACTIONS = (
    "onsite_conversion.messaging_conversation_started_7d",
    "onsite_conversion.total_messaging_connection",
)

INSIGHT_FIELDS = "spend,impressions,reach,clicks,ctr,cpc,actions"
DATE_PRESETS = {"today", "yesterday", "last_7d", "last_30d", "this_month", "last_month", "maximum"}


class MetaAdsError(Exception):
    pass


def is_configured() -> bool:
    return bool(settings.FB_AD_ACCOUNT_ID and settings.FB_ADS_ACCESS_TOKEN)


def _account_id() -> str:
    acc = str(settings.FB_AD_ACCOUNT_ID).strip()
    return acc if acc.startswith("act_") else f"act_{acc}"


def _base() -> str:
    return f"https://graph.facebook.com/{settings.FB_GRAPH_VERSION}"


async def _request(method: str, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not is_configured():
        raise MetaAdsError("Chưa cấu hình FB_AD_ACCOUNT_ID và FB_ADS_ACCESS_TOKEN.")
    params = dict(params or {})
    params["access_token"] = settings.FB_ADS_ACCESS_TOKEN
    url = f"{_base()}/{path.lstrip('/')}"
    async with httpx.AsyncClient(timeout=30.0) as client:
        if method == "GET":
            res = await client.get(url, params=params)
        else:
            res = await client.post(url, data=params)
    try:
        data = res.json()
    except Exception:
        raise MetaAdsError(f"Meta trả về lỗi {res.status_code}.")
    if res.status_code != 200 or "error" in data:
        err = data.get("error", {}) if isinstance(data, dict) else {}
        msg = err.get("error_user_msg") or err.get("message") or f"Lỗi {res.status_code}"
        raise MetaAdsError(msg)
    return data


def _count_messages(actions: Optional[List[Dict[str, Any]]]) -> int:
    for key in MESSAGING_ACTIONS:
        for a in actions or []:
            if a.get("action_type") == key:
                try:
                    return int(float(a.get("value", 0)))
                except (TypeError, ValueError):
                    return 0
    return 0


# Lượt mua mà Meta ghi nhận (vd. đơn anh tạo trong hộp thư Business Suite cho khách đến từ quảng cáo tin nhắn)
PURCHASE_ACTIONS = ("omni_purchase", "onsite_conversion.purchase", "purchase", "offsite_conversion.fb_pixel_purchase")


def _count_purchases(actions: Optional[List[Dict[str, Any]]], values: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """Số lượt mua + giá trị mua theo Meta. Lấy loại ưu tiên đầu tiên có trong báo cáo (không cộng trùng)."""
    by_type = {a.get("action_type"): a.get("value") for a in actions or []}
    val_by_type = {a.get("action_type"): a.get("value") for a in values or []}
    key = next((k for k in PURCHASE_ACTIONS if k in by_type), None)
    if key is None:
        # Loại khác có chữ purchase (Meta đổi tên theo thời gian)
        key = next((k for k in by_type if k and "purchase" in k), None)
    def _num(v):
        try:
            return int(float(v or 0))
        except (TypeError, ValueError):
            return 0
    return {
        "meta_purchases": _num(by_type.get(key)) if key else 0,
        "meta_purchase_value": _num(val_by_type.get(key)) if key else 0,
        "purchase_action": key or "",
    }


def _summarize_insight(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    row = ((raw or {}).get("data") or [{}])[0] if raw else {}
    spend = int(float(row.get("spend", 0) or 0))
    messages = _count_messages(row.get("actions"))
    return {
        "spend": spend,
        "impressions": int(row.get("impressions", 0) or 0),
        "reach": int(row.get("reach", 0) or 0),
        "clicks": int(row.get("clicks", 0) or 0),
        "ctr": round(float(row.get("ctr", 0) or 0), 2),
        "cpc": int(float(row.get("cpc", 0) or 0)),
        "messages": messages,
        "cost_per_message": round(spend / messages) if messages else 0,
    }


def _check_preset(date_preset: str) -> str:
    if date_preset not in DATE_PRESETS:
        raise MetaAdsError("Khoảng thời gian không hợp lệ.")
    return date_preset


async def get_account_overview(date_preset: str = "today") -> Dict[str, Any]:
    date_preset = _check_preset(date_preset)
    acc = await _request("GET", _account_id(), {"fields": "name,currency,account_status,amount_spent,balance"})
    ins = await _request("GET", f"{_account_id()}/insights", {"fields": INSIGHT_FIELDS, "date_preset": date_preset})
    return {
        "account": {
            "id": acc.get("id"),
            "name": acc.get("name"),
            "currency": acc.get("currency"),
            "status": acc.get("account_status"),
        },
        "insights": _summarize_insight(ins),
        "date_preset": date_preset,
    }


async def list_campaigns(date_preset: str = "today") -> List[Dict[str, Any]]:
    date_preset = _check_preset(date_preset)
    data = await _request("GET", f"{_account_id()}/campaigns", {
        "fields": (
            "id,name,status,effective_status,objective,daily_budget,lifetime_budget,"
            f"insights.date_preset({date_preset}){{{INSIGHT_FIELDS}}}"
        ),
        "limit": 100,
    })
    campaigns = []
    for c in data.get("data", []):
        campaigns.append({
            "id": c.get("id"),
            "name": c.get("name"),
            "status": c.get("status"),
            "effective_status": c.get("effective_status"),
            "objective": c.get("objective"),
            "daily_budget": int(c["daily_budget"]) if c.get("daily_budget") else None,
            "lifetime_budget": int(c["lifetime_budget"]) if c.get("lifetime_budget") else None,
            "insights": _summarize_insight(c.get("insights")),
        })
    campaigns.sort(key=lambda x: (x["effective_status"] != "ACTIVE", -x["insights"]["spend"]))
    return campaigns


async def list_adsets(campaign_id: str, date_preset: str = "today") -> List[Dict[str, Any]]:
    date_preset = _check_preset(date_preset)
    data = await _request("GET", f"{campaign_id}/adsets", {
        "fields": (
            "id,name,status,effective_status,daily_budget,lifetime_budget,"
            f"insights.date_preset({date_preset}){{{INSIGHT_FIELDS}}}"
        ),
        "limit": 100,
    })
    return [{
        "id": a.get("id"),
        "name": a.get("name"),
        "status": a.get("status"),
        "effective_status": a.get("effective_status"),
        "daily_budget": int(a["daily_budget"]) if a.get("daily_budget") else None,
        "lifetime_budget": int(a["lifetime_budget"]) if a.get("lifetime_budget") else None,
        "insights": _summarize_insight(a.get("insights")),
    } for a in data.get("data", [])]


async def set_status(object_id: str, status: str) -> bool:
    """Bật (ACTIVE) hoặc tạm dừng (PAUSED) chiến dịch / nhóm quảng cáo."""
    if status not in ("ACTIVE", "PAUSED"):
        raise MetaAdsError("Trạng thái chỉ được là ACTIVE hoặc PAUSED.")
    data = await _request("POST", object_id, {"status": status})
    return bool(data.get("success", True))


async def set_daily_budget(object_id: str, amount_vnd: int) -> bool:
    """Đổi ngân sách hằng ngày (VND) của chiến dịch hoặc nhóm quảng cáo."""
    amount_vnd = int(amount_vnd)
    if amount_vnd < 20000:
        raise MetaAdsError("Ngân sách tối thiểu nên từ 20.000đ/ngày.")
    if amount_vnd > 50_000_000:
        raise MetaAdsError("Ngân sách quá lớn, kiểm tra lại số tiền.")
    data = await _request("POST", object_id, {"daily_budget": amount_vnd})
    return bool(data.get("success", True))


async def fetch_daily_spend(since: str, until: str) -> Dict[str, int]:
    """Chi phí quảng cáo theo từng ngày (YYYY-MM-DD -> số tiền) của cả tài khoản."""
    data = await _request("GET", f"{_account_id()}/insights", {
        "fields": "spend",
        "time_range": f'{{"since":"{since}","until":"{until}"}}',
        "time_increment": 1,
        "limit": 100,
    })
    out: Dict[str, int] = {}
    for row in data.get("data", []):
        d = row.get("date_start")
        if d:
            out[d] = int(float(row.get("spend", 0) or 0))
    return out


async def fetch_period_purchases(since: str, until: str) -> Dict[str, Any]:
    """Tổng lượt mua Meta ghi nhận (đơn chủ shop tạo trong hộp thư cho khách đến từ quảng cáo) + tiền quảng cáo
    của cả tài khoản trong khoảng ngày (giờ VN, YYYY-MM-DD). Báo cáo 22h dùng số này vì đơn chốt tay không nằm
    trong orders.json, còn orders.json trên Render bị xoá mỗi lần cập nhật bot."""
    data = await _request("GET", f"{_account_id()}/insights", {
        "fields": "spend,actions,action_values",
        "time_range": f'{{"since":"{since}","until":"{until}"}}',
    })
    row = (data.get("data") or [{}])[0] if data.get("data") else {}
    out = _count_purchases(row.get("actions"), row.get("action_values"))
    out["spend"] = int(float(row.get("spend", 0) or 0))
    out["messages"] = _count_messages(row.get("actions"))
    return out


async def sync_spend_to_reports(days: int = 7) -> Dict[str, int]:
    """
    Kéo chi phí thật từ Meta về file ad_spend.json để báo cáo doanh thu Telegram tính đúng CPA/ROAS.
    Ngày nào đã có số liệu từ Meta thì số nhập tay (/ads) của ngày đó không còn được cộng nữa.
    """
    from app.services.ad_service import load_ad_spends, save_ad_spends

    today = datetime.now(ICT).date()
    since = (today - timedelta(days=max(1, days) - 1)).isoformat()
    daily = await fetch_daily_spend(since, today.isoformat())

    spends = [s for s in load_ad_spends() if not (s.get("source") == "meta_api" and s.get("date") in daily)]
    now_str = datetime.now(ICT).strftime("%Y-%m-%d %H:%M:%S")
    for d, amount in sorted(daily.items()):
        spends.append({
            "id": f"meta_{d}",
            "date": d,
            "amount": amount,
            "post_id": "",
            "campaign_id": "",
            "note": "Đồng bộ tự động từ Meta",
            "source": "meta_api",
            "created_at": now_str,
        })
    save_ad_spends(spends)
    return daily


async def fetch_ad_insights(since: str, until: str) -> List[Dict[str, Any]]:
    """Chi phí + tin nhắn theo TỪNG quảng cáo trong khoảng ngày (kèm chiến dịch, nhóm quảng cáo)."""
    rows: List[Dict[str, Any]] = []
    params: Optional[Dict[str, Any]] = {
        "level": "ad",
        "fields": "campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,spend,impressions,clicks,actions,action_values",
        "time_range": f'{{"since":"{since}","until":"{until}"}}',
        "limit": 200,
    }
    path = f"{_account_id()}/insights"
    for _ in range(10):  # tối đa 10 trang
        data = await _request("GET", path, params)
        for r in data.get("data", []):
            rows.append({
                "campaign_id": r.get("campaign_id", ""),
                "campaign_name": r.get("campaign_name", ""),
                "adset_id": r.get("adset_id", ""),
                "adset_name": r.get("adset_name", ""),
                "ad_id": r.get("ad_id", ""),
                "ad_name": r.get("ad_name", ""),
                "spend": int(float(r.get("spend", 0) or 0)),
                "impressions": int(r.get("impressions", 0) or 0),
                "clicks": int(r.get("clicks", 0) or 0),
                "messages": _count_messages(r.get("actions")),
                **_count_purchases(r.get("actions"), r.get("action_values")),
            })
        after = ((data.get("paging") or {}).get("cursors") or {}).get("after")
        if not after or not (data.get("paging") or {}).get("next"):
            break
        params = dict(params, after=after)
    return rows


_AD_LOOKUP_CACHE: Dict[str, Dict[str, str]] = {}


async def lookup_ad(ad_id: str) -> Dict[str, str]:
    """Tra quảng cáo thuộc chiến dịch nào (dùng cho đơn Messenger chỉ biết ad_id)."""
    ad_id = str(ad_id or "").strip()
    if not ad_id:
        return {}
    if ad_id in _AD_LOOKUP_CACHE:
        return _AD_LOOKUP_CACHE[ad_id]
    try:
        d = await _request("GET", ad_id, {"fields": "name,adset_id,campaign_id,campaign{name},adset{name}"})
        info = {
            "ad_id": ad_id,
            "ad_name": d.get("name", ""),
            "adset_id": d.get("adset_id", ""),
            "adset_name": (d.get("adset") or {}).get("name", ""),
            "campaign_id": d.get("campaign_id", ""),
            "campaign_name": (d.get("campaign") or {}).get("name", ""),
        }
    except Exception as e:
        logger.warning(f"Could not look up ad {ad_id}: {e}")
        info = {}
    _AD_LOOKUP_CACHE[ad_id] = info
    return info
