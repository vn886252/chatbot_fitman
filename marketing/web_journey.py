"""
Hành trình khách trên web FITMAN, phần chạy trên máy chủ shop (bot marketing Telegram).

- Cứ 15 phút kéo sự kiện mới từ web (GET /api/track/export, header X-Admin-Password) về
  marketing/web_events.jsonl. Render xoá file mỗi lần cập nhật web, nên bản trên máy mới là bản đủ.
  Không trùng: mỗi sự kiện có id riêng, kéo tiếp từ mốc "st" lần trước.
- /web [1|7|30]: phễu vào web -> xem mẫu -> thêm giỏ -> đặt xong theo nguồn / quảng cáo + gợi ý sửa.
- /web_matkhau <mật khẩu>: lưu ADMIN_PASSWORD của Render vào máy (nếu chưa có trong .env), xoá tin nhắn.
- 21h30 mỗi tối: báo ngắn nếu hôm đó có khách vào web.

Chạy tay: python web_journey.py --pull   |   python web_journey.py --report 7
"""
import sys
import os
import json
import asyncio
import logging
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
sys.path.insert(0, str(BASE_DIR))

logger = logging.getLogger("web_journey")

WEB_BASE_URL = os.getenv("WEB_BASE_URL", "https://chatbot-fitman.onrender.com").rstrip("/")
EVENTS_PATH = BASE_DIR / "web_events.jsonl"
STATE_PATH = BASE_DIR / "web_journey_state.json"
SECRET_PATH = BASE_DIR / "web_journey_secret.json"
PULL_EVERY_S = 15 * 60
DAILY_AT = (21, 30)


def _load_report_module():
    """Dùng chung cách tính phễu với web (backend/app/journey_report.py), chỉ thư viện chuẩn."""
    for p in (BASE_DIR / "journey_report.py", BASE_DIR.parent / "backend" / "app" / "journey_report.py"):
        if p.exists():
            spec = importlib.util.spec_from_file_location("fm_journey_report", p)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    raise RuntimeError("Thiếu journey_report.py (chép backend/app/journey_report.py vào thư mục marketing)")


report = _load_report_module()


# ------------------------------------------------------------------
# LƯU TRÊN MÁY
# ------------------------------------------------------------------
def load_state() -> dict:
    try:
        st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        st = {}
    st.setdefault("since", 0)
    st.setdefault("last_pull", "")
    st.setdefault("last_error", "")
    st.setdefault("daily_done", "")
    return st


def save_state(st: dict) -> None:
    tmp = STATE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(STATE_PATH)


def admin_password() -> str:
    pw = os.getenv("ADMIN_PASSWORD", "").strip()
    if pw:
        return pw
    try:
        return json.loads(SECRET_PATH.read_text(encoding="utf-8")).get("admin_password", "")
    except (OSError, ValueError):
        return ""


def save_password(pw: str) -> None:
    SECRET_PATH.write_text(json.dumps({"admin_password": pw}), encoding="utf-8")


def load_events() -> list:
    out = []
    if not EVENTS_PATH.exists():
        return out
    with open(EVENTS_PATH, "r", encoding="utf-8") as f:
        for line in f:
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _known_ids() -> set:
    return {e.get("id") for e in load_events() if e.get("id")}


# ------------------------------------------------------------------
# KÉO TỪ WEB
# ------------------------------------------------------------------
class PullError(Exception):
    pass


def pull(session=None, max_pages: int = 20) -> int:
    """Kéo sự kiện mới về máy. Trả số sự kiện mới ghi thêm."""
    pw = admin_password()
    if not pw:
        raise PullError("Chưa có mật khẩu web: gõ /web_matkhau <ADMIN_PASSWORD trên Render> trong bot")
    http = session or requests
    st = load_state()
    known = _known_ids()
    added = 0
    since = int(st.get("since") or 0)
    for _ in range(max_pages):
        try:
            r = http.get(f"{WEB_BASE_URL}/api/track/export", params={"since": since, "limit": 5000},
                         headers={"X-Admin-Password": pw}, timeout=60)
        except requests.RequestException as e:
            raise PullError(f"Không gọi được web: {e.__class__.__name__}")
        if r.status_code == 401:
            raise PullError("Sai mật khẩu web (ADMIN_PASSWORD trên Render khác mật khẩu đã lưu)")
        if r.status_code == 403:
            raise PullError("Web chưa đặt ADMIN_PASSWORD trên Render")
        if r.status_code != 200:
            raise PullError(f"Web trả lỗi {r.status_code}")
        data = r.json()
        evs = data.get("events") or []
        new = [e for e in evs if e.get("id") and e["id"] not in known]
        if new:
            with open(EVENTS_PATH, "a", encoding="utf-8") as f:
                for e in new:
                    f.write(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n")
                    known.add(e["id"])
            added += len(new)
        # Mốc st trên web là giờ máy chủ, tăng dần kể cả sau khi web cập nhật lại, nên kéo tiếp từ mốc cũ là đủ
        since = max(int(data.get("next") or since), since)
        if not data.get("more"):
            break
    st["since"] = since
    st["last_pull"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    st["last_error"] = ""
    save_state(st)
    return added


# ------------------------------------------------------------------
# BÁO CÁO
# ------------------------------------------------------------------
MIN_SESSIONS = 30


def advice(s: dict) -> list:
    """Gợi ý sửa web / quảng cáo từ phễu. Ít khách quá thì chưa kết luận."""
    t = s["total"]
    n = t["sessions"]
    if n < MIN_SESSIONS:
        return [f"Mới {n} lượt vào, cần khoảng {MIN_SESSIONS} lượt trở lên mới kết luận được nên sửa chỗ nào."]
    out = []
    if t["bounce_pct"] >= 60:
        out.append(f"{t['bounce_pct']}% khách vào rồi đi ngay: phần đầu trang (ảnh, giá, tốc độ tải) chưa giữ được khách.")
    if t["add_to_cart"] and t["product_view"] and t["add_to_cart"] / t["product_view"] < 0.15:
        out.append("Khách xem mẫu nhiều nhưng ít thêm giỏ: cân nhắc nút 'Chọn size' rõ hơn, ảnh mặc thật, feedback ngay dưới mẫu.")
    if t["begin_checkout"] >= 5 and t["purchase"] / max(1, t["begin_checkout"]) < 0.4:
        out.append("Nhiều khách bắt đầu đặt mà không đặt xong: form đặt hàng có thể dài hoặc khách ngại, thử bớt ô và ghi rõ COD kiểm hàng.")
    if t["messenger_click"] > t["purchase"] * 2 and t["messenger_click"] >= 5:
        out.append("Khách thích bấm Messenger hơn đặt trên web: quảng cáo về web nên giữ nút Messenger nổi bật, bot trả lời nhanh.")
    sec = s.get("sections") or {}
    if sec.get("feedbacks", 0) < 25:
        out.append(f"Chỉ {sec.get('feedbacks', 0)}% khách kéo tới phần feedback: có thể đưa vài ảnh feedback lên gần đầu trang.")
    ads = [a for a in s.get("ads") or [] if a["sessions"] >= 20]
    if len(ads) >= 2:
        best = max(ads, key=lambda a: (a["purchase"] + 0.3 * a["add_to_cart"]) / a["sessions"])
        worst = min(ads, key=lambda a: (a["purchase"] + 0.3 * a["add_to_cart"]) / a["sessions"])
        if best is not worst:
            out.append(f"Quảng cáo dẫn khách tốt nhất: {best['ad']} ({best['add_to_cart']} giỏ / {best['sessions']} lượt); "
                       f"kém nhất: {worst['ad']} ({worst['add_to_cart']} giỏ / {worst['sessions']} lượt).")
    return out or ["Phễu chưa có chỗ nào rơi bất thường."]


def build_report(days: float = 7) -> str:
    evs = load_events()
    s = report.summary(evs, days=days)
    st = load_state()
    lines = [report.text_report(s)]
    if s["total"]["sessions"]:
        lines.append("\n💡 Gợi ý:")
        lines += ["• " + x for x in advice(s)]
    lines.append(f"\n(Kéo từ web lần cuối: {st.get('last_pull') or 'chưa'}"
                 + (f", lỗi: {st['last_error']}" if st.get("last_error") else "") + ")")
    return "\n".join(lines)


# ------------------------------------------------------------------
# TELEGRAM
# ------------------------------------------------------------------
def _allowed(chat_id: int) -> bool:
    import fanpage_agent
    return fanpage_agent._allowed(chat_id)


async def _send_long(bot, chat_id, text):
    for i in range(0, len(text), 3800):
        await bot.send_message(chat_id=chat_id, text=text[i:i + 3800], disable_web_page_preview=True)


async def cmd_web(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        return
    days = 7.0
    if context.args:
        a = context.args[0].lower()
        days = 1.0 if a in ("1", "homnay", "ngay", "hôm nay") else float(a) if a.replace(".", "").isdigit() else 7.0
    st = load_state()
    st["chat_id"] = chat_id
    save_state(st)
    msg = await update.message.reply_text("⏳ Em kéo số liệu web mới nhất...")
    try:
        added = await asyncio.to_thread(pull)
        note = f"Kéo thêm {added} sự kiện."
    except PullError as e:
        note = f"⚠️ {e}. Báo cáo dưới đây dùng số liệu đã có trên máy."
    try:
        await msg.delete()
    except Exception:
        pass
    await _send_long(context.bot, chat_id, note + "\n\n" + build_report(min(max(days, 1), 90)))


async def cmd_web_matkhau(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        return
    try:
        await update.message.delete()  # không để mật khẩu nằm trong khung chat
    except Exception:
        pass
    if not context.args:
        await context.bot.send_message(chat_id=chat_id, text="Gõ: /web_matkhau <mật khẩu ADMIN_PASSWORD đã đặt trên Render>")
        return
    save_password(" ".join(context.args).strip())
    try:
        added = await asyncio.to_thread(pull)
        text = f"✅ Đã lưu mật khẩu và kéo được {added} sự kiện từ web. Gõ /web để xem phễu."
    except PullError as e:
        text = f"Đã lưu mật khẩu nhưng chưa kéo được: {e}"
    await context.bot.send_message(chat_id=chat_id, text=text)


async def scheduler_loop(bot):
    last_pull = 0.0
    while True:
        try:
            now = datetime.now()
            if (now.timestamp() - last_pull) >= PULL_EVERY_S and admin_password():
                last_pull = now.timestamp()
                try:
                    await asyncio.to_thread(pull)
                except PullError as e:
                    st = load_state()
                    st["last_error"] = str(e)
                    save_state(st)
            st = load_state()
            today = now.strftime("%Y-%m-%d")
            chat_id = st.get("chat_id") or os.getenv("TELEGRAM_CHAT_ID", "").strip()
            if chat_id and (now.hour, now.minute) >= DAILY_AT and st.get("daily_done") != today:
                st["daily_done"] = today
                save_state(st)
                midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                days = (now - midnight).total_seconds() / 86400
                s = report.summary(load_events(), days=days)
                if s["total"]["sessions"]:
                    await _send_long(bot, chat_id, build_report(max(days, 0.05)).replace(
                        "HÀNH TRÌNH KHÁCH TRÊN WEB (hôm nay)", "HÀNH TRÌNH KHÁCH TRÊN WEB HÔM NAY"))
        except Exception:
            logger.error("web_journey scheduler lỗi", exc_info=True)
        await asyncio.sleep(60)


def register(app) -> None:
    """Gắn /web, /web_matkhau vào bot marketing + vòng kéo số liệu 15 phút."""
    from telegram.ext import CommandHandler
    app.add_handler(CommandHandler("web", cmd_web), group=-1)
    app.add_handler(CommandHandler("web_matkhau", cmd_web_matkhau), group=-1)
    previous = app.post_init

    async def _post_init(application):
        if previous:
            await previous(application)
        application.create_task(scheduler_loop(application.bot))

    app.post_init = _post_init


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Hành trình khách trên web FITMAN")
    ap.add_argument("--pull", action="store_true", help="kéo sự kiện mới từ web về máy")
    ap.add_argument("--report", type=float, nargs="?", const=7, help="in báo cáo N ngày (mặc định 7)")
    opts = ap.parse_args()
    logging.basicConfig(level=logging.INFO)
    if opts.pull:
        print(f"Kéo thêm {pull()} sự kiện")
    if opts.report is not None or not opts.pull:
        print(build_report(opts.report or 7))
