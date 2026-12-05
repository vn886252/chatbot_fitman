import sys
import os
from unittest.mock import AsyncMock, patch, MagicMock
import pytest
from starlette.testclient import TestClient

# Add backend directory to sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings
from app.main import app
from app.services.order_service import get_period_summary
from app.services.telegram_service import (
    format_period_report,
    handle_telegram_update,
    send_period_report,
    send_telegram_menu,
    answer_callback_query,
    REPLY_KEYBOARD,
    INLINE_KEYBOARD
)


def test_get_period_summary_empty():
    """Kiểm tra get_period_summary khi chưa có đơn hàng nào."""
    from pathlib import Path
    with patch("app.services.order_service.ORDERS_FILE", Path("non_existent_orders.json")):
        res_today = get_period_summary("today")
        assert res_today["period_type"] == "today"
        assert "start_date" in res_today
        assert "end_date" in res_today
        assert isinstance(res_today["orders"], list)
        assert res_today["total_orders"] == 0

        res_week = get_period_summary("week")
        assert res_week["period_type"] == "week"
        assert res_week["total_orders"] == 0

        res_month = get_period_summary("month")
        assert res_month["period_type"] == "month"
        assert res_month["total_orders"] == 0


def test_get_period_summary_with_mock_orders():
    """Kiểm tra get_period_summary với danh sách đơn giả lập."""
    mock_orders = [
        {
            "id": "ORD-1",
            "date": "2026-09-18",
            "ten_khach_hang": "Anh Nam",
            "so_luong": 2,
            "tong_tien": 300000,
            "so_dien_thoai": "0912345678"
        },
        {
            "id": "ORD-2",
            "date": "2026-09-18",
            "ten_khach_hang": "Anh Tuấn",
            "so_luong": 3,
            "tong_tien": 400000,
            "so_dien_thoai": "0987654321"
        }
    ]

    with patch("app.services.order_service.ORDERS_FILE") as mock_path, \
         patch("app.services.order_service._get_ict_now") as mock_now, \
         patch("json.load", return_value=mock_orders):
        mock_path.exists.return_value = True
        mock_dt = MagicMock()
        mock_dt.strftime.side_effect = lambda fmt: "2026-09-18" if "%Y-%m-%d" in fmt else "2026-09-01"
        mock_now.return_value = mock_dt

        summary = get_period_summary("today")
        assert summary["total_orders"] == 2
        assert summary["total_items"] == 5
        assert summary["total_revenue"] == 700000
        assert len(summary["orders"]) == 2
        assert "2026-09-18" in summary["daily_breakdown"]
        assert summary["daily_breakdown"]["2026-09-18"]["revenue"] == 700000


def test_format_period_report_today_empty_and_with_orders():
    """Kiểm tra format HTML báo cáo hôm nay khi rỗng và khi có đơn."""
    # Empty
    empty_summary = {
        "period_type": "today",
        "start_date": "2026-09-18",
        "end_date": "2026-09-18",
        "total_orders": 0,
        "total_items": 0,
        "total_revenue": 0,
        "daily_breakdown": {},
        "orders": []
    }
    html_empty = format_period_report(empty_summary)
    assert "BÁO CÁO DOANH THU HÔM NAY" in html_empty
    assert "0" in html_empty
    assert "bot chưa tự lên đơn nào" in html_empty

    # With orders
    filled_summary = {
        "period_type": "today",
        "start_date": "2026-09-18",
        "end_date": "2026-09-18",
        "total_orders": 1,
        "total_items": 2,
        "total_revenue": 300000,
        "daily_breakdown": {"2026-09-18": {"orders": 1, "items": 2, "revenue": 300000}},
        "orders": [
            {
                "id": "ORD-1",
                "ten_khach_hang": "Anh Nam",
                "so_dien_thoai": "0912345678",
                "so_luong": 2,
                "tong_tien": 300000
            }
        ]
    }
    html_filled = format_period_report(filled_summary)
    assert "300.000đ" in html_filled
    assert "Anh Nam" in html_filled
    assert "0912345678" in html_filled


def test_format_period_report_week_and_month():
    """Kiểm tra format HTML báo cáo 7 ngày và tháng này."""
    week_summary = {
        "period_type": "week",
        "start_date": "2026-09-12",
        "end_date": "2026-09-18",
        "total_orders": 3,
        "total_items": 7,
        "total_revenue": 960000,
        "daily_breakdown": {
            "2026-09-17": {"orders": 1, "items": 2, "revenue": 300000},
            "2026-09-18": {"orders": 2, "items": 5, "revenue": 660000}
        },
        "orders": []
    }
    html_week = format_period_report(week_summary)
    assert "TỔNG KẾT DOANH THU 7 NGÀY QUA" in html_week
    assert "960.000đ" in html_week
    assert "2026-09-17" in html_week
    assert "2026-09-18" in html_week

    month_summary = {
        "period_type": "month",
        "start_date": "2026-09-01",
        "end_date": "2026-09-18",
        "total_orders": 5,
        "total_items": 12,
        "total_revenue": 1600000,
        "daily_breakdown": {
            "2026-09-10": {"orders": 2, "items": 5, "revenue": 640000}
        },
        "orders": []
    }
    html_month = format_period_report(month_summary)
    assert "TỔNG KẾT DOANH THU THÁNG NÀY" in html_month
    assert "1.600.000đ" in html_month


@pytest.mark.asyncio
async def test_handle_telegram_update_unauthorized():
    """Chặn tin nhắn hoặc callback query từ người lạ (khác TELEGRAM_CHAT_ID)."""
    update_msg = {
        "message": {
            "chat": {"id": 999999999},
            "text": "hôm nay"
        }
    }
    res = await handle_telegram_update(update_msg)
    assert res is False

    update_cb = {
        "callback_query": {
            "id": "cb_stranger",
            "data": "report_today",
            "from": {"id": 999999999}
        }
    }
    with patch("app.services.telegram_service.answer_callback_query", new_callable=AsyncMock) as mock_ans:
        res_cb = await handle_telegram_update(update_cb)
        assert res_cb is False
        mock_ans.assert_called_once_with("cb_stranger")


@pytest.mark.asyncio
async def test_handle_telegram_update_text_commands():
    """Xử lý đúng các lệnh tin nhắn từ admin."""
    admin_id = settings.TELEGRAM_CHAT_ID

    with patch("app.services.telegram_service.send_period_report", new_callable=AsyncMock) as mock_report, \
         patch("app.services.telegram_service.send_telegram_menu", new_callable=AsyncMock) as mock_menu:
        mock_report.return_value = True
        mock_menu.return_value = True

        # Test "hôm nay"
        await handle_telegram_update({"message": {"chat": {"id": admin_id}, "text": "hôm nay"}})
        mock_report.assert_called_with(str(admin_id), "today")

        # Test "/today"
        await handle_telegram_update({"message": {"chat": {"id": admin_id}, "text": "/today"}})
        mock_report.assert_called_with(str(admin_id), "today")

        # Test "7 ngày"
        await handle_telegram_update({"message": {"chat": {"id": admin_id}, "text": "7 ngày"}})
        mock_report.assert_called_with(str(admin_id), "week")

        # Test "1 tuần"
        await handle_telegram_update({"message": {"chat": {"id": admin_id}, "text": "1 tuần"}})
        mock_report.assert_called_with(str(admin_id), "week")

        # Test "tháng này"
        await handle_telegram_update({"message": {"chat": {"id": admin_id}, "text": "tháng này"}})
        mock_report.assert_called_with(str(admin_id), "month")

        # Test "/start" -> mở menu
        await handle_telegram_update({"message": {"chat": {"id": admin_id}, "text": "/start"}})
        mock_menu.assert_called_with(str(admin_id))


@pytest.mark.asyncio
async def test_handle_telegram_update_callback_queries():
    """Xử lý đúng khi admin bấm các nút Inline."""
    admin_id = settings.TELEGRAM_CHAT_ID

    with patch("app.services.telegram_service.answer_callback_query", new_callable=AsyncMock) as mock_ans, \
         patch("app.services.telegram_service.send_period_report", new_callable=AsyncMock) as mock_report:
        mock_ans.return_value = True
        mock_report.return_value = True

        # Click "report_today"
        await handle_telegram_update({
            "callback_query": {
                "id": "cb_1",
                "data": "report_today",
                "from": {"id": admin_id}
            }
        })
        mock_ans.assert_called_with("cb_1")
        mock_report.assert_called_with(str(admin_id), "today")

        # Click "report_week"
        await handle_telegram_update({
            "callback_query": {
                "id": "cb_2",
                "data": "report_week",
                "from": {"id": admin_id}
            }
        })
        mock_ans.assert_called_with("cb_2")
        mock_report.assert_called_with(str(admin_id), "week")

        # Click "report_month"
        await handle_telegram_update({
            "callback_query": {
                "id": "cb_3",
                "data": "report_month",
                "from": {"id": admin_id}
            }
        })
        mock_ans.assert_called_with("cb_3")
        mock_report.assert_called_with(str(admin_id), "month")


def test_telegram_webhook_endpoint():
    """Kiểm tra POST /api/telegram/webhook tiếp nhận update thành công."""
    client = TestClient(app)
    admin_id = settings.TELEGRAM_CHAT_ID

    with patch("app.main.handle_telegram_update", new_callable=AsyncMock) as mock_handle:
        mock_handle.return_value = True
        payload = {
            "message": {
                "chat": {"id": admin_id},
                "text": "hôm nay"
            }
        }
        res = client.post("/api/telegram/webhook", json=payload)
        assert res.status_code == 200
        assert res.json() == {"status": "ok", "handled": True}
        mock_handle.assert_called_once()


def test_telegram_test_endpoint_success(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", settings.TELEGRAM_BOT_TOKEN or "test-token")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", settings.TELEGRAM_CHAT_ID or "12345")
    """Kiểm tra GET /api/telegram/test khi bot hoạt động bình thường."""
    client = TestClient(app)
    with patch("httpx.AsyncClient.get") as mock_get, patch("httpx.AsyncClient.post") as mock_post:
        # Giả lập getMe trả về 200
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"result": {"username": "Fitman_chatbot", "first_name": "Fitman Bot"}}
        )
        # Giả lập sendMessage trả về 200
        mock_post.return_value = MagicMock(
            status_code=200,
            json=lambda: {"ok": True}
        )

        res = client.get("/api/telegram/test")
        assert res.status_code == 200
        data = res.json()
        assert data.get("success") is True
        assert data.get("bot_username") == "Fitman_chatbot"


def test_telegram_test_endpoint_blocked_403(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", settings.TELEGRAM_BOT_TOKEN or "test-token")
    monkeypatch.setattr(settings, "TELEGRAM_CHAT_ID", settings.TELEGRAM_CHAT_ID or "12345")
    """Kiểm tra GET /api/telegram/test phát hiện lỗi 403 khi bot bị user chặn."""
    client = TestClient(app)
    with patch("httpx.AsyncClient.get") as mock_get, patch("httpx.AsyncClient.post") as mock_post:
        mock_get.return_value = MagicMock(
            status_code=200,
            json=lambda: {"result": {"username": "Fitman_chatbot", "first_name": "Fitman Bot"}}
        )
        mock_post.return_value = MagicMock(
            status_code=403,
            text='{"ok":false,"error_code":403,"description":"Forbidden: bot was blocked by the user"}'
        )

        res = client.get("/api/telegram/test")
        assert res.status_code == 200
        data = res.json()
        assert data.get("success") is False
        assert data.get("error_code") == 403
        assert "solution" in data


@pytest.mark.asyncio
async def test_manual_order_command(tmp_path):
    """Kiểm tra admin gõ lệnh /don tạo đơn thủ công trên Telegram."""
    from app.services.telegram_service import handle_manual_order_command
    from app.services.customer_service import save_customer_profile
    from app.services.order_service import get_daily_summary
    from datetime import datetime, timezone, timedelta

    orders_file = tmp_path / "test_manual_orders.json"
    customers_file = tmp_path / "test_manual_customers.json"
    handover_file = tmp_path / "test_manual_handover.json"

    with patch("app.services.order_service.ORDERS_FILE", orders_file), \
         patch("app.services.customer_service.CUSTOMERS_FILE", customers_file), \
         patch("app.services.telegram_service.send_telegram_message", new_callable=AsyncMock) as mock_send:

        mock_send.return_value = True

        # Giả lập khách hàng vào từ Ads có post_id
        save_customer_profile(
            "fb_user_manual_123",
            so_dien_thoai="0901234567",
            ad_post_id="1523979186418810",
            ad_campaign_name="Áo Basketball Fitman"
        )

        cmd = "/don 0901234567 300k 2 áo size L 123 Lê Lợi, P. Bến Nghé, Q1, HCM"
        success = await handle_manual_order_command(cmd, "12345")
        assert success is True

        mock_send.assert_called_once()
        sent_text = mock_send.call_args[0][0]
        assert "ĐÃ LƯU ĐƠN HÀNG THÀNH CÔNG" in sent_text
        assert "0901234567" in sent_text
        assert "300.000đ" in sent_text
        assert "1523979186418810" in sent_text

        # Xác nhận đơn được lưu và tính doanh thu
        today_str = datetime.now(timezone(timedelta(hours=7))).strftime("%Y-%m-%d")  # giờ VN như order_service
        summary = get_daily_summary(today_str)
        assert summary["total_orders"] == 1
        assert summary["total_revenue"] == 300000


@pytest.mark.asyncio
async def test_manual_order_missing_info():
    """Kiểm tra admin gõ /don thiếu sđt hoặc thiếu tiền -> bot báo lỗi hướng dẫn."""
    from app.services.telegram_service import handle_manual_order_command

    with patch("app.services.telegram_service.send_telegram_message", new_callable=AsyncMock) as mock_send:
        mock_send.return_value = True

        # Thiếu sđt và tiền
        await handle_manual_order_command("/don", "12345")
        assert "HƯỚNG DẪN TẠO ĐƠN HÀNG THỦ CÔNG" in mock_send.call_args[0][0]

        # Thiếu tiền
        await handle_manual_order_command("/don 0901234567 áo size L", "12345")
        assert "THIẾU THÔNG TIN ĐƠN HÀNG" in mock_send.call_args[0][0]


@pytest.mark.asyncio
async def test_duplicate_update_and_double_tap_suppressed():
    """Kiểm tra cơ chế chặn trùng lặp update_id và chống double tap."""
    from app.services.telegram_service import handle_telegram_update
    admin_id = settings.TELEGRAM_CHAT_ID

    with patch("app.services.telegram_service.send_period_report", new_callable=AsyncMock) as mock_report:
        mock_report.return_value = True

        # 1. Update với update_id = 99999
        up1 = {
            "update_id": 99999,
            "message": {
                "chat": {"id": admin_id},
                "text": "hôm nay"
            }
        }
        res1 = await handle_telegram_update(up1)
        assert res1 is True
        assert mock_report.call_count == 1

        # 2. Cùng update_id = 99999 gửi lại (retry) -> phải bị chặn, không gọi report lần 2
        res2 = await handle_telegram_update(up1)
        assert res2 is True
        assert mock_report.call_count == 1

        # 3. Double-tap: update mới với update_id khác nhưng cùng text gửi ngay trong vòng 1 giây
        up2 = {
            "update_id": 100000,
            "message": {
                "chat": {"id": admin_id},
                "text": "hôm nay"
            }
        }
        res3 = await handle_telegram_update(up2)
        assert res3 is True
        # Vẫn chỉ là 1 lần gọi vì bị double-tap suppression chặn
        assert mock_report.call_count == 1


@pytest.mark.asyncio
async def test_inline_callback_edits_existing_message():
    """Kiểm tra khi click inline button có message_id thì edit tin nhắn cũ thay vì gửi tin mới."""
    from app.services.telegram_service import handle_telegram_update
    admin_id = settings.TELEGRAM_CHAT_ID

    with patch("app.services.telegram_service.answer_callback_query", new_callable=AsyncMock) as mock_ans, \
         patch("app.services.telegram_service.edit_telegram_message", new_callable=AsyncMock) as mock_edit, \
         patch("app.services.telegram_service.send_telegram_message", new_callable=AsyncMock) as mock_send:
        mock_ans.return_value = True
        mock_edit.return_value = True

        up_cb = {
            "update_id": 200001,
            "callback_query": {
                "id": "cb_refresh_1",
                "data": "report_refresh",
                "from": {"id": admin_id},
                "message": {
                    "chat": {"id": admin_id},
                    "message_id": 8888
                }
            }
        }
        res = await handle_telegram_update(up_cb)
        assert res is True
        mock_ans.assert_called_once_with("cb_refresh_1")
        mock_edit.assert_called_once()
        assert mock_edit.call_args[0][0] == 8888
        mock_send.assert_not_called()


def test_trigger_daily_report_prevents_duplicate(tmp_path):
    """Kiểm tra /api/report/today không gửi trùng nếu hôm nay đã gửi."""
    tracker_file = tmp_path / "last_report_test.json"
    with patch("app.main.REPORT_TRACKER_FILE", tracker_file), \
         patch("app.main.send_daily_revenue_report", new_callable=AsyncMock) as mock_report:
        mock_report.return_value = True
        client = TestClient(app)

        # Lần 1: gửi thành công
        res1 = client.get("/api/report/today")
        assert res1.status_code == 200
        assert res1.json()["status"] == "ok"
        assert mock_report.call_count == 1

        # Lần 2: gọi lại mà không có force=true -> không gửi lặp
        res2 = client.get("/api/report/today")
        assert res2.status_code == 200
        assert "đã được gửi trước đó rồi" in res2.json()["message"]
        assert mock_report.call_count == 1

        # Lần 3: gọi với force=true -> cho phép gửi lại
        res3 = client.get("/api/report/today?force=true")
        assert res3.status_code == 200
        assert mock_report.call_count == 2



