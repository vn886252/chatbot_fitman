"""kyle 12/12: Telegram báo "NHÂN VIÊN ĐANG CHAT VỚI KHÁCH", nội dung "[Hình ảnh/Tệp đính kèm]", bot tự dừng 2 giờ
với khách dù không ai vào chat. Tin echo của ẢNH bot tự gửi không có chữ để so, và tới trước lúc Facebook trả
message_id cho bot (bot tải ảnh lên mất vài giây), hoặc lần tải bị quá giờ phía bot mà Facebook vẫn gửi ảnh.

Ở đây chạy nguyên đoạn chat khách cũ (Phú Gym 10/12) qua đúng đường webhook, với hàm gửi tin THẬT của bot và một
Facebook giả: mỗi ảnh bot gửi, Facebook giả bắn tin echo về webhook TRƯỚC khi trả message_id."""
import asyncio
import importlib.util
import json as _json
import os
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.config import settings  # noqa: E402
from app.routers import webhook as wh  # noqa: E402
from app.services import handover_service as hs  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "sim_1212", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

BOT_APP = "555000111"
BUSINESS_SUITE_APP = "256002347743983"
FB_IMAGE = {"type": "image", "payload": {"url": "https://scontent.xx.fbcdn.net/v/t1.15752-9/anh.png"}}


def _echo(customer_id, mid, app_id, text=None, attachments=None):
    msg = {"is_echo": True, "mid": mid, "app_id": int(app_id)}
    if text:
        msg["text"] = text
    if attachments:
        msg["attachments"] = attachments
    return {"object": "page", "entry": [{"id": "page", "time": 1, "messaging": [
        {"sender": {"id": "page"}, "recipient": {"id": customer_id}, "timestamp": 1, "message": msg}]}]}


class FakeFacebook:
    """Send API giả: trả message_id như thật và bắn echo về webhook. Ảnh: echo tới TRƯỚC khi trả message_id."""

    def __init__(self, app_lookup_ok=False, image_upload_times_out=False):
        self.gpt = sim.StubbornGPT()
        self.n = 0
        self.sent = []
        self.tasks = []
        self.app_lookup_ok = app_lookup_ok
        self.image_upload_times_out = image_upload_times_out

    async def post(self, url, json=None, data=None, files=None, **kw):
        url = str(url)
        if "graph.facebook.com" not in url:
            return await self.gpt.post(url, json=json, **kw)
        if "/me/messages" not in url:
            return httpx.Response(200, json={"success": True})
        if json is not None:
            body = json
        else:
            body = {k: (_json.loads(v) if k in ("recipient", "message") else v) for k, v in (data or {}).items()}
        if "sender_action" in body:
            return httpx.Response(200, json={"recipient_id": body["recipient"]["id"]})
        rid = body["recipient"]["id"]
        msg = body.get("message") or {}
        self.n += 1
        mid = f"m_fake_{self.n}"
        if msg.get("text"):
            self.sent.append(("text", msg["text"]))
            self.tasks.append(asyncio.create_task(wh.process_webhook_data(_echo(rid, mid, BOT_APP, text=msg["text"]))))
            return httpx.Response(200, json={"recipient_id": rid, "message_id": mid})
        # ảnh: Facebook nhận xong ảnh, bắn echo ngay, rồi mới trả lời request tải ảnh của bot
        self.sent.append(("image", mid))
        await wh.process_webhook_data(_echo(rid, mid, BOT_APP, attachments=[FB_IMAGE]))
        if self.image_upload_times_out:
            raise httpx.ReadTimeout("tải ảnh lên quá giờ (ảnh vẫn tới khách)")
        return httpx.Response(200, json={"recipient_id": rid, "message_id": mid})

    async def get(self, url, params=None, **kw):
        url = str(url)
        if url.endswith("/app"):
            if self.app_lookup_ok:
                return httpx.Response(200, json={"id": BOT_APP, "name": "Fitman chatbot"})
            return httpx.Response(400, json={"error": {"message": "no"}})
        return httpx.Response(200, json={"data": []})

    async def settle(self):
        while self.tasks:
            t = self.tasks.pop()
            await t


@pytest.fixture
def fb_env(monkeypatch):
    hs._handover_state.clear()
    hs._bot_sent_mids.clear()
    hs._bot_attachment_at.clear()
    hs._bot_app.update(id="", checked_at=0.0)
    wh._first_contact_at.clear()
    monkeypatch.setattr(settings, "FB_PAGE_ACCESS_TOKEN", "test-page-token")
    monkeypatch.setattr(settings, "FB_APP_ID", "")
    alert = AsyncMock(return_value=True)
    patches = [
        patch("app.routers.webhook.send_handover_alert", alert),
        patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Phú Gym"),
        patch("app.routers.webhook.label_customer", new_callable=AsyncMock),
        patch("app.services.telegram_service.send_new_order_notification", new_callable=AsyncMock, return_value=True),
        patch("app.services.telegram_service.send_ad_referral_alert", new_callable=AsyncMock),
        patch("app.services.telegram_service.send_telegram_message", new_callable=AsyncMock, return_value=True),
        # không gọi mạng thật (GET /app hỏi app_id bot): mặc định Facebook giả không trả lời được
        patch("httpx.AsyncClient.get", new_callable=AsyncMock, side_effect=FakeFacebook().get),
    ]
    for p in patches:
        p.start()
    yield alert
    for p in patches:
        p.stop()
    hs._bot_app.update(id="", checked_at=0.0)


async def _customer_says(fake, psid, n, text):
    before = len(fake.sent)
    ev = {"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": n,
          "message": {"mid": f"{psid}_in_{n}", "text": text}}
    await wh.process_webhook_data({"object": "page", "entry": [{"id": "page", "time": 1, "messaging": [ev]}]})
    await fake.settle()
    return fake.sent[before:]


PHU_GYM = ["Nay có mẫu áo nào mới k e", "80 kg", "Bt a hay maecj xl", "lấy màu trắng nha e",
           "12 Lê Lợi, phường Bến Nghé, quận 1, tp hcm 0901234567"]


@pytest.mark.asyncio
@pytest.mark.parametrize("times_out", [False, True], ids=["echo-truoc-mid", "tai-anh-qua-gio"])
async def test_returning_customer_chat_with_photo_echo_race_never_pauses(fb_env, times_out):
    """Khách cũ nhắn lại, bot gửi 4 ảnh mẫu mới; echo ảnh tới trước message_id (hoặc bot tải ảnh bị quá giờ).
    Bot phải trả lời hết cả đoạn chat, không báo "NHÂN VIÊN ĐANG CHAT", không tự dừng."""
    psid = f"phu_gym_1212_{int(times_out)}"
    wh._conversation_history[psid] = [{"role": "user", "content": "áo XL còn không e"},
                                      {"role": "assistant", "content": "Dạ còn anh ơi"}]
    fake = FakeFacebook(image_upload_times_out=times_out)
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=fake.post), \
            patch("httpx.AsyncClient.get", new_callable=AsyncMock, side_effect=fake.get):
        turns = []
        for n, text in enumerate(PHU_GYM, 1):
            turns.append((text, await _customer_says(fake, psid, n, text)))
    images = [s for _, sent in turns for s in sent if s[0] == "image"]
    assert images, "bot phải gửi ảnh mẫu mới (đây là chỗ echo ảnh tới trước message_id)"
    for text, sent in turns:
        assert any(kind == "text" for kind, _ in sent), f"bot không trả lời tin '{text}': {sent}"
    fb_env.assert_not_called()
    assert hs.is_bot_paused(psid)[0] is False


@pytest.mark.asyncio
async def test_bot_echo_recognised_by_app_id_after_restart(fb_env):
    """Máy chủ khởi động lại / Facebook gửi echo muộn: bot không còn nhớ mid, cũng quá 2 phút sau khi gửi ảnh.
    Echo mang app_id của bot (bot tự hỏi Facebook GET /app) thì vẫn là bot, không dừng."""
    psid = "khach_echo_muon_1212"
    wh._conversation_history[psid] = [{"role": "user", "content": "giá sao e"}]
    fake = FakeFacebook(app_lookup_ok=True)
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=fake.post), \
            patch("httpx.AsyncClient.get", new_callable=AsyncMock, side_effect=fake.get):
        await wh.process_webhook_data(_echo(psid, "m_not_remembered_1", BOT_APP, attachments=[FB_IMAGE]))
        await wh.process_webhook_data(_echo(psid, "m_not_remembered_2", BOT_APP, text="Dạ anh cao nặng bao nhiêu ạ?"))
    assert hs.bot_app_id() == BOT_APP
    fb_env.assert_not_called()
    assert hs.is_bot_paused(psid)[0] is False


@pytest.mark.asyncio
async def test_bot_app_id_learned_from_own_echo(fb_env, monkeypatch):
    """Không hỏi được Facebook: học app_id từ echo có mid chắc chắn của bot, dùng cho echo sau."""
    monkeypatch.setattr(settings, "FB_PAGE_ACCESS_TOKEN", "")
    psid = "khach_hoc_app_1212"
    wh._conversation_history[psid] = [{"role": "user", "content": "hi"}]
    hs.record_bot_sent("m_known")
    await wh.process_webhook_data(_echo(psid, "m_known", BOT_APP, attachments=[FB_IMAGE]))
    assert hs.bot_app_id() == BOT_APP
    hs._bot_sent_mids.clear()
    await wh.process_webhook_data(_echo(psid, "m_unknown", BOT_APP, attachments=[FB_IMAGE]))
    fb_env.assert_not_called()
    assert hs.is_bot_paused(psid)[0] is False


@pytest.mark.asyncio
async def test_shop_owner_still_pauses_bot(fb_env):
    """Chủ shop nhắn thật từ Business Suite (app khác app bot): vẫn dừng bot. Chỉ gửi ảnh: tin Telegram nói rõ
    là Page gửi ảnh, không phải bot, kèm mã ứng dụng để kiểm tra nếu báo nhầm."""
    fake = FakeFacebook(app_lookup_ok=True)
    a, b = "khach_chu_shop_chat_1", "khach_chu_shop_anh_2"
    for c in (a, b):
        wh._conversation_history[c] = [{"role": "user", "content": "còn size L ko"}]
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=fake.post), \
            patch("httpx.AsyncClient.get", new_callable=AsyncMock, side_effect=fake.get):
        await wh.process_webhook_data(_echo(a, "m_h1", BUSINESS_SUITE_APP, text="Dạ còn anh nha, anh lấy mẫu nào ạ"))
        await wh.process_webhook_data(_echo(b, "m_h2", BUSINESS_SUITE_APP, attachments=[FB_IMAGE]))
    assert hs.is_bot_paused(a)[0] and hs.is_bot_paused(b)[0]
    texts = [c.kwargs["user_text"] for c in fb_env.await_args_list]
    assert texts[0] == "Dạ còn anh nha, anh lấy mẫu nào ạ"
    assert "không phải bot gửi" in texts[1] and BUSINESS_SUITE_APP in texts[1]


PANCAKE_APP = "1234567890123"


@pytest.mark.asyncio
async def test_pancake_order_status_card_does_not_pause(fb_env):
    """Pancake tự gửi khách thẻ "Đơn hàng PKE... đã được chuyển tới bưu cục" + nút "Xem đơn hàng" khi đơn đổi trạng
    thái (ảnh chat trong static/feedback). Echo chỉ có thẻ, không có chữ: trước đây báo "NHÂN VIÊN ĐANG CHAT" nội dung
    "[Hình ảnh/Tệp đính kèm]" (khách Hành Giả Trần Lực 12/12 8h15, kyle không nhắn gì). Không phải người thật."""
    psid = "khach_pancake_status_1212"
    wh._conversation_history[psid] = [{"role": "user", "content": "lấy áo trắng size L nha"}]
    card = {"type": "template", "payload": {
        "template_type": "button",
        "text": "Đơn hàng PKE187989783 đã được chuyển tới bưu cục đích và đang được chuẩn bị giao tới bạn. "
                "Vui lòng lưu ý điện thoại để nhận liên hệ giao hàng từ bưu tá. Xin cảm ơn!",
        "buttons": [{"type": "web_url", "title": "Xem đơn hàng", "url": "https://pos.pages.fm/x"}]}}
    await wh.process_webhook_data(_echo(psid, "m_pancake_1", PANCAKE_APP, attachments=[card]))
    # cùng tin đó mà Pancake gửi dạng chữ thường
    await wh.process_webhook_data(_echo(psid, "m_pancake_2", PANCAKE_APP,
                                        text="Đơn hàng PKE187350840 đã được giao thành công. Cảm ơn bạn đã mua sắm "
                                             "cùng chúng tôi. Nếu bạn gặp sự cố hay cần hỗ trợ, vui lòng liên hệ ngay."))
    fb_env.assert_not_called()
    assert hs.is_bot_paused(psid)[0] is False
    # chủ shop nhắn tay ngay sau đó thì vẫn dừng
    await wh.process_webhook_data(_echo(psid, "m_kyle_1", BUSINESS_SUITE_APP, text="A thử size có vừa ý ko ạ"))
    assert hs.is_bot_paused(psid)[0] is True
