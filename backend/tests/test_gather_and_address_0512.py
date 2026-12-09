"""
Chat thật 05/12 (khách 1m75 70kg lấy XL, địa chỉ đã đổi): kyle 05/12
- "khách gửi địa chỉ từng chút thì bot trả lời khách lia lịa": gom các tin khách nhắn liền nhau, trả lời 1 lần;
  địa chỉ gửi từng mảnh thì ghép lại, chỉ lên đơn khi đủ phường / quận / tỉnh.
- "tôi muốn gửi 2 cái mẫu mới kia để có nhiều mẫu": khách quảng cáo nhận ảnh áo bóng rổ + 2 ảnh ghép mẫu mới.
Cả đoạn chat chạy qua webhook thật trong scripts/simulate_customers.py (REAL_CHATS_0512).
"""
import asyncio
import importlib.util
import time
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.services import human_reply as hr

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_0512", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

B_FIRST = ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]


@pytest.fixture(scope="module")
def chats():
    return {title: [(t, "\n".join(r), imgs) for t, r, imgs in turns]
            for title, turns in sim.simulate(False, sim.REAL_CHATS_0512)}


def _turn(chats, title, text):
    for t, r, imgs in chats[title]:
        if t == text:
            return r, imgs
    raise KeyError(text)


FAST = "05/12 khách XL gửi địa chỉ từng mảnh"
SLOW = "05/12 địa chỉ gửi chậm từng tin"
TAPS = "05/12 bấm 2 nút liền, không muốn bị mời thêm"


def test_no_automatic_issues(chats):
    problems = []
    for title, turns in chats.items():
        prev = ()
        for text, reply, imgs in turns:
            for i in sim.find_issues(text, reply.split("\n") if reply else [], imgs, prev):
                problems.append(f"{title} / '{text}': {i}")
            prev = tuple(reply.split("\n"))
    assert not problems, "\n".join(problems)


def test_every_burst_gets_exactly_one_reply(chats):
    for text, reply, imgs in chats[FAST]:
        assert reply, text
    # mỗi cụm tin chỉ 1 câu trả lời (mỗi câu tối đa 2 bong bóng: câu trả lời + câu hỏi)
    for title, turns in sim.simulate(False, [("burst", ["Tư vấn size cho mình", "Cho mình size L nha ⏎ Hay XL"])]):
        _, replies, _ = turns[-1]
        assert len(replies) <= 2 and "XL" in replies[0], replies


def test_ad_customer_gets_basketball_and_new_model_photos(chats):
    # Tin đầu chữ ngắn (chào + xin cao nặng) nhưng LUÔN kèm ảnh B1 B2 + 2 ảnh mẫu mới
    # (kyle 06/12: "bot trả lời ok rồi nhưng ko có gửi hình ảnh cho khách")
    reply, imgs = _turn(chats, FAST, "Tư vấn size cho mình")
    assert imgs == B_FIRST and "chiều cao cân nặng" in reply and "150k" not in reply
    reply, imgs = _turn(chats, FAST, "Mình 175 năng 70kg ạh")
    assert imgs == [] and "áo M" in reply and "dài" not in reply  # dài áo chỉ nói khi khách hỏi (kyle 06/12)
    reply, imgs = _turn(chats, SLOW, "Giá bao nhiêu?")
    assert imgs == B_FIRST and "3 áo 400k freeship" in reply and "cao nặng" in reply  # tin đầu gọn 4 dòng (kyle 09/12)
    reply, imgs = _turn(chats, SLOW, "170 65")
    assert imgs == []  # đã gửi ở tin đầu, không gửi lại


def test_height_with_typo_and_bigger_size(chats):
    reply, _ = _turn(chats, FAST, "Mình 175 năng 70kg ạh")
    assert "1m75 70kg" in reply and "cao nặng" not in reply
    reply, _ = _turn(chats, FAST, "Cho mình size L nha ⏎ Hay XL")
    assert "size XL" in reply and "size L " not in reply
    reply, _ = _turn(chats, FAST, "Uhm bạn cứ lấy xl đu")
    assert "XL" in reply and "size L" not in reply


def test_no_more_items_keeps_cart_and_asks_next_step():
    """"Ah ko cần ạh" sau câu mời lấy thêm 1 món: giữ giỏ, hỏi tiếp bước đang dở (trước đây xoá áo khỏi giỏ)."""
    out = sim.simulate(False, [("ko can", ["hi", "lấy áo B1", "Ah ko cần ạh", "170 65"])])
    turns = out[0][1]
    assert "3 áo: 400k" in "\n".join(turns[1][1])  # mời lấy thêm: đủ bậc giá, mỗi bậc 1 dòng
    reply = "\n".join(turns[2][1])
    assert "cao" in reply and "nặng" in reply and "số mẫu" not in reply
    assert "B1" in "\n".join(turns[3][1]) or "sđt" in "\n".join(turns[3][1])


def test_address_burst_placed_once_with_full_address_and_xl(chats):
    reply, _ = _turn(chats, FAST, "36 Nguyễn Văn Cừ ⏎ P Tân Mai ⏎ Biên Hoà Đồng Nai")
    assert "lên đơn" in reply and "B2 (size XL)" in reply
    assert "36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà Đồng Nai" in reply


def test_slow_address_pieces_wait_until_complete(chats):
    reply, _ = _turn(chats, SLOW, "36 Nguyễn Văn Cừ")
    assert "lên đơn" not in reply and "phường/xã" in reply and "tỉnh/thành" in reply
    reply, _ = _turn(chats, SLOW, "P Tân Mai")
    assert "lên đơn" not in reply and "phường" not in reply and "tỉnh/thành" in reply
    reply, _ = _turn(chats, SLOW, "Biên Hoà Đồng Nai")
    assert "em lên đơn" in reply and "36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà Đồng Nai" in reply


def test_note_is_saved_never_says_cannot_save(chats):
    reply, _ = _turn(chats, FAST, "Àh thi đó la địa chỉ mình đó. Công ty TNHH Minh Phát ⏎ Bạn note vao cho dễ tìm")
    assert 'ghi chú "Công ty TNHH Minh Phát"' in reply and "hệ thống" not in reply and "?" not in reply
    reply, _ = _turn(chats, SLOW, "Bạn note giúp mình: giao giờ hành chính")
    assert 'ghi chú "giao giờ hành chính"' in reply


def test_note_goes_into_order_and_telegram():
    from app.services import telegram_service
    from app.services.order_service import get_daily_summary
    out = sim.simulate(False, [("note", ["170 65", "đen", "0987654321 36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà Đồng Nai",
                                         "Công ty TNHH Minh Phát, note giúp mình"])])
    replies = out[0][1][-1][1]
    assert any('ghi chú "Công ty TNHH Minh Phát"' in r for r in replies), replies
    order = [o for o in get_daily_summary().get("orders", []) if o.get("so_dien_thoai") == "0987654321"]
    assert order and order[-1].get("ghi_chu") == "Công ty TNHH Minh Phát", order
    with patch.object(telegram_service, "send_telegram_message", new_callable=AsyncMock, return_value=True) as send:
        asyncio.run(telegram_service.send_new_order_notification(order[-1]))
    assert "Ghi chú:</b> Công ty TNHH Minh Phát" in send.await_args.args[0]


def test_colour_switch_after_order_replaces_not_adds(chats):
    reply, _ = _turn(chats, FAST, "Bạn đổi lại giup minh ⏎ Màu đen đi")
    assert "Áo B1 (size XL)" in reply and "B2" not in reply and "180k" in reply
    reply, _ = _turn(chats, FAST, "Ok chốt màu đen size xl nha")
    assert "B1" in reply and "B2" not in reply and "300k" not in reply


def test_bare_change_request_asks_what_to_change():
    out = sim.simulate(False, [("doi", ["170 65", "đen", "0912345678 12 lê lợi q1 hcm", "Bạn đổi lại giup minh"])])
    reply = "\n".join(out[0][1][-1][1])
    assert "đổi màu, size hay địa chỉ" in reply


def test_laugh_after_order_just_thanks(chats):
    reply, _ = _turn(chats, FAST, ":)))")
    assert "cảm ơn" in reply and "tổng" not in reply.lower()


# ---------------------------------------------------------------- địa chỉ
@pytest.mark.parametrize("text,frag", [
    ("P Tân Mai", True), ("Biên Hoà Đồng Nai", True), ("quận 7 tp hcm", True), ("Phường 5", True),
    ("lấy thêm quần Q1", False), ("Mình quan tâm áo bóng rổ", False), ("tính tiền giúp mình", False),
    ("xa quá", False), ("Mình tên Huyền", False), ("giá lại bao nhiêu", False), ("Ah ko cần ạh", False),
    ("ship quận 7 mấy ngày?", False),
])
def test_address_fragment_detection(text, frag):
    assert hr.addr_fragment(text) is frag


def test_address_complete_and_merge():
    assert not hr.addr_complete("36 Nguyễn Văn Cừ")
    assert not hr.addr_complete("36 Nguyễn Văn Cừ, P Tân Mai")
    assert hr.addr_complete("36 Nguyễn Văn Cừ, P Tân Mai, Biên Hoà Đồng Nai")
    assert hr.addr_complete("12 lê lợi q1")
    assert hr.addr_complete("Thôn 3 xã Ea Kao Buôn Ma Thuột")
    assert hr.merge_address("36 Nguyễn Văn Cừ", "P Tân Mai") == "36 Nguyễn Văn Cừ, P Tân Mai"
    assert hr.merge_address("P Tân Mai, Biên Hòa", "36 Nguyễn Văn Cừ") == "36 Nguyễn Văn Cừ, P Tân Mai, Biên Hòa"
    assert hr.merge_address("36 Nguyễn Văn Cừ, Biên Hòa", "12 Lê Lợi Q1 HCM") == "12 Lê Lợi Q1 HCM"
    assert hr.merge_address("36 Nguyễn Văn Cừ", "quận 7 tp hcm", edit=True) == "quận 7 tp hcm"
    assert hr.question_kind({"sdt": "0901", "dia_chi": "36 Nguyễn Văn Cừ"}, "L", True) == "address_more"


def test_note_content():
    assert hr.note_content("Àh thi đó la địa chỉ mình đó. Công ty TNHH Minh Phát") == "Công ty TNHH Minh Phát"
    assert hr.note_content("Bạn note vao cho dễ tìm") == ""
    assert hr.is_note_request("bạn note vao cho dễ tìm")


# ---------------------------------------------------------------- gom tin (webhook)
def _payload(psid, *texts, start=0):
    return {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [
        {"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": i,
         "message": {"mid": f"{psid}_g{start + i}", "text": t}} for i, t in enumerate(texts)]}]}


def _gen_ok(*a, **k):
    return {"reply_text": "Dạ vâng ạ", "suggested_images": [], "follow_up_text": ""}


def test_messages_sent_seconds_apart_answered_once():
    """Mỗi tin là 1 lần Facebook gọi webhook, cách nhau ít hơn thời gian chờ: chỉ trả lời 1 lần cho cả cụm."""
    from app.config import settings
    from app.routers import webhook as wh

    async def run():
        with patch.object(settings, "MESSAGE_GATHER_SECONDS", 0.3), \
                patch.object(settings, "MESSAGE_GATHER_ADDRESS_SECONDS", 0.3), \
                patch("app.routers.webhook.generate_response", new_callable=AsyncMock, side_effect=_gen_ok) as gen, \
                patch("app.routers.webhook.send_text_message", new_callable=AsyncMock), \
                patch("app.routers.webhook.send_sender_action", new_callable=AsyncMock), \
                patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"):
            tasks = []
            for i, t in enumerate(["36 Nguyễn Văn Cừ", "36 Nguyễn Văn Cừ", "P Tân Mai", "Biên Hoà Đồng Nai"]):
                tasks.append(asyncio.create_task(wh.process_webhook_data(_payload("gather_1", t, start=i * 10))))
                await asyncio.sleep(0.1)
            await asyncio.gather(*tasks)
            return gen

    gen = asyncio.run(run())
    assert gen.await_count == 1
    assert gen.await_args.args[1] == "36 Nguyễn Văn Cừ\nP Tân Mai\nBiên Hoà Đồng Nai"


def test_messages_far_apart_answered_separately():
    from app.config import settings
    from app.routers import webhook as wh

    async def run():
        with patch.object(settings, "MESSAGE_GATHER_SECONDS", 0.05), \
                patch.object(settings, "MESSAGE_GATHER_ADDRESS_SECONDS", 0.05), \
                patch("app.routers.webhook.generate_response", new_callable=AsyncMock, side_effect=_gen_ok) as gen, \
                patch("app.routers.webhook.send_text_message", new_callable=AsyncMock), \
                patch("app.routers.webhook.send_sender_action", new_callable=AsyncMock), \
                patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"):
            await wh.process_webhook_data(_payload("gather_2", "Cho mình size L nha"))
            await asyncio.sleep(0.1)
            await wh.process_webhook_data(_payload("gather_2", "Trắng", start=10))
            return gen

    gen = asyncio.run(run())
    assert [c.args[1] for c in gen.await_args_list] == ["Cho mình size L nha", "Trắng"]


def test_gather_window_longer_when_asking_address():
    from app.config import settings
    from app.routers import webhook as wh
    with patch.object(settings, "MESSAGE_GATHER_SECONDS", 6.0), \
            patch.object(settings, "MESSAGE_GATHER_ADDRESS_SECONDS", 10.0):
        wh._conversation_history["gw_1"] = [{"role": "assistant", "content": "Anh gửi em sđt với địa chỉ để em lên đơn nha?"}]
        assert wh._gather_window("gw_1", "ok") == 10.0
        wh._conversation_history["gw_2"] = [{"role": "assistant", "content": "Anh lấy màu đen hay trắng ạ?"}]
        assert wh._gather_window("gw_2", "Trắng") == 6.0
        assert wh._gather_window("gw_2", "P Tân Mai") == 10.0
        assert wh._gather_window("gw_2", "0901234567") == 10.0
    assert wh.merge_gathered(["Tư vấn size cho mình", "Tư vấn size cho mình", "Hay XL"]) == "Tư vấn size cho mình\nHay XL"


# ---------------------------------------------------------------- tin Meta, câu AI
def test_meta_away_message_mid_chat_does_not_pause_bot():
    from app.routers import webhook as wh
    from app.services.handover_service import is_bot_paused
    psid = "meta_ngai_1"
    wh._first_contact_at[psid] = time.time() - 3600
    wh._conversation_history[psid] = [{"role": "user", "content": "Tư vấn size cho mình"}]
    payload = {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": [
        {"sender": {"id": "page"}, "recipient": {"id": psid}, "timestamp": 1,
         "message": {"is_echo": True, "mid": "meta_ngai_mid",
                     "text": "Thật ngại quá, ko biết shop có làm gì a giận ko mà a ko rep shop nữa ạ"}}]}]}
    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock) as alert:
        asyncio.run(wh.process_webhook_data(payload))
    assert not is_bot_paused(psid)[0]
    assert alert.await_count == 0


def test_ai_reply_about_not_saving_is_replaced():
    from app.services import llm_service

    async def fake_ask(*a, **k):
        return {"reply_text": "Dạ em không lưu thông tin vào hệ thống được, anh thông cảm nha.", "tool_calls_made": [],
                "order_ok": False, "order_args": None, "suggested_images": [], "busy": False}

    async def run():
        with patch.object(llm_service, "_ask_llm", new=fake_ask):
            return await llm_service.generate_response(
                [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "Dạ chào anh, anh cao nặng bao nhiêu ạ?"}],
                "shop có bán ở shopee không")

    res = asyncio.run(run())
    assert res["reply_text"] == hr.OWNER_REPLY or "chủ shop" in res["reply_text"]
    assert "hệ thống" not in res["reply_text"] and "không lưu" not in res["reply_text"]


def test_ad_greeting_sends_new_model_collages_too():
    from app.routers import webhook as wh
    camp = {"greeting_text": "Dạ em gửi anh áo bóng rổ trong quảng cáo nha, có 2 màu đen (B1) với trắng (B2), "
                             "giá 150k + 30k ship ạ.\nAnh cao nặng bao nhiêu để em chọn size chuẩn ạ?",
            "resolved_images": ["/static/products/new_models/model_B1.jpg", "/static/products/new_models/model_B2.jpg"]}
    with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as t, \
            patch("app.routers.webhook.send_image_message", new_callable=AsyncMock) as i:
        asyncio.run(wh.send_ad_greeting("greet_0512", camp))
    assert [c.args[1].rsplit("/", 1)[-1] for c in i.await_args_list] == B_FIRST
    assert "mẫu mới" in t.await_args_list[0].args[1]
    assert t.await_args_list[-1].args[1].endswith("?")


# ---------------------------------------------------------------- bấm 2 nút liền, mời mua thêm (chat thật 05/12 chiều)
def test_two_template_buttons_get_one_reply_with_price_and_photos(chats):
    reply, imgs = _turn(chats, TAPS, "Tư vấn size cho mình ⏎ Giá bao nhiêu?")
    assert imgs == B_FIRST and "150k + 30k ship" in reply and "3 áo 400k" in reply and reply.count("cao nặng") == 1


def test_upsell_at_most_once_per_chat(chats):
    for title in (FAST, SLOW, TAPS):
        bot = [r for _, r, _ in chats[title]]
        upsells = [r for r in bot if hr.upsold([r])]
        assert len(upsells) <= 1, (title, upsells)
    reply, _ = _turn(chats, TAPS, "trắng")
    assert "B2" in reply and "thêm 1 món" not in reply and "300k" not in reply


def test_upsell_complaint_gets_apology_not_discount(chats):
    reply, _ = _turn(chats, TAPS, "Đừng up-sale a nữa :))")
    assert "xin lỗi" in reply and "combo" not in reply and "300k" not in reply and "sđt" in reply
    reply, _ = _turn(chats, TAPS, "15 Lê Lợi, P Bến Thành, Q1, HCM")
    assert "em lên đơn" in reply and "Áo B2 (size M)" in reply


def test_basketball_price_question_answers_price_first():
    out = sim.simulate(False, [("gia", ["áo bóng rổ bao nhiêu", "đen"])])
    (t1, r1, i1), (t2, r2, _) = out[0][1]
    assert "150k + 30k ship" in r1[0] and "Từ áo thứ 4" in r1[0] and i1 == B_FIRST
    assert "B1 màu đen" in r2[0]
