"""
Kyle 05/12 tối:
- "khách bên instagram vào bot ko có chat": webhook nhận object "instagram", cùng bot trả lời qua Send API.
- "bot báo giá có 3 áo và áo thứ 4 chỉ thêm 130k ... và xuống dòng nhìn cho chuyên nghiệp": bảng giá đủ bậc, mỗi bậc 1 dòng.
- "đọc lại tin nhắn BMăng bên instagram đó là a tự nhắn tin cho khách e hãy học hỏi": tin đầu chỉ chào + xin cao nặng,
  báo size 1 câu, ảnh gửi lúc báo size, giá khi khách hỏi.
- Kyle 06/12: dài áo (vai, ngực) chỉ nói khi khách hỏi, theo bảng size, không dùng cột cân nặng của bảng.
- "sao hôm nay có 3-4 đơn sao báo cáo 22h nó vẫn báo là 0 đơn": báo cáo đọc thêm số đơn Meta ghi nhận.
"""
import asyncio
import importlib.util
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import settings
from app.routers import webhook as wh
from app.services import facebook_service as fb
from app.services import human_reply as hr

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_kyle", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

B_FIRST = ["model_B1.jpg", "model_B2.jpg", "mau_moi_1.png", "mau_moi_2.png"]


# ---------------------------------------------------------------- bảng giá
def test_price_ladder_one_tier_per_line():
    lines = hr.PRICE_QUOTE.split("\n")
    assert lines[1:5] == ["1 áo: 150k + 30k ship", "2 áo: 300k freeship", "3 áo: 400k freeship",
                          "Từ áo thứ 4 chỉ thêm 130k/áo thôi ạ 🔥"]
    assert "đồng giá" in lines[-1] and "kiểm tra hàng" in lines[-1]
    assert hr.PRICE_TABLE.split("\n")[1:] == ["1 món: 150k + 30k ship", "2 món: 300k freeship", "3 món: 400k freeship",
                                             "Từ món thứ 4 chỉ thêm 130k/món thôi ạ 🔥"]
    # bảng giá nhiều dòng gửi thành 1 tin, không bị tách lẻ từng dòng
    assert hr.split_bubbles(hr.PRICE_QUOTE) == [hr.PRICE_QUOTE]
    # đã báo đủ bậc thì tính là đã mời lấy thêm (không mời lại "2 món 300k")
    assert hr.upsold([hr.PRICE_QUOTE])
    # FAQ giảm giá + ship: bảng giá nhiều dòng để cuối, không dính vào câu khác
    out = hr.answer_policy_question("có giảm giá không, ship bao nhiêu")
    assert out.endswith("Từ món thứ 4 chỉ thêm 130k/món thôi ạ 🔥") and "\n2 món: 300k freeship\n" in out


def test_code_price_said_short_after_ladder():
    assert "3 áo: 400k" in hr.code_price_reply("áo 46", None, [])
    assert hr.code_price_reply("áo 46", None, [hr.PRICE_QUOTE]).startswith("Dạ áo 46 cũng giá 150k + 30k ship")


# ---------------------------------------------------------------- như kyle nhắn tay
def test_ten_goi():
    assert hr.ten_goi("Âu Hùng") == "Hùng"
    assert hr.ten_goi("Nguyễn Văn Măng") == "Măng"
    assert hr.ten_goi("BMăng") == "" and hr.ten_goi("Khách hàng") == "" and hr.ten_goi("shop 123 abc") == ""
    assert hr.ask_measure_greeting("Măng").startswith("Dạ chào anh Măng, anh cho em xin chiều cao cân nặng")


def test_bmang_chat_replayed_like_kyle():
    out = sim.simulate(False, [(f"{t} [kyle]", turns) for t, turns in sim.REAL_CHATS_0512 if "BMăng" in t])
    turns = {t: ("\n".join(r), imgs) for t, r, imgs in out[0][1]}
    reply, imgs = turns["Tư vấn size cho mình"]
    # chữ ngắn như kyle, nhưng ảnh gửi ngay tin đầu (kyle 06/12: "ko có gửi hình ảnh cho khách")
    assert imgs == B_FIRST and "chiều cao cân nặng" in reply and "150k" not in reply
    assert reply.rstrip().endswith("?") and reply.index("mẫu áo") < reply.index("chiều cao")
    reply, imgs = turns["m82 nặng 95 ạ"]
    assert "1m82 95kg" in reply and "áo XL" in reply and "dài" not in reply  # dài áo chỉ nói khi khách hỏi (kyle 06/12)
    assert imgs == []
    reply, imgs = turns["ngoài áo đấy còn mẫu áo nào nữa ko ạ, nếu có xin xem ạ"]
    assert "hơn 50 mẫu" in reply and len(imgs) >= 5
    reply, _ = turns["bao nhiêu 1 cái ạ"]
    assert "150k + 30k ship" in reply and "3 món: 400k freeship" in reply and "130k" in reply
    reply, imgs = turns["ok gửi thêm mấy mẫu mới mình xem"]
    assert imgs == ["mau_moi_1.png", "mau_moi_2.png"]  # không gửi lại y chang cả album
    reply, imgs = turns["sao k có mẫu bóng rổ nãy nhỉ"]
    assert "B1" in reply and "B2" in reply and imgs == ["model_B1.jpg", "model_B2.jpg"]
    assert (1, 4) not in sim.AI_TURNS and (1, 6) not in sim.AI_TURNS  # code trả lời, không hỏi GPT


def test_greeting_uses_customer_name():
    from app.services.llm_service import generate_response
    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=AssertionError("không được hỏi GPT")):
        res = asyncio.run(generate_response([], "Tư vấn size cho mình", customer_name="Âu Hùng"))
    assert res["reply_text"] == "Dạ chào anh Hùng, em gửi anh mẫu áo bên em nha."
    assert [i.rsplit("/", 1)[-1] for i in res["suggested_images"]] == B_FIRST
    assert "chiều cao cân nặng" in res["follow_up_text"]  # câu hỏi gửi sau ảnh


def test_full_first_turn_still_available():
    from app.services.llm_service import generate_response
    with patch.object(settings, "AD_FIRST_REPLY_SHORT", False), \
            patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=AssertionError("không được hỏi GPT")):
        res = asyncio.run(generate_response([], "Tư vấn size cho mình"))
    assert [i.rsplit("/", 1)[-1] for i in res["suggested_images"]] == B_FIRST
    assert "\n3 áo: 400k freeship\n" in res["reply_text"]


def test_all_simulated_chats_have_no_issues_in_default_mode():
    problems = []
    # tên khác để mã khách / mã tin không trùng các file test khác đã chạy cùng đoạn chat
    chats = [(f"{t} [mặc định]", turns) for t, turns in sim.REAL_CHATS_0412 + sim.REAL_CHATS_0512]
    for title, turns in sim.simulate(False, chats):
        prev = ()
        for text, replies, imgs in turns:
            for i in sim.find_issues(text, replies, imgs, prev):
                problems.append(f"{title} / '{text}': {i}")
            if not sim._skip_check(text):
                prev = tuple(replies)
    assert not problems, "\n".join(problems)


# ---------------------------------------------------------------- Instagram
def _ig_event(igsid, text, mid):
    return {"object": "instagram", "entry": [{"id": "17841400000000000", "time": 1, "messaging": [
        {"sender": {"id": igsid}, "recipient": {"id": "17841400000000000"}, "timestamp": 1,
         "message": {"mid": mid, "text": text}}]}]}


def test_instagram_message_gets_bot_reply():
    from starlette.testclient import TestClient
    from app.main import app
    texts = []
    with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock,
               side_effect=lambda s, t, *a, **k: texts.append((s, t))), \
            patch("app.routers.webhook.send_image_message", new_callable=AsyncMock), \
            patch("app.routers.webhook.send_sender_action", new_callable=AsyncMock), \
            patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"):
        res = TestClient(app).post("/webhook", json=_ig_event("ig_user_1", "Giá bao nhiêu?", "ig_mid_1"))
    assert res.json()["status"] == "EVENT_RECEIVED"
    assert texts and texts[0][0] == "ig_user_1" and "150k + 30k ship" in texts[0][1]
    assert fb.is_instagram("ig_user_1") and not fb.is_instagram("messenger_user_1")


def test_instagram_echo_from_shop_pauses_bot_like_messenger():
    from app.services.handover_service import is_bot_paused
    fb.mark_instagram("ig_user_2")
    echo = {"object": "instagram", "entry": [{"id": "17841400000000000", "time": 1, "messaging": [
        {"sender": {"id": "17841400000000000"}, "recipient": {"id": "ig_user_2"}, "timestamp": 1,
         "message": {"mid": "ig_echo_1", "text": "Dạ a Măng mặc size XL bên e đẹp đó a", "is_echo": True}}]}]}
    import time
    wh._first_contact_at["ig_user_2"] = time.time() - 120  # khách nhắn từ 2 phút trước, giờ chủ shop vào trả lời
    with patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock), \
            patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"):
        asyncio.run(wh.process_webhook_data(echo))
    assert is_bot_paused("ig_user_2")[0]


def _resp(body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = body
    return r


def test_instagram_send_payloads():
    fb.mark_instagram("ig_user_3")
    posts = []

    async def fake_post(self, url, json=None, data=None, files=None, **k):
        posts.append({"url": url, "json": json, "data": data, "files": files})
        return _resp({"message_id": f"m{len(posts)}"})

    with patch.object(settings, "FB_PAGE_ACCESS_TOKEN", "tok"), patch("httpx.AsyncClient.post", fake_post):
        asyncio.run(fb.send_text_message("ig_user_3", "Dạ chào anh"))
        asyncio.run(fb.send_image_message("ig_user_3", "/static/products/new_models/model_B1.jpg"))
        asyncio.run(fb.send_text_message("fb_user_3", "Dạ chào anh"))
    ig_text, ig_img, fb_text = posts
    assert "notification_type" not in ig_text["json"] and ig_text["json"]["recipient"] == {"id": "ig_user_3"}
    # Instagram: ảnh gửi bằng URL (không upload file), không có is_reusable
    assert ig_img["files"] is None and ig_img["json"]["message"]["attachment"]["payload"] == {
        "url": fb._resolve_image_url("/static/products/new_models/model_B1.jpg")}
    assert "notification_type" in fb_text["json"]


def test_instagram_customer_name_uses_name_or_username():
    fb.mark_instagram("ig_user_4")
    from app.services.customer_service import save_customer_profile
    save_customer_profile("ig_user_4", ten_khach_hang="Khách hàng")

    async def fake_get(self, url, params=None, **k):
        assert params["fields"] == "name,username"
        return _resp({"name": None, "username": "bmang_gym"})

    with patch.object(settings, "FB_PAGE_ACCESS_TOKEN", "tok"), patch("httpx.AsyncClient.get", fake_get):
        assert asyncio.run(fb.get_customer_name("ig_user_4")) == "@bmang_gym"


def test_telegram_button_opens_instagram_inbox():
    from app.services.telegram_service import _chat_button
    fb.mark_instagram("ig_user_5")
    assert "instagram" in _chat_button("ig_user_5")["url"]
    assert "messenger?selected_item_id=fb_user_5" in _chat_button("fb_user_5")["url"]


# ---------------------------------------------------------------- báo cáo 22h
def test_daily_report_counts_meta_orders():
    from app.services import telegram_service as tg
    sent = []
    meta_row = {"data": [{"spend": "205000", "actions": [
        {"action_type": "onsite_conversion.messaging_conversation_started_7d", "value": "16"},
        {"action_type": "onsite_conversion.purchase", "value": "3"}],
        "action_values": [{"action_type": "onsite_conversion.purchase", "value": "880000"}]}]}

    async def fake_send(msg, *a, **k):
        sent.append(msg)
        return True

    with patch.object(tg, "send_telegram_message", side_effect=fake_send):
        asyncio.run(tg.send_daily_revenue_report("2026-12-05"))
        with patch.object(settings, "FB_AD_ACCOUNT_ID", "act_1"), patch.object(settings, "FB_ADS_ACCESS_TOKEN", "x"), \
                patch("app.services.meta_ads_service._request", new_callable=AsyncMock, return_value=meta_row) as req:
            asyncio.run(tg.send_daily_revenue_report("2026-12-05"))
    assert "chưa đặt FB_AD_ACCOUNT_ID" in sent[0]
    assert "<b>3</b> đơn – <b>880.000đ</b>" in sent[1] and "205.000đ" in sent[1] and "68.333đ" in sent[1]
    assert "chưa ghi nhận đơn nào" not in sent[1]
    assert json.loads(req.await_args.args[2]["time_range"]) == {"since": "2026-12-05", "until": "2026-12-05"}


# ---------------------------------------------------------------- số đo áo (kyle 06/12)
# "cái chỗ chiều dài áo khách hỏi hả nói ... trả lời theo thông số của bảng size này đừng để ý tới cân nặng của bảng này"
def test_measure_reply_follows_size_chart():
    assert hr.measure_reply("áo l dài bao nhiêu") == "Dạ áo size L dài 74cm nha anh."
    assert hr.measure_reply("vai rộng bao nhiêu", known_size="XL") == "Dạ áo size XL vai 56cm nha anh."
    assert hr.measure_reply("size m ngực bao nhiêu") == "Dạ áo size M ngực 54cm nha anh."
    assert hr.measure_reply("áo dài bao nhiêu vậy") == "Dạ áo dài từ 70cm (size S) tới 75cm (size XL) nha anh."
    full = hr.measure_reply("cho mình xin thông số áo")
    assert full.splitlines()[1:] == ["Size S: vai 51cm, ngực 52cm, dài 70cm", "Size M: vai 53cm, ngực 54cm, dài 72cm",
                                     "Size L: vai 55cm, ngực 56cm, dài 74cm", "Size XL: vai 56cm, ngực 58cm, dài 75cm"]
    assert "kg" not in full  # không dùng cột cân nặng của bảng size
    assert hr.measure_reply("áo này mặc có bị ngắn không shop", known_size="M") == \
        "Dạ áo size M dài 72cm, bên em làm form rộng anh yên tâm nha."


def test_measure_only_when_asked_in_chat():
    chat = [("Đo áo [kyle 06/12]", ["Tư vấn size cho mình", "1m75 70kg", "áo dài bao nhiêu vậy shop",
                                    "vai rộng nhiêu", "size L ngực bao nhiêu"])]
    out = sim.simulate(False, chat)
    turns = {t: ("\n".join(r), imgs) for t, r, imgs in out[0][1]}
    assert turns["Tư vấn size cho mình"][1] == B_FIRST
    reply, imgs = turns["1m75 70kg"]
    assert "áo M" in reply and "cm" not in reply and imgs == []
    reply, imgs = turns["áo dài bao nhiêu vậy shop"]
    assert "size M dài 72cm" in reply and "bang_size.jpg" not in " ".join(imgs) and reply.rstrip().endswith("?")
    reply, _ = turns["vai rộng nhiêu"]
    assert "size M vai 53cm" in reply
    reply, _ = turns["size L ngực bao nhiêu"]
    assert "size L ngực 56cm" in reply
    assert not [k for k in sim.AI_TURNS if k[0] == 0 and k[1] >= 2]  # code trả lời, không hỏi GPT


# ---------------------------------------------------------------- ảnh mẫu bán chạy (kyle 06/12)
# "áo mẫu 4 mẫu 6 mẫu 9 mẫu 10 bán rất chạy e có cách nào thêm hình vào trong 2 hình mới gửi khách"
def test_best_sellers_in_first_collage():
    # kyle: "sửa ảnh mẫu mới 1 thêm 4 món đó vào ảnh mẫu mới"
    from app.services.new_models_service import find_model_by_id
    from app.tools.business_rules import tim_anh_san_pham
    for code in ("4", "6", "9", "10", "R1", "R4"):
        want = "/static/products/mau_moi_2.png" if code.startswith("R") else "/static/products/mau_moi_1.png"
        assert find_model_by_id(code)["image_url"] == want, code
    # khách xin xem riêng 1 mẫu thì gửi ảnh riêng của mẫu, không gửi lại ảnh tổng hợp
    assert tim_anh_san_pham("4")["image_urls"] == ["/static/products/nhom_1.jpg"]
    assert tim_anh_san_pham("10")["image_urls"] == ["/static/products/nhom_2.jpg"]
    assert tim_anh_san_pham("R1")["image_urls"] == ["/static/products/mau_moi_2.png"]


def test_described_print_asks_model_number_not_ad_model():
    out = sim.simulate(False, [("Bán chạy [kyle 06/12]", ["Giá bao nhiêu?", "cái đầu lâu còn ko", "175 72", "mẫu 10 nha"])])
    turns = {t: ("\n".join(r), imgs) for t, r, imgs in out[0][1]}
    reply, _ = turns["cái đầu lâu còn ko"]
    assert "B1" not in reply and "số mẫu" in reply  # "cái đầu lâu" không phải "cái đầu" (cái thứ nhất)
    reply, _ = turns["mẫu 10 nha"]
    assert "áo 10" in reply and "sđt" in reply


def test_size_said_again_is_not_called_a_change():
    assert hr.size_change_reply("L", "size l") == "Dạ em ghi size L cho anh rồi nha."
    assert hr.size_change_reply("M", "đổi sang m được ko").startswith("Dạ được anh, em đổi qua size M")
