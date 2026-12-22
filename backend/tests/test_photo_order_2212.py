"""
Chat thật 22/12 (khách vào từ quảng cáo): gửi 2 ảnh mẫu, rồi "Đặt 2 mẫu này size a nha shop", rồi "S". Bot nhắn liền
3 tin: "em nhận được ảnh ... kiểm tra mẫu này", "Anh cao nặng bao nhiêu", "Dạ 2 áo anh lấy mẫu số mấy ạ?".
kyle: "sao tự nhiên nó nhắn nhiều câu hỏi liên tục vậy tôi thấy ko ổn".
- Ảnh tới trước chữ: chờ khách gõ chữ đi kèm ảnh (MESSAGE_GATHER_IMAGE_SECONDS) rồi trả lời 1 lần.
- Khách đặt theo ảnh: ghi size khách nói, báo chủ shop (Telegram đủ cả 2 ảnh), không hỏi lại size / mẫu số mấy.
- Tin khách nhắn thêm khi bot đang chờ chủ shop xem ảnh: ghi nhận, không hỏi thêm câu nào.
"""
import asyncio
import importlib.util
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

_dir = Path(__file__).resolve().parent.parent / "scripts"
_spec = importlib.util.spec_from_file_location("replay_chat_2212", _dir / "replay_chat_2212.py")
rep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rep)
sim = rep.sim


@pytest.fixture(scope="module")
def chats():
    sim.ALERTS.clear()
    sim.AI_TURNS.clear()
    out = {}
    for idx, (title, turns) in enumerate(sim.simulate(False, rep.CHATS), 1):
        out[title] = [(t, r, imgs, sim.ALERTS.get((idx, n), []), (idx, n) in sim.AI_TURNS)
                      for n, (t, r, imgs) in enumerate(turns, 1)]
    return out


def test_photo_order_never_asks_a_burst_of_questions(chats):
    for title, turns in chats.items():
        asked_before = False
        for text, replies, imgs, alerts, ai in turns:
            if text.startswith("[META]"):
                continue
            joined = "\n".join(replies)
            assert not ai, f"{title} / {text}: phải do code trả lời"
            assert joined.count("?") <= 1, f"{title} / {text}: {replies}"
            assert "mẫu số mấy" not in joined and "bóng rổ" not in joined and "đen hay trắng" not in joined, (title, replies)
            assert "đen (B1)" not in joined and not imgs, (title, replies, imgs)
            if asked_before:
                assert "?" not in joined, f"{title} / {text}: đã hỏi rồi lại hỏi tiếp {replies}"
            asked_before = asked_before or "?" in joined
        # mọi lượt đều trả lời đúng 1 lần (không im, không lặp 2 câu trả lời)
        assert all(len(r) <= 2 for t, r, *_ in turns if not t.startswith("[META]")), turns


def test_size_said_is_kept_and_owner_alerted(chats):
    replies = "\n".join(chats["2212 cùng lúc"][1][1])
    assert "size S" in replies and "cao nặng" not in replies and "chủ shop" in replies
    assert chats["2212 cùng lúc"][1][3] == ["customer_sent_image"]
    for title in ("2212 S tách riêng", "2212 ảnh trước, chữ sau", "2212 từng tin một"):
        later = [(t, "\n".join(r), a) for t, r, _i, a, _ai in chats[title][2:]]
        assert any("size S" in r for _t, r, _a in later), (title, later)
        for t, r, a in later:
            if t != "Dạ":
                assert "chủ shop" in r and a == ["bot_unsure"], (title, t, r, a)


def test_image_then_caption_seconds_later_answered_once():
    """Ảnh và chữ là các lần Facebook gọi webhook riêng, chữ tới sau ảnh vài giây: chỉ trả lời 1 lần, gồm cả size."""
    from app.config import settings
    from app.routers import webhook as wh
    psid = "photo_2212"

    def ev(i, **msg):
        return {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [
            {"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": i,
             "message": dict(mid=f"{psid}_{i}", **msg)}]}]}

    img = [{"type": "image", "payload": {"url": "https://example.com/a.jpg"}}]
    img2 = [{"type": "image", "payload": {"url": "https://example.com/b.jpg"}}]

    async def run():
        with patch.object(settings, "MESSAGE_GATHER_SECONDS", 0.1), \
                patch.object(settings, "MESSAGE_GATHER_ADDRESS_SECONDS", 0.1), \
                patch.object(settings, "MESSAGE_GATHER_IMAGE_SECONDS", 0.5), \
                patch("app.routers.webhook.generate_response", new_callable=AsyncMock) as gen, \
                patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as send, \
                patch("app.routers.webhook.send_sender_action", new_callable=AsyncMock), \
                patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as alert, \
                patch("app.routers.webhook.label_customer", new_callable=AsyncMock), \
                patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"):
            tasks = [asyncio.create_task(wh.process_webhook_data(ev(1, attachments=img)))]
            await asyncio.sleep(0.05)
            tasks.append(asyncio.create_task(wh.process_webhook_data(ev(2, attachments=img2))))
            await asyncio.sleep(0.3)   # khách gõ chữ: lâu hơn chờ tin chữ (0.1) nhưng chưa quá chờ ảnh (0.5)
            tasks.append(asyncio.create_task(wh.process_webhook_data(ev(3, text="Đặt 2 mẫu này size a nha shop"))))
            await asyncio.sleep(0.05)
            tasks.append(asyncio.create_task(wh.process_webhook_data(ev(4, text="S"))))
            await asyncio.gather(*tasks)
            return gen, send, alert

    gen, send, alert = asyncio.run(run())
    texts = [c.args[1] for c in send.await_args_list]
    assert gen.await_count == 0
    assert len(texts) == 1 and "2 mẫu" in texts[0] and "size S" in texts[0] and "?" not in texts[0], texts
    assert alert.await_count == 1
    kw = alert.await_args.kwargs
    assert kw["event_type"] == "customer_sent_image" and kw["image_url"].endswith("a.jpg")
    assert [u[-5:] for u in kw["extra_image_urls"]] == ["b.jpg"]
    assert "Đặt 2 mẫu này" in kw["user_text"]


def test_gather_window_waits_for_caption_after_image():
    from app.config import settings
    from app.routers import webhook as wh
    with patch.object(settings, "MESSAGE_GATHER_SECONDS", 6.0), \
            patch.object(settings, "MESSAGE_GATHER_ADDRESS_SECONDS", 10.0), \
            patch.object(settings, "MESSAGE_GATHER_IMAGE_SECONDS", 15.0):
        assert wh._gather_window("gw_img", "", image_only=True) == 15.0
        assert wh._gather_window("gw_img", "áo này còn không", image_only=False) == 6.0
