"""Test agent fanpage với AI, ComfyUI, Facebook và Telegram GIẢ (không gọi mạng thật).

Chạy:  cd marketing && python -m pytest tests -q
"""
import io
import sys
import json
import asyncio
from datetime import datetime
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fanpage_agent as fa  # noqa: E402
import workflow_api  # noqa: E402


def _png(color=(200, 50, 50), size=(1080, 1920)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class FakeResp:
    def __init__(self, data, status=200):
        self._d, self.status_code, self.text = data, status, json.dumps(data)

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(fa, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(fa, "FB_PAGE_ID", "123")
    monkeypatch.setattr(fa, "FB_PAGE_ACCESS_TOKEN", "PAGE_TOKEN")
    monkeypatch.setattr(fa, "OPENAI_API_KEY", "sk-test")
    monkeypatch.setattr(fa, "GEMINI_API_KEY", "")
    monkeypatch.setattr(fa, "FANPAGE_ADMIN_CHAT_ID", "")
    monkeypatch.setattr(fa, "FANPAGE_USE_COMFYUI", True)
    fa.drafts.clear()
    calls = {"openai": [], "graph": [], "qwen": []}

    def fake_post(url, **kw):
        if "openai.com" in url:
            calls["openai"].append(kw["json"])
            return FakeResp({"choices": [{"message": {"content": json.dumps({
                "caption": "Áo bóng rổ đen lên form cực chất 🏀\nCotton 260GSM dày dặn\n💰 " + fa.FANPAGE_PRICE_TEXT
                           + "\n👉 Inbox shop chiều cao cân nặng để chọn size\n#FITMAN #aogym",
                "scene": "Standing on a basketball court at sunset"})}}]})
        if "graph.facebook.com" in url:
            calls["graph"].append({"url": url, **kw})
            return FakeResp({"id": "999", "post_id": "123_999"})
        raise AssertionError(url)

    monkeypatch.setattr(fa.requests, "post", fake_post)
    monkeypatch.setattr(workflow_api, "upload_image", lambda b, name: name)

    def fake_qwen(raw_ui, name, prompt, client_id, seed=None, status_callback=None):
        calls["qwen"].append({"name": name, "prompt": prompt, "seed": seed, "nodes": len(raw_ui.get("nodes", []))})
        return _png((10, 10, 10)), "out.png"

    monkeypatch.setattr(workflow_api, "execute_phase1_qwen", fake_qwen)
    return calls


def test_catalog_and_find_product():
    cat = fa.load_catalog()
    assert len(cat) >= 50
    assert fa.find_product("b1", cat)["id"] == "B1"
    assert fa.find_product("CBUM_12", cat)["id"] == "CBUM_12"
    assert fa.find_product("cbum 12".replace(" ", ""), cat)["id"] == "CBUM_12"
    assert fa.find_product("W2", cat)["id"] == "WOLVES_02"
    assert fa.find_product("Q4", cat)["id"] == "SHORT_Q4"
    assert fa.find_product("sale", cat) is None


def test_pick_product_prefers_never_posted():
    cat = fa.load_catalog()[:3]
    hist = [{"product_id": cat[0]["id"]}, {"product_id": cat[1]["id"]}]
    assert fa.pick_product(cat, hist)["id"] == cat[2]["id"]
    hist.append({"product_id": cat[2]["id"]})
    assert fa.pick_product(cat, hist)["id"] == cat[0]["id"]  # đăng lâu nhất
    with pytest.raises(ValueError):
        fa.pick_product(cat, hist, "ZZZ9")


def test_full_pipeline_draft_then_publish(env):
    d = fa.create_draft("B1", "sale cuối tuần")
    # AI nhận đúng thông tin sản phẩm + bảng giá + ý tưởng
    sent = env["openai"][0]["messages"][1]["content"]
    assert "B1" in sent and "sale cuối tuần" in sent and fa.FANPAGE_PRICE_TEXT in sent
    # Qwen được gọi với ảnh sản phẩm B1 và bối cảnh AI viết
    assert env["qwen"][0]["name"] == "fanpage_B1.png"
    assert "basketball court" in env["qwen"][0]["prompt"]
    assert env["qwen"][0]["nodes"] > 0
    assert d["image_note"] == "ảnh Qwen tạo mới"
    assert d["image"][:2] == b"\xff\xd8"  # JPEG
    assert not env["graph"]  # chưa đăng khi chưa duyệt

    post_id = fa.publish_draft(d)
    assert post_id == "123_999"
    g = env["graph"][0]
    assert g["url"].endswith("/123/photos")
    assert g["data"]["access_token"] == "PAGE_TOKEN" and g["data"]["message"] == d["caption"]
    assert g["files"]["source"][1][:2] == b"\xff\xd8"
    st = fa.load_state()
    assert st["history"][-1]["product_id"] == "B1" and st["history"][-1]["post_id"] == "123_999"
    assert d["id"] not in fa.drafts


def test_comfyui_down_uses_original_photo(env, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("ComfyUI không chạy")
    monkeypatch.setattr(workflow_api, "execute_phase1_qwen", boom)
    d = fa.create_draft("B2")
    assert "ảnh sản phẩm gốc" in d["image_note"] and "ComfyUI" in d["image_note"]
    assert d["image"][:2] == b"\xff\xd8"


def test_ai_down_uses_template_caption(env, monkeypatch):
    monkeypatch.setattr(fa, "OPENAI_API_KEY", "")
    d = fa.create_draft("B1")
    assert fa.FANPAGE_PRICE_TEXT in d["caption"] and "#FITMAN" in d["caption"]
    assert d["ai_error"]


def test_facebook_permission_error_is_explained(env, monkeypatch):
    monkeypatch.setattr(fa.requests, "post", lambda url, **kw: FakeResp(
        {"error": {"message": "(#200) The user hasn't authorized the application", "code": 200}}, 403))
    with pytest.raises(fa.FacebookPostError) as e:
        fa.post_to_page(b"x", "hi")
    assert "pages_manage_posts" in str(e.value)


def test_parse_times_and_due_slots():
    assert fa.parse_times(["9:00", "20h", "7"]) == ["07:00", "09:00", "20:00"]
    with pytest.raises(ValueError):
        fa.parse_times(["25:00"])
    auto = {"times": ["09:00", "20:00"], "done": {}}
    assert fa.due_slots(auto, datetime(2026, 12, 4, 9, 10)) == ["09:00"]
    assert fa.due_slots(auto, datetime(2026, 12, 4, 8, 59)) == []
    assert fa.due_slots(auto, datetime(2026, 12, 4, 9, 45)) == []  # trễ quá 30 phút thì bỏ
    auto["done"]["09:00"] = "2026-12-04"
    assert fa.due_slots(auto, datetime(2026, 12, 4, 9, 10)) == []
    assert fa.due_slots(auto, datetime(2026, 12, 5, 9, 0)) == ["09:00"]


# ---------------- Telegram giả ----------------
class FakeMsg:
    def __init__(self, bot):
        self.bot = bot

    async def reply_text(self, text, **kw):
        self.bot.sent.append(("text", text, kw))
        return FakeStatus(self.bot)


class FakeStatus:
    def __init__(self, bot):
        self.bot = bot

    async def delete(self):
        pass

    async def edit_text(self, text, **kw):
        self.bot.sent.append(("edit", text, kw))


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_photo(self, chat_id, photo, **kw):
        self.sent.append(("photo", chat_id, kw))

    async def send_message(self, chat_id, text, **kw):
        self.sent.append(("text", text, kw))


class FakeQuery:
    def __init__(self, data, bot):
        self.data, self.bot = data, bot

    async def answer(self):
        pass

    async def edit_message_text(self, text, **kw):
        self.bot.sent.append(("edit", text, kw))


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def _update(bot, chat_id=42, data=None):
    return Obj(effective_chat=Obj(id=chat_id), message=FakeMsg(bot),
               callback_query=FakeQuery(data, bot) if data else None)


def test_telegram_flow_baiviet_then_post(env):
    from telegram.ext import ApplicationHandlerStop
    bot = FakeBot()
    ctx = Obj(bot=bot, args=["B1", "khoe", "form"])
    asyncio.run(fa.cmd_baiviet(_update(bot), ctx))
    kinds = [s[0] for s in bot.sent]
    assert "photo" in kinds
    draft_msg = [s for s in bot.sent if s[0] == "text" and "BÀI NHÁP" in s[1]][0]
    assert "B1" in draft_msg[1]
    buttons = draft_msg[2]["reply_markup"].inline_keyboard
    post_cb = buttons[0][0].callback_data
    assert post_cb.startswith("fp_post:")
    assert "khoe form" in env["openai"][0]["messages"][1]["content"]

    # Người lạ không đăng được
    bot2 = FakeBot()
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(fa.on_button(_update(bot2, chat_id=777, data=post_cb), Obj(bot=bot2)))
    assert not env["graph"]

    # Chủ shop bấm Đăng
    with pytest.raises(ApplicationHandlerStop):
        asyncio.run(fa.on_button(_update(bot, data=post_cb), ctx))
    assert len(env["graph"]) == 1
    assert "ĐÃ ĐĂNG" in bot.sent[-1][1] and "facebook.com/123_999" in bot.sent[-1][1]


def test_telegram_tudong_and_scheduled_autopost(env):
    bot = FakeBot()
    asyncio.run(fa.cmd_tudong(_update(bot), Obj(bot=bot, args=["dang", "9:00", "20h"])))
    auto = fa.load_state()["auto"]
    assert auto["times"] == ["09:00", "20:00"] and auto["mode"] == "dang" and auto["chat_id"] == 42
    asyncio.run(fa.run_scheduled_slot(bot, auto, "09:00"))
    assert len(env["graph"]) == 1
    assert bot.sent[-1][0] == "photo" and "Tự đăng" in bot.sent[-1][2]["caption"]

    # chế độ duyệt: chỉ gửi nháp, không đăng
    asyncio.run(fa.cmd_tudong(_update(bot), Obj(bot=bot, args=["9:00"])))
    auto = fa.load_state()["auto"]
    asyncio.run(fa.run_scheduled_slot(bot, auto, "09:00"))
    assert len(env["graph"]) == 1
    assert any(s[0] == "text" and "BÀI NHÁP" in s[1] for s in bot.sent)

    asyncio.run(fa.cmd_tudong(_update(bot), Obj(bot=bot, args=["tat"])))
    assert fa.load_state()["auto"]["times"] == []


def test_register_into_video_bot():
    from telegram.ext import ApplicationBuilder
    app = ApplicationBuilder().token("1:TEST").build()
    fa.register(app)
    cmds = {c for h in app.handlers[-1] for c in getattr(h, "commands", [])}
    assert {"baiviet", "tudong", "lichsu"} <= cmds
    assert app.post_init is not None


def test_telegram_network_error_is_retried(env, monkeypatch):
    """Lỗi kyle gặp: httpx NetworkError khi gửi tin chờ -> phải thử lại và vẫn ra bản nháp."""
    from telegram.error import NetworkError

    async def no_sleep(_):
        pass
    monkeypatch.setattr(fa.asyncio, "sleep", no_sleep)

    bot = FakeBot()
    fails = {"reply": 2, "photo": 1}

    class FlakyMsg(FakeMsg):
        async def reply_text(self, text, **kw):
            if fails["reply"]:
                fails["reply"] -= 1
                raise NetworkError("httpx.ConnectError: ")
            return await super().reply_text(text, **kw)

    orig_photo = bot.send_photo

    async def flaky_photo(**kw):
        if fails["photo"]:
            fails["photo"] -= 1
            raise NetworkError("httpx.ReadError: ")
        return await orig_photo(**kw)
    bot.send_photo = flaky_photo

    upd = Obj(effective_chat=Obj(id=42), message=FlakyMsg(bot), callback_query=None)
    asyncio.run(fa.cmd_baiviet(upd, Obj(bot=bot, args=["B1"])))
    assert any("Đang chọn mẫu" in s[1] for s in bot.sent if s[0] == "text")
    assert any(s[0] == "photo" for s in bot.sent)
    assert any(s[0] == "text" and "BÀI NHÁP" in s[1] for s in bot.sent)


def test_status_message_down_still_makes_draft(env, monkeypatch):
    from telegram.error import NetworkError

    async def no_sleep(_):
        pass
    monkeypatch.setattr(fa.asyncio, "sleep", no_sleep)
    bot = FakeBot()

    class DeadMsg(FakeMsg):
        async def reply_text(self, text, **kw):
            raise NetworkError("httpx.ConnectTimeout: ")

    upd = Obj(effective_chat=Obj(id=42), message=DeadMsg(bot), callback_query=None)
    asyncio.run(fa.cmd_baiviet(upd, Obj(bot=bot, args=["B1"])))
    assert any(s[0] == "text" and "BÀI NHÁP" in s[1] for s in bot.sent)
