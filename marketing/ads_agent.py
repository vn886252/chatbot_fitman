"""
BOT QUẢNG CÁO FACEBOOK FITMAN (chạy trên máy anh, chung bot Telegram với video/fanpage)
=====================================================================================
Kéo số liệu từ Meta về Telegram và chỉnh quảng cáo ngay trên Telegram.
Mọi thay đổi (tắt, bật, đổi ngân sách) đều phải bấm "Đồng ý" mới gửi lên Meta.

Lệnh:
  /qc                 -> báo cáo hôm nay theo NHÓM quảng cáo (có nút tắt/bật/ngân sách)
  /qc homqua | 7ngay | 30ngay
  /qc_mau [7ngay]     -> báo cáo theo TỪNG QUẢNG CÁO (so sánh hình/video nào bán tốt)
  /qc_chiendich       -> báo cáo theo chiến dịch
  /tat 2              -> tắt nhóm số 2 trong báo cáo gần nhất
  /bat 2              -> bật lại nhóm số 2
  /ngansach 2 150k    -> đổi ngân sách ngày nhóm số 2 thành 150.000đ
  /qc_tudong 21:30    -> mỗi ngày 21:30 gửi báo cáo + cảnh báo
  /qc_tudong tat      -> tắt báo cáo hẹn giờ
  /qc_lichsu          -> 10 lần chỉnh quảng cáo gần nhất

Cần trong .env (marketing/.env hoặc .env gốc):
  FB_AD_ACCOUNT_ID       ID tài khoản quảng cáo (act_123... hoặc 123...)
  FB_ADS_ACCESS_TOKEN    token có quyền ads_read + ads_management
"""
import os
import re
import json
import asyncio
import logging
import threading
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
load_dotenv(BASE_DIR / ".env")
load_dotenv(ROOT_DIR / ".env")

logger = logging.getLogger("ads_agent")

FB_AD_ACCOUNT_ID = os.getenv("FB_AD_ACCOUNT_ID", "").strip()
FB_ADS_ACCESS_TOKEN = os.getenv("FB_ADS_ACCESS_TOKEN", "").strip()
FB_GRAPH_VERSION = os.getenv("FB_GRAPH_VERSION", "v26.0")

# Mốc đánh giá (VND). Mặc định tính từ giá vốn 80k/áo, ship 25k, đơn TB ~466k -> lãi trước QC ~165k/đơn
ADS_BREAKEVEN_COST_PER_ORDER = int(os.getenv("ADS_BREAKEVEN_COST_PER_ORDER", "165000"))
ADS_MAX_COST_PER_CHAT = int(os.getenv("ADS_MAX_COST_PER_CHAT", "30000"))
ADS_MAX_DAILY_BUDGET = int(os.getenv("ADS_MAX_DAILY_BUDGET", "500000"))
ADS_MIN_DAILY_BUDGET = int(os.getenv("ADS_MIN_DAILY_BUDGET", "30000"))

STATE_PATH = Path(os.getenv("ADS_STATE_PATH", str(BASE_DIR / "ads_state.json")))
_state_lock = threading.Lock()

MESSAGING_ACTIONS = (
    "onsite_conversion.messaging_conversation_started_7d",
    "onsite_conversion.total_messaging_connection",
)
PURCHASE_ACTIONS = ("omni_purchase", "onsite_conversion.purchase", "purchase",
                    "offsite_conversion.fb_pixel_purchase")
PRESETS = {
    "": ("today", "hôm nay"), "homnay": ("today", "hôm nay"), "today": ("today", "hôm nay"),
    "homqua": ("yesterday", "hôm qua"), "yesterday": ("yesterday", "hôm qua"),
    "7ngay": ("last_7d", "7 ngày qua"), "7": ("last_7d", "7 ngày qua"), "7d": ("last_7d", "7 ngày qua"),
    "30ngay": ("last_30d", "30 ngày qua"), "30": ("last_30d", "30 ngày qua"), "30d": ("last_30d", "30 ngày qua"),
    "thangnay": ("this_month", "tháng này"),
}
# Tiền tệ không có số lẻ: Meta tính ngân sách đúng bằng số tiền. Các loại khác x100 (cent)
ZERO_DECIMAL = {"VND", "JPY", "KRW", "CLP", "COP", "CRC", "HUF", "ISK", "IDR", "PYG", "TWD"}


class MetaError(RuntimeError):
    pass


# ------------------------------------------------------------------
# GỌI META
# ------------------------------------------------------------------
def _account() -> str:
    return FB_AD_ACCOUNT_ID if FB_AD_ACCOUNT_ID.startswith("act_") else f"act_{FB_AD_ACCOUNT_ID}"


def graph(method: str, path: str, params: dict | None = None) -> dict:
    if not FB_AD_ACCOUNT_ID or not FB_ADS_ACCESS_TOKEN:
        raise MetaError("Thiếu FB_AD_ACCOUNT_ID hoặc FB_ADS_ACCESS_TOKEN trong .env")
    params = dict(params or {})
    params["access_token"] = FB_ADS_ACCESS_TOKEN
    url = f"https://graph.facebook.com/{FB_GRAPH_VERSION}/{path.lstrip('/')}"
    if method == "GET":
        r = requests.get(url, params=params, timeout=40)
    else:
        r = requests.post(url, data=params, timeout=40)
    try:
        data = r.json()
    except Exception:
        raise MetaError(f"Meta lỗi {r.status_code}")
    if r.status_code != 200 or (isinstance(data, dict) and "error" in data):
        err = data.get("error", {}) if isinstance(data, dict) else {}
        msg = err.get("error_user_msg") or err.get("message") or f"Lỗi {r.status_code}"
        if err.get("code") in (10, 200, 294) or "permission" in msg.lower():
            msg += " | Token cần quyền ads_management (để sửa) và ads_read (để xem)."
        raise MetaError(msg)
    return data


def graph_all(path: str, params: dict) -> list[dict]:
    out, params = [], {**params, "limit": 200}
    data = graph("GET", path, params)
    for _ in range(20):
        out += data.get("data", [])
        nxt = (data.get("paging") or {}).get("cursors", {}).get("after")
        if not (data.get("paging") or {}).get("next") or not nxt:
            break
        data = graph("GET", path, {**params, "after": nxt})
    return out


_currency_cache: dict = {}


def currency_offset() -> int:
    if "offset" not in _currency_cache:
        cur = graph("GET", _account(), {"fields": "currency"}).get("currency", "VND")
        _currency_cache["currency"] = cur
        _currency_cache["offset"] = 1 if cur.upper() in ZERO_DECIMAL else 100
    return _currency_cache["offset"]


# ------------------------------------------------------------------
# SỐ LIỆU
# ------------------------------------------------------------------
def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def parse_metrics(row: dict) -> dict:
    acts = {a.get("action_type"): a.get("value") for a in row.get("actions") or []}
    vals = {a.get("action_type"): a.get("value") for a in row.get("action_values") or []}
    chats = next((int(_num(acts[k])) for k in MESSAGING_ACTIONS if k in acts), 0)
    pkey = next((k for k in PURCHASE_ACTIONS if k in acts), None) or next(
        (k for k in acts if k and "purchase" in k), None)
    buys = int(_num(acts.get(pkey))) if pkey else 0
    value = int(_num(vals.get(pkey))) if pkey else 0
    spend = int(_num(row.get("spend")))
    return {
        "spend": spend,
        "impressions": int(_num(row.get("impressions"))),
        "reach": int(_num(row.get("reach"))),
        "frequency": round(_num(row.get("frequency")), 2),
        "ctr": round(_num(row.get("ctr")), 2),
        "chats": chats,
        "cost_per_chat": round(spend / chats) if chats else 0,
        "buys": buys,
        "value": value,
        "cost_per_buy": round(spend / buys) if buys else 0,
        "roas": round(value / spend, 2) if spend else 0,
    }


LEVELS = {
    "adset": {"edge": "adsets", "id": "adset_id", "name": "adset_name",
              "fields": "id,name,status,effective_status,daily_budget,lifetime_budget,"
                        "campaign{id,name,daily_budget,lifetime_budget}"},
    "ad": {"edge": "ads", "id": "ad_id", "name": "ad_name",
           "fields": "id,name,status,effective_status,adset{id,name},campaign{id,name}"},
    "campaign": {"edge": "campaigns", "id": "campaign_id", "name": "campaign_name",
                 "fields": "id,name,status,effective_status,daily_budget,lifetime_budget"},
}
INSIGHT_FIELDS = ("campaign_id,campaign_name,adset_id,adset_name,ad_id,ad_name,"
                  "spend,impressions,reach,frequency,ctr,actions,action_values")


def fetch_report(level: str = "adset", preset: str = "today") -> list[dict]:
    """Danh sách đối tượng đang chạy hoặc có chi tiêu trong kỳ, kèm số liệu + ngân sách."""
    cfg = LEVELS[level]
    objs = graph_all(f"{_account()}/{cfg['edge']}", {
        "fields": cfg["fields"],
        "filtering": json.dumps([{"field": "effective_status", "operator": "IN",
                                  "value": ["ACTIVE", "PAUSED", "CAMPAIGN_PAUSED", "ADSET_PAUSED",
                                            "IN_PROCESS", "WITH_ISSUES", "PENDING_REVIEW"]}]),
    })
    ins = graph_all(f"{_account()}/insights", {"level": level, "fields": INSIGHT_FIELDS,
                                                 "date_preset": preset})
    ins_by_id = {r.get(cfg["id"]): r for r in ins}
    off = None
    rows = []
    for o in objs:
        r = ins_by_id.get(o["id"], {})
        m = parse_metrics(r)
        active = o.get("effective_status") == "ACTIVE"
        if not active and m["spend"] == 0:
            continue
        camp = o.get("campaign") or {}
        item = {
            "id": o["id"], "level": level, "name": o.get("name", ""),
            "status": o.get("status"), "effective_status": o.get("effective_status"),
            "campaign": camp.get("name") or r.get("campaign_name", ""),
            **m,
        }
        owner = None
        if level == "adset":
            if o.get("daily_budget"):
                owner = (o["id"], "adset", o["daily_budget"])
            elif camp.get("daily_budget"):
                owner = (camp["id"], "campaign", camp["daily_budget"])
        elif level == "campaign" and o.get("daily_budget"):
            owner = (o["id"], "campaign", o["daily_budget"])
        if owner:
            if off is None:
                off = currency_offset()
            item["budget_owner"], item["budget_owner_level"] = owner[0], owner[1]
            item["budget"] = int(_num(owner[2])) // off
        elif level != "ad" and (o.get("lifetime_budget") or camp.get("lifetime_budget")):
            item["budget_note"] = "ngân sách trọn đời"
        if level == "ad":
            item["adset"] = (o.get("adset") or {}).get("name", "")
        rows.append(item)
    rows.sort(key=lambda x: (x["effective_status"] != "ACTIVE", -x["spend"]))
    return rows


def advice(row: dict, preset: str) -> list[str]:
    """Cảnh báo/gợi ý theo mốc hoà vốn. Chỉ gợi ý, không tự sửa."""
    tips = []
    be = ADS_BREAKEVEN_COST_PER_ORDER
    if row["buys"]:
        if row["cost_per_buy"] <= be:
            tips.append(f"✅ Chi phí/đơn {_k(row['cost_per_buy'])} dưới mốc hoà vốn {_k(be)}")
        else:
            tips.append(f"⚠️ Chi phí/đơn {_k(row['cost_per_buy'])} cao hơn mốc hoà vốn {_k(be)}")
    elif row["spend"] >= be:
        tips.append(f"⚠️ Đã chi {_k(row['spend'])} chưa có đơn nào")
    if row["chats"] and row["cost_per_chat"] > ADS_MAX_COST_PER_CHAT:
        tips.append(f"⚠️ {_k(row['cost_per_chat'])}/tin nhắn, đắt hơn mốc {_k(ADS_MAX_COST_PER_CHAT)}")
    if preset in ("last_7d", "last_30d", "this_month") and row["frequency"] >= 3:
        tips.append(f"⚠️ Tần suất {row['frequency']}: khách đã thấy nhiều lần, nên đổi hình/video")
    if row["chats"] >= 15 and row["buys"] / row["chats"] < 0.08:
        tips.append(f"⚠️ Chốt {row['buys']}/{row['chats']} tin nhắn ({row['buys'] * 100 // row['chats']}%), cần ≥11% để hoà vốn")
    return tips


def _k(v: int) -> str:
    if v >= 1_000_000:
        return f"{v / 1_000_000:.2f}tr".replace(".00", "")
    if v >= 1000:
        return f"{round(v / 1000)}k"
    return f"{v}đ"


def format_report(rows: list[dict], level: str, label: str, preset: str) -> str:
    tot = {k: sum(r[k] for r in rows) for k in ("spend", "chats", "buys", "value")}
    lv = {"adset": "nhóm quảng cáo", "ad": "quảng cáo", "campaign": "chiến dịch"}[level]
    lines = [f"📊 QUẢNG CÁO {label.upper()} (theo {lv})",
             f"Chi {_k(tot['spend'])} · {tot['chats']} tin nhắn · {tot['buys']} đơn · doanh thu {_k(tot['value'])}"]
    if tot["chats"]:
        lines.append(f"{_k(round(tot['spend'] / tot['chats']))}/tin nhắn"
                     + (f" · {_k(round(tot['spend'] / tot['buys']))}/đơn" if tot["buys"] else "")
                     + (f" · ROAS {tot['value'] / tot['spend']:.2f}" if tot["spend"] and tot["value"] else ""))
    if not rows:
        lines.append("\nKhông có quảng cáo nào đang chạy hoặc có chi tiêu trong kỳ này.")
    for i, r in enumerate(rows, 1):
        icon = "🟢" if r["effective_status"] == "ACTIVE" else "⏸"
        lines.append(f"\n{icon} [{i}] {r['name']}")
        sub = r.get("adset") if level == "ad" else r.get("campaign")
        if sub and level != "campaign":
            lines.append(f"   ↳ {sub}")
        s = f"   Chi {_k(r['spend'])} · {r['chats']} tin ({_k(r['cost_per_chat'])}/tin) · {r['buys']} đơn"
        if r["buys"]:
            s += f" ({_k(r['cost_per_buy'])}/đơn, ROAS {r['roas']})"
        lines.append(s)
        lines.append(f"   CTR {r['ctr']}% · tần suất {r['frequency']}"
                     + (f" · ngân sách {_k(r['budget'])}/ngày" + (" (cả chiến dịch)" if r.get("budget_owner_level") == "campaign" and level == "adset" else "") if r.get("budget") else "")
                     + (f" · {r['budget_note']}" if r.get("budget_note") else ""))
        for t in advice(r, preset):
            lines.append(f"   {t}")
    return "\n".join(lines)


# ------------------------------------------------------------------
# TRẠNG THÁI + SỬA QUẢNG CÁO
# ------------------------------------------------------------------
def load_state() -> dict:
    with _state_lock:
        try:
            st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            st = {}
    st.setdefault("last_rows", [])
    st.setdefault("changes", [])
    st.setdefault("auto", {"times": [], "chat_id": None, "done": {}})
    st["auto"].setdefault("done", {})
    return st


def save_state(st: dict) -> None:
    with _state_lock:
        tmp = STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_PATH)


def remember_rows(rows: list[dict]) -> None:
    st = load_state()
    st["last_rows"] = [{k: r.get(k) for k in ("id", "level", "name", "effective_status", "budget",
                                             "budget_owner", "budget_owner_level")} for r in rows]
    save_state(st)


def row_by_number(n: int) -> dict:
    rows = load_state()["last_rows"]
    if not 1 <= n <= len(rows):
        raise ValueError(f"Không có số {n}. Gõ /qc để xem lại danh sách.")
    return rows[n - 1]


def parse_money(text: str) -> int:
    t = text.lower().replace(".", "").replace(",", "").replace("đ", "").replace("d", "").strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k|tr|m)?", t)
    if not m:
        raise ValueError(f"Số tiền không hợp lệ: {text} (ví dụ 150k, 1tr, 200000)")
    v = float(m.group(1))
    v *= {"k": 1000, "tr": 1_000_000, "m": 1_000_000}.get(m.group(2) or "", 1)
    return int(v)


def check_budget(new: int) -> None:
    if new < ADS_MIN_DAILY_BUDGET:
        raise ValueError(f"Ngân sách tối thiểu {_k(ADS_MIN_DAILY_BUDGET)}/ngày.")
    if new > ADS_MAX_DAILY_BUDGET:
        raise ValueError(f"Vượt mức tối đa {_k(ADS_MAX_DAILY_BUDGET)}/ngày (đổi ADS_MAX_DAILY_BUDGET trong .env nếu muốn).")


def apply_change(change: dict) -> None:
    """change = {kind: status|budget, id, name, value, old}"""
    if change["kind"] == "status":
        graph("POST", change["id"], {"status": change["value"]})
    elif change["kind"] == "budget":
        check_budget(change["value"])
        graph("POST", change["id"], {"daily_budget": str(change["value"] * currency_offset())})
    else:
        raise ValueError("Loại thay đổi không hợp lệ")
    st = load_state()
    st["changes"].append({**change, "time": datetime.now().isoformat(timespec="minutes")})
    st["changes"] = st["changes"][-200:]
    save_state(st)


def describe(change: dict) -> str:
    if change["kind"] == "status":
        verb = "TẮT" if change["value"] == "PAUSED" else "BẬT"
        return f"{verb} {change['name']}"
    who = change["name"] + (" (ngân sách cả chiến dịch)" if change.get("owner_level") == "campaign" else "")
    return f"Ngân sách {who}: {_k(change['old'] or 0)} → {_k(change['value'])}/ngày"


def build_status_change(row: dict, on: bool) -> dict:
    return {"kind": "status", "id": row["id"], "name": row["name"], "value": "ACTIVE" if on else "PAUSED"}


def build_budget_change(row: dict, new: int) -> dict:
    if not row.get("budget_owner"):
        raise ValueError(f"{row['name']} không có ngân sách theo ngày để đổi (có thể là ngân sách trọn đời).")
    check_budget(new)
    return {"kind": "budget", "id": row["budget_owner"], "name": row["name"], "value": new,
            "old": row.get("budget"), "owner_level": row.get("budget_owner_level")}


# ------------------------------------------------------------------
# TELEGRAM
# ------------------------------------------------------------------
pending: dict[str, dict] = {}


def _allowed(chat_id: int) -> bool:
    import fanpage_agent
    return fanpage_agent._allowed(chat_id)


async def _tg(func, *a, **kw):
    import fanpage_agent
    return await fanpage_agent._tg(func, *a, **kw)


def _report_keyboard(rows: list[dict], level: str):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    kb = []
    for i, r in enumerate(rows[:15], 1):
        btns = []
        if r["effective_status"] == "ACTIVE":
            btns.append(InlineKeyboardButton(f"⏸ Tắt {i}", callback_data=f"ads_off:{i}"))
        elif r["status"] == "PAUSED":
            btns.append(InlineKeyboardButton(f"▶️ Bật {i}", callback_data=f"ads_on:{i}"))
        if level != "ad" and r.get("budget_owner"):
            btns.append(InlineKeyboardButton(f"−20% {i}", callback_data=f"ads_bud:{i}:-20"))
            btns.append(InlineKeyboardButton(f"+20% {i}", callback_data=f"ads_bud:{i}:20"))
        if btns:
            kb.append(btns)
    return InlineKeyboardMarkup(kb) if kb else None


async def _ask_confirm(bot, chat_id: int, change: dict):
    from telegram import InlineKeyboardButton, InlineKeyboardMarkup
    key = os.urandom(4).hex()
    pending[key] = change
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("✅ Đồng ý", callback_data=f"ads_ok:{key}"),
                                InlineKeyboardButton("❌ Huỷ", callback_data=f"ads_no:{key}")]])
    await _tg(bot.send_message, chat_id=chat_id, text=f"Xác nhận: {describe(change)}?", reply_markup=kb)


async def send_report(bot, chat_id: int, level: str = "adset", preset_key: str = ""):
    preset, label = PRESETS.get(preset_key, PRESETS[""])
    rows = await asyncio.to_thread(fetch_report, level, preset)
    remember_rows(rows)
    text = format_report(rows, level, label, preset)
    chunks = [text[i:i + 3900] for i in range(0, len(text), 3900)] or [text]
    for j, c in enumerate(chunks):
        last = j == len(chunks) - 1
        await _tg(bot.send_message, chat_id=chat_id, text=c,
                  reply_markup=_report_keyboard(rows, level) if last else None)


def _report_cmd(level: str):
    async def handler(update, context):
        chat_id = update.effective_chat.id
        if not _allowed(chat_id):
            await _tg(update.message.reply_text, "⛔ Bạn không có quyền.")
            return
        key = (context.args or [""])[0].lower()
        if key not in PRESETS:
            await _tg(update.message.reply_text, "Kỳ báo cáo: homnay, homqua, 7ngay, 30ngay, thangnay")
            return
        try:
            await send_report(context.bot, chat_id, level, key)
        except Exception as e:
            logger.error("Báo cáo QC lỗi", exc_info=True)
            await _tg(update.message.reply_text, f"❌ {e}")
    return handler


async def cmd_onoff(update, context, on: bool):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        return
    try:
        n = int((context.args or ["x"])[0])
        await _ask_confirm(context.bot, chat_id, build_status_change(row_by_number(n), on))
    except (ValueError, IndexError) as e:
        await _tg(update.message.reply_text, f"❌ {e if str(e) and 'invalid literal' not in str(e) else 'Cú pháp: /tat 2 hoặc /bat 2 (số trong báo cáo /qc)'}")


async def cmd_tat(update, context):
    await cmd_onoff(update, context, False)


async def cmd_bat(update, context):
    await cmd_onoff(update, context, True)


async def cmd_ngansach(update, context):
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        return
    args = context.args or []
    try:
        if len(args) < 2:
            raise ValueError("Cú pháp: /ngansach 2 150k (số trong báo cáo /qc, số tiền mỗi ngày)")
        row = row_by_number(int(args[0]))
        await _ask_confirm(context.bot, chat_id, build_budget_change(row, parse_money(args[1])))
    except ValueError as e:
        await _tg(update.message.reply_text, f"❌ {e}")


async def cmd_qc_tudong(update, context):
    import fanpage_agent
    chat_id = update.effective_chat.id
    if not _allowed(chat_id):
        return
    args = [a.lower() for a in (context.args or [])]
    st = load_state()
    try:
        if args and args[0] in ("tat", "tắt", "off"):
            st["auto"]["times"] = []
        elif args:
            st["auto"].update(times=fanpage_agent.parse_times(args), chat_id=chat_id, done={})
    except ValueError as e:
        await _tg(update.message.reply_text, f"❌ {e}")
        return
    save_state(st)
    t = st["auto"]["times"]
    await _tg(update.message.reply_text,
              f"⏰ Mỗi ngày {', '.join(t)} em gửi báo cáo quảng cáo hôm nay kèm cảnh báo. Tắt: /qc_tudong tat"
              if t else "⏸ Đang tắt báo cáo hẹn giờ. Bật: /qc_tudong 21:30")


async def cmd_qc_lichsu(update, context):
    if not _allowed(update.effective_chat.id):
        return
    ch = load_state()["changes"][-10:]
    text = "\n".join(f"• {c['time']} – {describe(c)}" for c in reversed(ch)) or "Chưa chỉnh quảng cáo nào qua bot."
    await _tg(update.message.reply_text, "🗂 Lịch sử chỉnh quảng cáo:\n" + text)


async def on_button(update, context):
    from telegram.ext import ApplicationHandlerStop
    q = update.callback_query
    chat_id = update.effective_chat.id
    try:
        await _tg(q.answer)
    except Exception:
        pass
    try:
        if not _allowed(chat_id):
            raise ApplicationHandlerStop
        parts = q.data.split(":")
        action = parts[0]
        if action in ("ads_off", "ads_on"):
            row = row_by_number(int(parts[1]))
            await _ask_confirm(context.bot, chat_id, build_status_change(row, action == "ads_on"))
        elif action == "ads_bud":
            row = row_by_number(int(parts[1]))
            if not row.get("budget"):
                raise ValueError("Không đọc được ngân sách hiện tại. Dùng /ngansach số tiền.")
            new = int(round(row["budget"] * (100 + int(parts[2])) / 100 / 1000) * 1000)
            await _ask_confirm(context.bot, chat_id, build_budget_change(row, new))
        elif action == "ads_ok":
            change = pending.pop(parts[1], None)
            if not change:
                await _tg(q.edit_message_text, "⚠️ Yêu cầu này đã hết hạn, gõ /qc để làm lại.")
            else:
                await _tg(q.edit_message_text, f"⏳ Đang gửi lên Meta: {describe(change)}")
                try:
                    await asyncio.to_thread(apply_change, change)
                    await _tg(q.edit_message_text, f"✅ Đã làm: {describe(change)}")
                except Exception as e:
                    await _tg(q.edit_message_text, f"❌ Meta từ chối: {e}")
        elif action == "ads_no":
            pending.pop(parts[1], None)
            await _tg(q.edit_message_text, "Đã huỷ, không đổi gì.")
    except ApplicationHandlerStop:
        raise
    except Exception as e:
        logger.error("Nút quảng cáo lỗi", exc_info=True)
        try:
            await _tg(context.bot.send_message, chat_id=chat_id, text=f"❌ {e}")
        except Exception:
            pass
    raise ApplicationHandlerStop


async def scheduler_loop(bot):
    import fanpage_agent
    while True:
        try:
            st = load_state()
            now = datetime.now()
            for slot in fanpage_agent.due_slots(st["auto"], now):
                st["auto"]["done"][slot] = now.strftime("%Y-%m-%d")
                save_state(st)
                chat_id = st["auto"].get("chat_id")
                if chat_id:
                    try:
                        await send_report(bot, chat_id, "adset", "homnay")
                    except Exception as e:
                        await _tg(bot.send_message, chat_id=chat_id, text=f"❌ Báo cáo QC {slot} lỗi: {e}")
        except Exception:
            logger.error("ads scheduler lỗi", exc_info=True)
        await asyncio.sleep(30)


def register(app) -> None:
    from telegram.ext import CommandHandler, CallbackQueryHandler
    for name, fn in [("qc", _report_cmd("adset")), ("qc_mau", _report_cmd("ad")),
                     ("qc_chiendich", _report_cmd("campaign")), ("tat", cmd_tat), ("bat", cmd_bat),
                     ("ngansach", cmd_ngansach), ("qc_tudong", cmd_qc_tudong), ("qc_lichsu", cmd_qc_lichsu)]:
        app.add_handler(CommandHandler(name, fn), group=-1)
    app.add_handler(CallbackQueryHandler(on_button, pattern=r"^ads_"), group=-1)

    previous = app.post_init

    async def _post_init(application):
        if previous:
            await previous(application)
        application.create_task(scheduler_loop(application.bot))

    app.post_init = _post_init


def main():
    logging.basicConfig(format="%(asctime)s - %(name)s - %(levelname)s - %(message)s", level=logging.INFO)
    from telegram.ext import ApplicationBuilder
    token = os.getenv("ADS_BOT_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN", "")
    if not token:
        print("❌ Thiếu ADS_BOT_TOKEN hoặc TELEGRAM_BOT_TOKEN")
        return
    app = ApplicationBuilder().token(token).build()
    register(app)
    print("🚀 Bot quảng cáo FITMAN đang chạy. Gõ /qc trên Telegram.")
    app.run_polling()


if __name__ == "__main__":
    main()
