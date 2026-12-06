"""
Chat thật 05/12 16:11 (khách Hùng Âu, kyle: "sao mà nó gởi tùm lum cho khách vậy"): trong 5 giây Facebook gửi 2 sự kiện
quảng cáo, khách bấm 2 nút "Tư vấn size cho mình", "Giá bao nhiêu" và gửi 1 ảnh. Bot cũ chạy 3 lượt chồng nhau:
chào quảng cáo 2 lần, 12 ảnh, hỏi cao nặng 5 lần. Giờ: 1 lần trả lời (bảng giá + hỏi cao nặng 1 lần), ảnh mẫu gửi lúc báo size.
"""
import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.config import settings
from app.routers import webhook as wh

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_hung_au", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

B_FIRST = ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]
REF = {"source": "ADS", "type": "OPEN_THREAD", "ad_id": "120999000111"}


def _ev(psid, **kw):
    return {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [
        dict({"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": 1}, **kw)]}]}


def _echo(psid, mid, text):
    return {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [
        {"sender": {"id": "page"}, "recipient": {"id": psid}, "timestamp": 1,
         "message": {"is_echo": True, "mid": mid, "text": text}}]}]}


def _replay_hung_au(psid):
    """Đúng thứ tự sự kiện 16:11:36-43 (thời gian thu nhỏ), mỗi sự kiện là 1 lần Facebook gọi webhook."""
    texts, images = [], []

    async def _t(sid, text, *a, **k):
        texts.append(text)

    async def _i(sid, url, *a, **k):
        images.append(url.rsplit("/", 1)[-1])

    async def slow_names(campaign):
        await asyncio.sleep(0.25)  # tra tên quảng cáo qua Marketing API mất vài giây
        return {}

    async def run():
        with patch.object(settings, "MESSAGE_GATHER_SECONDS", 0.3), \
                patch.object(settings, "MESSAGE_GATHER_ADDRESS_SECONDS", 0.3), \
                patch.object(settings, "OUTGOING_DEDUPE_SECONDS", 30.0), \
                patch("app.routers.webhook.send_text_message", new_callable=AsyncMock, side_effect=_t), \
                patch("app.routers.webhook.send_image_message", new_callable=AsyncMock, side_effect=_i), \
                patch("app.routers.webhook.send_sender_action", new_callable=AsyncMock), \
                patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"), \
                patch("app.routers.webhook.label_customer", new_callable=AsyncMock), \
                patch("app.routers.webhook.resolve_ad_names", side_effect=slow_names), \
                patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as img_alert, \
                patch("app.services.telegram_service.send_ad_referral_alert", new_callable=AsyncMock) as ad_alert:
            steps = [
                _echo(psid, f"{psid}_e1", "Khách đã trả lời một quảng cáo."),
                _ev(psid, referral=REF),
                _echo(psid, f"{psid}_e2", "Chào Khách, bạn đang tìm mẫu áo thun Basketball nào ạ?"),
                _echo(psid, f"{psid}_e3", "Chào Khách, bạn đang tìm mẫu áo thun Basketball nào ạ?"),
                _ev(psid, message={"mid": f"{psid}_m1", "text": "Tư vấn size cho mình", "referral": REF}),
                _ev(psid, referral=REF),
                _ev(psid, message={"mid": f"{psid}_m2", "text": "Giá bao nhiêu"}),
                _ev(psid, message={"mid": f"{psid}_m3", "attachments": [
                    {"type": "image", "payload": {"url": "https://example.com/khach_chup_quang_cao.jpg"}}]}),
            ]
            tasks = []
            for st in steps:
                tasks.append(asyncio.create_task(wh.process_webhook_data(st)))
                await asyncio.sleep(0.03)
            await asyncio.gather(*tasks)
            return img_alert, ad_alert

    img_alert, ad_alert = asyncio.run(run())
    return texts, images, img_alert, ad_alert


def test_burst_after_ad_click_gets_one_reply():
    texts, images, img_alert, ad_alert = _replay_hung_au("hung_au_0512")
    joined = "\n".join(texts)
    assert images == B_FIRST, images                                # kyle 06/12: tin đầu luôn kèm ảnh mẫu
    assert len(texts) == 2, texts                                   # bảng giá + câu hỏi
    assert joined.count("150k + 30k ship") == 1
    assert sum(1 for t in texts if "cao nặng" in t) == 1
    assert "nhận được ảnh" not in joined
    assert ad_alert.await_count == 1                                # báo Telegram khách quảng cáo 1 lần
    assert img_alert.await_count == 1                               # ảnh khách gửi vẫn báo chủ shop


def test_ad_click_alone_no_bot_greeting_by_default():
    texts, images = [], []
    with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock,
               side_effect=lambda s, t, *a, **k: texts.append(t)), \
            patch("app.routers.webhook.send_image_message", new_callable=AsyncMock,
                  side_effect=lambda s, u, *a, **k: images.append(u)), \
            patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"), \
            patch("app.routers.webhook.label_customer", new_callable=AsyncMock), \
            patch("app.services.telegram_service.send_ad_referral_alert", new_callable=AsyncMock) as ad_alert:
        asyncio.run(wh.process_webhook_data(_ev("ad_only_0512", referral=REF)))
        asyncio.run(wh.process_webhook_data(_ev("ad_only_0512", referral=REF)))
    assert not texts and not images
    assert ad_alert.await_count == 1
    from app.services.customer_service import get_customer_profile
    assert {"B1", "B2"} <= set((get_customer_profile("ad_only_0512") or {}).get("ad_models") or [])


def test_same_image_or_height_question_not_resent_within_seconds():
    sent_t, sent_i = [], []

    async def run():
        with patch.object(settings, "OUTGOING_DEDUPE_SECONDS", 30.0), \
                patch("app.routers.webhook.send_text_message", new_callable=AsyncMock,
                      side_effect=lambda s, t, *a, **k: sent_t.append(t)), \
                patch("app.routers.webhook.send_image_message", new_callable=AsyncMock,
                      side_effect=lambda s, u, *a, **k: sent_i.append(u)):
            await wh.send_image_once("dd_1", "/static/products/new_models/model_B1.jpg")
            await wh.send_image_once("dd_1", "/static/products/new_models/model_B1.jpg")
            await wh.send_text_once("dd_1", "Anh cao nặng bao nhiêu để em chọn size chuẩn ạ?")
            await wh.send_text_once("dd_1", "Anh cao nặng bao nhiêu để em chọn size luôn ạ?")
            await wh.send_text_once("dd_1", "Dạ áo bóng rổ giá 150k + 30k ship nha anh.")
            await wh.send_text_once("dd_1", "Dạ áo bóng rổ giá 150k + 30k ship nha anh.")
            await wh.send_image_once("dd_2", "/static/products/new_models/model_B1.jpg")

    asyncio.run(run())
    assert len(sent_i) == 2                      # 1 lần cho mỗi khách
    assert sent_t == ["Anh cao nặng bao nhiêu để em chọn size chuẩn ạ?", "Dạ áo bóng rổ giá 150k + 30k ship nha anh."]


def test_photo_with_question_about_it_still_gets_photo_ack():
    texts = []
    payload = _ev("photo_q_0512", message={"mid": "photo_q_m1", "text": "áo này còn size L không shop",
                                           "attachments": [{"type": "image", "payload": {"url": "https://example.com/a.jpg"}}]})
    with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock,
               side_effect=lambda s, t, *a, **k: texts.append(t)), \
            patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as alert:
        asyncio.run(wh.process_webhook_data(payload))
    assert alert.await_count == 1 and any("nhận được ảnh" in t for t in texts)


def test_simulator_replays_hung_au_burst():
    out = sim.simulate(False, [t for t in sim.REAL_CHATS_0512 if "Hùng Âu" in t[0]])
    turns = out[0][1]
    burst = [t for t in turns if "⏎" in t[0]][0]
    text, replies, images = burst
    assert images == B_FIRST and len(replies) == 2 and "nhận được ảnh" not in "\n".join(replies)
    size_turn = [t for t in turns if t[0] == "1m75 72kg"][0]
    assert size_turn[2] == []  # ảnh đã gửi ở tin đầu, không gửi lại
