"""
Chạy lại 18 đoạn chat thật ngày 04/12 (khách từ quảng cáo áo bóng rổ, đã ẩn tên / SĐT) và mẫu quảng cáo mới của
anh Kyle ("Tư vấn size cho mình", "Giá bao nhiêu?", khách trả lời lời chào bằng "1m70 65kg" / "170 65").
Mỗi đoạn chạy nguyên nhiều tin qua webhook thật (scripts/simulate_customers.py, REAL_CHATS_0412).

Kyle 05/12: báo giá giống quảng cáo "150k + 30k ship"; coi như không có 2XL.
File này chạy kiểu tin đầu "đủ" (AD_FIRST_REPLY_SHORT=False: bảng giá + 4 ảnh ngay tin đầu). Kiểu mặc định (như kyle nhắn
tay, chat BMăng 05/12) ở tests/test_kyle_style_0512.py.
"""
import asyncio
import importlib.util
import re
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest

from app.config import settings

_spec = importlib.util.spec_from_file_location(
    "simulate_customers_0412", Path(__file__).resolve().parent.parent / "scripts" / "simulate_customers.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)

B_PHOTOS = ["model_B1.jpg", "model_B2.jpg"]
# kyle 05/12: lần đầu gửi ảnh áo bóng rổ thì gửi kèm 2 ảnh ghép mẫu mới để khách thấy nhiều mẫu
B_FIRST = B_PHOTOS + ["mau_moi_1.png", "mau_moi_2.png"]


@pytest.fixture(scope="module")
def chats():
    with patch.object(settings, "AD_FIRST_REPLY_SHORT", False):
        return {title: [(t, "\n".join(r), imgs) for t, r, imgs in turns]
                for title, turns in sim.simulate(False, sim.REAL_CHATS_0412)}


def _turn(chats, title, text):
    for t, r, imgs in chats[title]:
        if t == text:
            return r, imgs
    raise KeyError(text)


def test_no_automatic_issues_in_real_chats(chats):
    problems = []
    for title, turns in chats.items():
        prev = ()
        for text, reply, imgs in turns:
            for i in sim.find_issues(text, reply.split("\n") if reply else [], imgs, prev):
                problems.append(f"{title} / '{text}': {i}")
            if not sim._skip_check(text):
                prev = tuple(reply.split("\n"))
    assert not problems, "\n".join(problems)


def test_bot_never_says_old_price_or_cream_or_newest_collage_to_ad_customers(chats):
    for title, turns in chats.items():
        if "K1 " in title:
            continue  # anh Kyle tự test, không phải khách quảng cáo
        for text, reply, imgs in turns:
            assert "gồm ship" not in reply and "180k (gồm" not in reply, (title, text, reply)
            assert "kem" not in reply.lower() or "không có màu kem" in reply, (title, text, reply)
            assert "2 mẫu mới nhất" not in reply, (title, text, reply)
            # ảnh ghép mẫu mới chỉ gửi kèm ảnh áo bóng rổ (khách quảng cáo luôn thấy áo mình bấm vào)
            assert "mau_moi_1.png" not in imgs or imgs[:2] == B_PHOTOS, (title, text, imgs)


def test_meta_notices_get_no_reply(chats):
    for title, turns in chats.items():
        for text, reply, imgs in turns:
            if text.startswith(("[META]", "[LẶP]")):
                assert not reply and not imgs, (title, text, reply)


@pytest.mark.parametrize("title,text", [
    ("04/12 K4 hỏi size", "Áo có size nào?"),
    ("04/12 K9 số đo viết liền", "Áo có size nào?"),
    ("04/12 K10 hỏi size, không có thông báo quảng cáo", "Áo có size nào?"),
    ("Quảng cáo mới: Tư vấn size", "Tư vấn size cho mình"),
])
def test_size_question_gets_sizes_photos_price_and_measure_question(chats, title, text):
    reply, imgs = _turn(chats, title, text)
    assert "S, M, L, XL" in reply
    assert imgs == B_FIRST
    assert "150k + 30k ship" in reply
    assert "cao nặng" in reply.split("\n")[-1] and reply.rstrip().endswith("?")


@pytest.mark.parametrize("title,text", [
    ("Quảng cáo mới: Giá bao nhiêu, trả lời số trơn", "Giá bao nhiêu?"),
    ("04/12 K3 hỏi freeship", "Có freeship cho đơn hàng dưới 300k không?"),
])
def test_price_question_quotes_like_the_ad_with_photos(chats, title, text):
    reply, imgs = _turn(chats, title, text)
    assert "150k + 30k ship" in reply and "300k" in reply
    assert imgs == B_FIRST
    assert "cao nặng" in reply.split("\n")[-1]


def test_bare_numbers_reply_to_ad_greeting(chats):
    reply, imgs = _turn(chats, "Quảng cáo mới: Giá bao nhiêu, trả lời số trơn", "170 65")
    assert "1m70 65kg" in reply and "áo M" in reply and "đen hay trắng" in reply
    reply, imgs = _turn(chats, "Quảng cáo mới: trả lời lời chào bằng số đo", "1m80 85kg")
    assert "áo XL" in reply and imgs == B_FIRST and "150k + 30k ship" in reply and "đen hay trắng" in reply
    reply, _ = _turn(chats, "Quảng cáo mới: Giá bao nhiêu, trả lời số trơn", "lấy 1 đen 1 trắng")
    assert "B1, B2 là 300k freeship" in reply and "sđt" in reply


def test_new_ad_flow_closes_the_order(chats):
    reply, _ = _turn(chats, "Quảng cáo mới: Tư vấn size", "đen")
    assert "áo bóng rổ B1 màu đen giá 150k + 30k ship" in reply and "sđt" in reply
    reply, _ = _turn(chats, "Quảng cáo mới: Tư vấn size", "15 lê lợi q1 hcm")
    assert "lên đơn" in reply and "Áo B1 (size M)" in reply and "180k (150k + 30k ship)" in reply
    assert "?" not in reply  # đơn đã chốt: chỉ cảm ơn, không hỏi thêm


def test_162_63kg_is_height_and_weight(chats):
    reply, _ = _turn(chats, "04/12 K9 số đo viết liền", "162.63kg")
    assert "1m62 63kg" in reply and "chật" not in reply and "162kg" not in reply


def test_one_shirt_asks_black_or_white(chats):
    reply, imgs = _turn(chats, "04/12 K8 lấy 1 áo đen, muốn rộng", "Cho mình 1 áo với")
    assert "đen (B1) hay trắng (B2)" in reply and "mẫu số mấy" not in reply and imgs == B_FIRST
    reply, _ = _turn(chats, "04/12 K8 lấy 1 áo đen, muốn rộng", "Mình cao m76 nặng 90kg")
    assert "áo XL" in reply and "sđt" in reply and "quần" not in reply
    reply, _ = _turn(chats, "04/12 K8 lấy 1 áo đen, muốn rộng", "Mình muốn mặc áo rộng chút")
    assert "XL là size lớn nhất" in reply and "sđt" in reply and "thêm quần" not in reply
    reply, _ = _turn(chats, "04/12 K8 lấy 1 áo đen, muốn rộng", "Nhed ạ")
    assert "sđt" in reply and "120k" not in reply


def test_colour_question_only_black_and_white(chats):
    reply, imgs = _turn(chats, "04/12 K11 hỏi màu, chọn kem", "Áo có màu gì?")
    assert "đen (B1)" in reply and "trắng (B2)" in reply and "kem" not in reply and imgs == B_FIRST
    reply, _ = _turn(chats, "04/12 K11 hỏi màu, chọn kem", "Kem")
    assert "không có màu kem" in reply and "đen (B1)" in reply


def test_black_price_question(chats):
    reply, imgs = _turn(chats, "04/12 K6 áo đen bn", "áo đen bn shop")
    # kyle 05/12: báo đủ bậc giá, mỗi bậc 1 dòng
    assert "áo bóng rổ B1 màu đen giá:\n1 áo: 150k + 30k ship" in reply and "3 áo: 400k" in reply and "130k" in reply
    assert imgs == ["model_B1.jpg"]


def test_no_2xl_and_height_after_weight(chats):
    reply, imgs = _turn(chats, "04/12 K14 hỏi 2XL, 102kg", "có 2XL không?")
    assert "không có 2XL" in reply and "XL" in reply and imgs == B_FIRST
    reply, _ = _turn(chats, "04/12 K14 hỏi 2XL, 102kg", "cao m93 . số đo như này ha em?")
    assert "1m93 102kg" in reply and "áo XL" in reply
    reply, _ = _turn(chats, "04/12 K14 hỏi 2XL, 102kg", "hello 👋")
    assert "chủ shop" not in reply and reply.rstrip().endswith("?")
    reply, _ = _turn(chats, "04/12 K14 hỏi 2XL, 102kg", "cần người tư vấn")
    assert "nhân viên" in reply
    reply, _ = _turn(chats, "Quảng cáo mới: trả lời lời chào bằng số đo", "có 2XL không")
    assert "không có 2XL" in reply and "vừa" not in reply.split("\n")[-1]


def test_fabric_typo_answered(chats):
    reply, imgs = _turn(chats, "04/12 K7 xem chất vải", "Xem chat vãi shop")
    assert "cotton 100%" in reply and imgs == B_FIRST


def test_double_tap_answered_once(chats):
    reply, imgs = _turn(chats, "04/12 K15 bấm 2 lần màu trắng size M", "Màu trắng còn sẵn size M không?")
    assert "B2 màu trắng còn size M" in reply and imgs == ["model_B2.jpg"]


# ---------------------------------------------------------------- báo Telegram khi khách bỏ dở giỏ hàng

def _prof(minutes_ago, **gio):
    return {"gio_hang": {"ao": ["B1"], "quan": [], **gio}, "size_ao": "L", "can_nang": 75, "chieu_cao": 1.75,
            "last_msg_at": (datetime(2026, 12, 4, 12, 0) - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S"),
            "last_msg_text": "Mình lấy mẫu basketball màu đen nha"}


def test_stale_cart_found_after_10_minutes_once():
    from app.services.followup_service import find_stale_carts
    now = datetime(2026, 12, 4, 12, 0)
    customers = {"k_fresh": _prof(3), "k_stale": _prof(15), "k_old": _prof(60 * 30),
                 "k_done": _prof(20, sdt="0901", dia_chi="x", da_len_don="sig"), "k_empty": {**_prof(20), "gio_hang": {}}}
    found = find_stale_carts(customers, now=now, minutes=10)
    assert [c["sender_id"] for c in found] == ["k_stale"]
    assert found[0]["items"] == ["áo B1"] and found[0]["missing"] == ["SĐT", "địa chỉ"]
    # Đã báo cho giỏ này rồi thì không báo lại; khách đổi giỏ thì báo lại
    customers["k_stale"]["cart_alert_sig"] = found[0]["signature"]
    assert not find_stale_carts(customers, now=now, minutes=10)
    customers["k_stale"]["gio_hang"]["ao"] = ["B1", "B2"]
    assert [c["sender_id"] for c in find_stale_carts(customers, now=now, minutes=10)] == ["k_stale"]


def test_stale_cart_with_contact_but_no_size_still_alerts():
    """Khách 120kg chọn 4 món, cho SĐT + địa chỉ nhưng không có size: bot không lên đơn được, phải báo chủ shop."""
    from app.services.followup_service import find_stale_carts
    p = _prof(12, sdt="0901234590", dia_chi="12 nguyễn trãi q5")
    p["size_ao"] = None
    found = find_stale_carts({"k": p}, now=datetime(2026, 12, 4, 12, 0), minutes=10)
    assert found and found[0]["missing"] == ["size (cao nặng người mặc)"]


def test_stale_cart_alert_text():
    from app.services import telegram_service
    sent = {}

    async def fake_send(msg, reply_markup=None, **kw):
        sent["msg"], sent["kb"] = msg, reply_markup
        return True

    with patch.object(telegram_service, "send_telegram_message", side_effect=fake_send):
        ok = asyncio.run(telegram_service.send_stale_cart_alert("psid_1", "Khách A", _prof(15), ["áo B1"], ["SĐT", "địa chỉ"], 15))
    assert ok
    assert "CHƯA CHỐT ĐƠN" in sent["msg"] and "bóng rổ đen" in sent["msg"] and "1m75" in sent["msg"]
    assert "SĐT và địa chỉ" in sent["msg"] and "15 phút" in sent["msg"] and "basketball màu đen" in sent["msg"]
    assert "psid_1" in str(sent["kb"])


def test_check_stale_carts_skips_paused_and_marks_sent():
    from app.services import followup_service
    saved = {}
    with patch("app.services.customer_service._load_customers", return_value={"a": _prof(15), "b": _prof(15)}), \
            patch("app.services.customer_service.save_customer_profile", side_effect=lambda sid, **kw: saved.update({sid: kw})), \
            patch("app.services.handover_service.is_bot_paused", side_effect=lambda sid: (sid == "b", 0)), \
            patch("app.services.facebook_service.get_customer_name", new_callable=AsyncMock, return_value="Khách"), \
            patch("app.services.telegram_service.send_stale_cart_alert", new_callable=AsyncMock, return_value=True) as alert, \
            patch.object(followup_service, "datetime") as dt:
        dt.now.return_value = datetime(2026, 12, 4, 12, 0)
        dt.strptime = datetime.strptime
        n = asyncio.run(followup_service.check_stale_carts())
    assert n == 1 and alert.await_count == 1 and alert.await_args[0][0] == "a"
    assert set(saved) == {"a", "b"}  # người thật đang chat với "b": không báo, nhưng đánh dấu để không báo lại


# ---------------------------------------------------------------- nhận ra quảng cáo

def test_unmatched_ad_uses_featured_basketball_and_ad_name_refines():
    from app.services.ad_service import featured_models, refine_campaign_by_names, resolve_ad_campaign
    assert featured_models() == ["B1", "B2"]
    camp = resolve_ad_campaign({"source": "ADS", "ad_id": "999", "ads_context_data": {"ad_title": "Ưu đãi hôm nay"}})
    assert camp["id"] == "basketball" and camp["matched_by"] == "default"
    # Tên quảng cáo trên Meta nói rõ là quần short: đổi sang đúng chiến dịch, giữ ad_id
    better = refine_campaign_by_names(camp, {"ad_name": "Quần short đen 1012", "adset_name": "nam 20-40"})
    assert better["id"] == "quan_short" and better["ad_id"] == "999" and better["matched_by"] == "ad_name"
    # Tên "bong rỗ 22-40m": vẫn là áo bóng rổ
    assert refine_campaign_by_names(camp, {"adset_name": "bong rỗ 22-40m"})["id"] == "basketball"
    # Quảng cáo đã nhận ra đúng thì không đổi
    exact = dict(camp, matched_by="post_id")
    assert refine_campaign_by_names(exact, {"ad_name": "Quần short"}) is exact


def test_freeship_question_in_ad_referral_is_answered_not_just_greeted():
    """Trước đây chữ "hi" nằm trong "freeship" làm bot chỉ chào lại, không trả lời câu khách hỏi (chat thật K3)."""
    from starlette.testclient import TestClient
    from app.main import app
    client = TestClient(app)
    payload = {"object": "page", "entry": [{"messaging": [{
        "sender": {"id": "k3_freeship"}, "recipient": {"id": "page"},
        "message": {"mid": "mid.k3.1", "text": "Có freeship cho đơn hàng dưới 300k không?",
                    "referral": {"source": "ADS", "ad_id": "123", "ads_context_data": {"ad_title": "Áo Basketball"}}}}]}]}
    with patch("app.routers.webhook.send_text_message", new_callable=AsyncMock) as t, \
            patch("app.routers.webhook.send_image_message", new_callable=AsyncMock) as i, \
            patch("app.routers.webhook.send_image_grid", new_callable=AsyncMock), \
            patch("app.routers.webhook.send_sender_action", new_callable=AsyncMock), \
            patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"), \
            patch("app.routers.webhook.label_customer", new_callable=AsyncMock), \
            patch("app.services.telegram_service.send_ad_referral_alert", new_callable=AsyncMock), \
            patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=AssertionError("không được hỏi GPT")):
        client.post("/webhook", json=payload)
    texts = " ".join(c.args[1] for c in t.await_args_list)
    assert "150k + 30k ship" in texts and "300k" in texts
    # kiểu mặc định: chữ ngắn trả lời câu hỏi + ảnh B1 B2 + 2 ảnh mẫu mới + xin cao nặng
    # (kyle 06/12: "bot trả lời ok rồi nhưng ko có gửi hình ảnh cho khách")
    assert len(i.await_args_list) == 4 and "cao nặng" in texts


def test_duplicate_text_within_90s():
    from app.routers import webhook as wh
    wh._last_text_seen.clear()
    assert not wh.is_duplicate_text("dup1", "Màu trắng còn sẵn size M không?")
    assert wh.is_duplicate_text("dup1", "màu trắng còn sẵn size M không")
    assert not wh.is_duplicate_text("dup1", "ok")  # câu ngắn ("ok", "dạ") khách hay nhắn lại: vẫn trả lời
    assert not wh.is_duplicate_text("dup1", "ok")
    assert not wh.is_duplicate_text("dup2", "Màu trắng còn sẵn size M không?")


def test_meta_ad_notice_marks_customer_as_ad_customer():
    from app.routers import webhook as wh
    from app.services.customer_service import get_customer_profile
    wh._first_contact_at.pop("meta_notice_1", None)
    wh._conversation_history.pop("meta_notice_1", None)
    wh._note_ad_reply("meta_notice_1")
    assert (get_customer_profile("meta_notice_1") or {}).get("ad_models") == ["B1", "B2"]
    assert "meta_notice_1" in wh._first_contact_at


def test_find_issues_flags_old_wording():
    assert "giá cũ '180k gồm ship'" in sim.find_issues("giá sao", ["Dạ 1 món 180k (gồm ship) ạ. Anh lấy không ạ?"], [])
    assert "áo bóng rổ không có màu kem" in sim.find_issues(
        "áo có màu gì", ["Dạ áo bóng rổ có màu trắng, kem và đen ạ. Anh ưng màu nào?"], [])
    assert "nói '2 mẫu mới nhất' mà gửi ảnh áo bóng rổ" in sim.find_issues(
        "áo có size nào", ["Em gửi anh 2 mẫu mới nhất nha, anh ưng mẫu nào ạ?"], B_PHOTOS)
    assert not sim.find_issues("1m70 65kg", ["Dạ 1m70 65kg mặc áo M nha anh.", "Anh lấy màu đen hay trắng ạ?"], [])
