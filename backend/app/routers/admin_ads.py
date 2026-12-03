"""
API cho trang quản lý quảng cáo /admin/ads.
Mọi endpoint cần header X-Admin-Password khớp ADMIN_PASSWORD trong .env.
Chưa đặt ADMIN_PASSWORD thì trang bị khoá hoàn toàn.
"""
import hmac
import logging
from typing import Optional

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from app.config import settings
from app.services import meta_ads_service as ads

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin/ads", tags=["admin-ads"])


def _require_admin(password: Optional[str]) -> None:
    expected = settings.ADMIN_PASSWORD or ""
    if not expected:
        raise HTTPException(status_code=403, detail="Chưa đặt ADMIN_PASSWORD trong .env nên trang quản lý đang khoá.")
    if not password or not hmac.compare_digest(password, expected):
        raise HTTPException(status_code=401, detail="Sai mật khẩu.")


def _wrap_error(e: Exception) -> HTTPException:
    if isinstance(e, ads.MetaAdsError):
        return HTTPException(status_code=400, detail=str(e))
    logger.error(f"Admin ads error: {e}", exc_info=True)
    return HTTPException(status_code=500, detail="Lỗi máy chủ khi gọi Facebook.")


@router.get("/status")
async def status(x_admin_password: Optional[str] = Header(default=None)):
    _require_admin(x_admin_password)
    return {"configured": ads.is_configured(), "graph_version": settings.FB_GRAPH_VERSION}


@router.get("/overview")
async def overview(date_preset: str = "today", x_admin_password: Optional[str] = Header(default=None)):
    _require_admin(x_admin_password)
    try:
        return await ads.get_account_overview(date_preset)
    except Exception as e:
        raise _wrap_error(e)


@router.get("/campaigns")
async def campaigns(date_preset: str = "today", x_admin_password: Optional[str] = Header(default=None)):
    _require_admin(x_admin_password)
    try:
        return {"campaigns": await ads.list_campaigns(date_preset)}
    except Exception as e:
        raise _wrap_error(e)


@router.get("/campaigns/{campaign_id}/adsets")
async def adsets(campaign_id: str, date_preset: str = "today", x_admin_password: Optional[str] = Header(default=None)):
    _require_admin(x_admin_password)
    try:
        return {"adsets": await ads.list_adsets(campaign_id, date_preset)}
    except Exception as e:
        raise _wrap_error(e)


class StatusBody(BaseModel):
    status: str


class BudgetBody(BaseModel):
    daily_budget: int


@router.post("/objects/{object_id}/status")
async def change_status(object_id: str, body: StatusBody, x_admin_password: Optional[str] = Header(default=None)):
    _require_admin(x_admin_password)
    try:
        ok = await ads.set_status(object_id, body.status.upper())
        logger.info(f"[Admin Ads] {object_id} -> {body.status.upper()}")
        return {"success": ok}
    except Exception as e:
        raise _wrap_error(e)


@router.post("/objects/{object_id}/budget")
async def change_budget(object_id: str, body: BudgetBody, x_admin_password: Optional[str] = Header(default=None)):
    _require_admin(x_admin_password)
    try:
        ok = await ads.set_daily_budget(object_id, body.daily_budget)
        logger.info(f"[Admin Ads] {object_id} daily_budget -> {body.daily_budget}")
        return {"success": ok}
    except Exception as e:
        raise _wrap_error(e)


@router.post("/sync-spend")
async def sync_spend(days: int = 7, x_admin_password: Optional[str] = Header(default=None)):
    _require_admin(x_admin_password)
    try:
        daily = await ads.sync_spend_to_reports(days)
        return {"success": True, "days": daily}
    except Exception as e:
        raise _wrap_error(e)


@router.get("/performance")
async def performance(period: str = "today", x_admin_password: Optional[str] = Header(default=None)):
    """Chi phí ads so với đơn hàng thật của shop (CPA, ROAS) theo kỳ: today | week | month."""
    _require_admin(x_admin_password)
    from app.services.order_service import get_period_summary
    from app.services.ad_service import calculate_ad_performance
    summary = get_period_summary(period)
    perf = calculate_ad_performance(summary.get("orders", []), summary["start_date"], summary["end_date"])
    perf["period"] = summary.get("period_type")
    return perf


@router.get("/attribution")
async def attribution(period: str = "week", x_admin_password: Optional[str] = Header(default=None)):
    """Đơn hàng thật theo từng chiến dịch / quảng cáo: ai mua, bao nhiêu tiền, CPA, ROAS."""
    _require_admin(x_admin_password)
    from app.services.ad_attribution import build_attribution
    try:
        return await build_attribution(period)
    except Exception as e:
        raise _wrap_error(e)
