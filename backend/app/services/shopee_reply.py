"""
Trả lời khách nhắn trên SHOPEE (qua hộp thư Pancake), kyle 07/12: "a muốn e kết nối với shopee để trả lời khách bên đó luôn".

Khác khách Facebook:
- Khách đặt hàng NGAY TRÊN SHOPEE: bot không xin sđt / địa chỉ, không tự lên đơn, không nhắc Facebook / Zalo / mua ngoài sàn
  (Shopee phạt shop kéo khách ra ngoài sàn).
- Giá, phí ship, mã giảm giá, đổi trả: theo trang sản phẩm và chính sách Shopee, bot không đọc bảng giá Facebook.
- Câu hay gặp (size theo cao nặng, số đo áo, vải, form, còn hàng) trả lời bằng code như bot Facebook; câu lạ hỏi GPT với
  luật Shopee, trả lời GPT không qua được kiểm tra thì "hỏi lại chủ shop" + báo Telegram.
"""
import logging
import re
from typing import Dict, List, Optional, Tuple

import httpx

from app.config import settings
from app.services import human_reply as hr

logger = logging.getLogger(__name__)

MIN_KG, MAX_KG = 55, 105

OWNER_REPLY = hr.OWNER_REPLY
ASK_MEASURE = "Anh cao nặng bao nhiêu để em tư vấn size chuẩn cho mình ạ?"
GREETING = "Dạ em chào anh, " + ASK_MEASURE[0].lower() + ASK_MEASURE[1:]

# (chủ đề, mẫu câu hỏi, câu trả lời). Thứ tự = ưu tiên. Chỉ điều shop đã công bố hoặc chính sách chung của Shopee.
SHOPEE_FAQ: List[Tuple[str, str, str]] = [
    ("owner",
     r"ra màu|phai màu|bay màu|co rút|co lại|bị co|xù lông|bị xù|bạc màu|lem màu|hỏa tốc|hoả tốc|trong ngày|"
     r"giống hình|giống ảnh|ảnh thật|hình thật|có video|quay video|\bclip\b|in hay thêu|thêu hay in|bong tróc|"
     r"hoá đơn|hóa đơn|xuất xứ|made in|có túi|gói quà|sỉ|\bsi\b|số lượng lớn|in theo yêu cầu|in tên|in logo",
     OWNER_REPLY),
    ("order_status",
     r"đơn (?:của )?(?:a|anh|e|em|c|chị|mình|tôi|t)\b.{0,20}(?:sao|chưa|đâu|bao giờ|khi nào)|đặt rồi|đã đặt|"
     r"chưa (?:nhận|thấy) (?:được )?hàng|khi nào (?:giao|gửi)|bao giờ (?:giao|gửi)|gửi hàng chưa|mã vận đơn|hủy đơn|huỷ đơn",
     "Dạ để em kiểm tra đơn rồi báo anh ngay nha."),
    ("return",
     r"đổi (?:size|hàng|trả|được|đc|dc)|đổi trả|trả hàng|trả lại|hoàn tiền|hoàn hàng|không vừa|ko vừa|k vừa|bảo hành",
     "Dạ hàng không vừa anh được trả hàng/hoàn tiền theo chính sách của Shopee nha, anh cần em hỗ trợ gì cứ nhắn em ạ?"),
    ("ship",
     r"ship|giao|vận chuyển|mấy ngày|bao lâu|bao giờ (?:nhận|tới|đến)|khi nào (?:nhận|tới|đến)|nhanh không|nhanh ko",
     "Dạ shop gửi hàng qua Shopee, phí ship và ngày nhận Shopee báo lúc anh đặt hàng nha, anh cần em tư vấn size không ạ?"),
    ("cod",
     r"\bcod\b|thanh toán khi nhận|trả tiền khi|kiểm tra hàng|xem hàng|được kiểm",
     "Dạ anh chọn thanh toán khi nhận hàng lúc đặt trên Shopee được nha, anh cần em tư vấn size không ạ?"),
    ("price",
     r"giá|bao nhiêu tiền|nhiêu tiền|bao nhiêu (?:1|một) (?:cái|áo)|đắt|mắc|giảm|bớt|khuyến mãi|\bsale\b|voucher|mã giảm|"
     r"freeship|rẻ hơn|combo",
     "Dạ giá em để đúng trên trang sản phẩm rồi nha anh, anh áp thêm mã giảm giá của Shopee nếu có ạ. "
     "Anh cao nặng bao nhiêu để em tư vấn size luôn cho mình ạ?"),
    ("hot",
     r"nóng không|nóng ko|có nóng|bí không|bí ko|thoáng không|mồ hôi|thấm hút|(?:mặc|đi) tập (?:được|đc|dc|ok)",
     "Dạ áo cotton 100% thoáng mát, mặc đi tập thoải mái lắm anh."),
    ("fabric",
     r"vải|chất liệu|chất vải|chất áo|chất gì|cotton|dày không|dày ko|mỏng không|mỏng ko|co giãn|nhăn|\bbền\b|rách",
     "Dạ áo cotton 100%, dày 260GSM, chống nhăn giữ form lâu anh nha."),
    ("unisex",
     r"nữ (?:mặc|mang)|con gái (?:mặc|có mặc)|cho nữ\b|\bunisex\b|nam nữ",
     "Dạ áo form unisex, nam nữ mặc đều được nha anh."),
    ("bigsize",
     r"(?:size|sz)\s*(?:2xl|xxl|3xl|lớn nhất|to nhất)|có (?:2xl|xxl|3xl)|size lớn|size to",
     "Dạ bên em có S, M, L, XL, size XL mặc vừa tới 105kg anh nha."),
    ("sizes",
     r"size nào|những size|size gì|mấy size|các size|có size gì|^\s*(?:sz|size)\s*(?:sao|thế nào|như nào|gì|nào)?\s*[?]*\s*$",
     "Dạ bên em có size S, M, L, XL, mặc vừa từ 55kg tới 105kg nha anh."),
    ("form",
     r"rộng không|rộng ko|có rộng|chật không|chật ko|form (?:rộng|to|như nào|sao|chuẩn)|oversize",
     "Dạ áo form oversize nên mặc rộng thoải mái anh ạ."),
    ("stock",
     r"còn (?:size|hàng|màu|đủ|không|ko|k)\b|hết hàng|có sẵn|có hàng",
     "Dạ mẫu này bên em còn đủ size nha anh."),
]

# Trả lời của GPT có mấy thứ này thì không gửi (sai luật Shopee hoặc tự bịa giá)
_BAD_GPT_RE = re.compile(
    r"facebook|\bfb\b|fanpage|messenger|zalo|instagram|tiktok|website|\bweb\b|inbox (?:page|trang)|"
    r"sđt|số điện thoại|so dien thoai|địa chỉ|chuyển khoản|\bck\b|momo|"
    r"\d+\s*k\b|\d{2,3}[.,]\d{3}|\d+\s*(?:đ|đồng|vnđ|vnd)\b|freeship|bảng giá|lên đơn|chốt đơn|"
    r"\b0\d{8,10}\b",
    re.IGNORECASE)

SYSTEM_PROMPT = (
    "Bạn là nhân viên shop FITMAN (áo gym oversize nam) trả lời khách trong CHAT SHOPEE. Xưng em, gọi khách là anh.\n"
    "- Trả lời 1-2 câu ngắn, thân thiện, kết thúc bằng 1 câu hỏi.\n"
    "- Khách đặt hàng ngay trên Shopee. KHÔNG xin số điện thoại, địa chỉ; KHÔNG nhắc Facebook, Zalo, website hay mua ngoài Shopee.\n"
    "- KHÔNG nói giá, phí ship, mã giảm giá: giá có trên trang sản phẩm.\n"
    "- Áo cotton 100%, dày 260GSM, form oversize, size S M L XL cho 55-105kg, mẫu nào cũng còn đủ size.\n"
    "- Không biết chắc thì trả lời đúng câu: \"" + OWNER_REPLY + "\""
)


def _faq(text_lower: str) -> Optional[str]:
    for _topic, pat, ans in SHOPEE_FAQ:
        if re.search(pat, text_lower):
            return ans
    return None


def size_answer(w: float, h: Optional[float]) -> str:
    from app.tools.business_rules import tinh_size
    who = f"{hr.fmt_h(h)} {hr.fmt_w(w)}" if h else hr.fmt_w(w)
    if w > MAX_KG:
        return (f"Dạ {who} thì size lớn nhất bên em (XL, vừa tới {MAX_KG}kg) mặc sẽ bị chật ạ, em xin lỗi anh nha.\n"
                f"Anh có mua cho người thân hay bạn bè không ạ?")
    if w < MIN_KG:
        return (f"Dạ size nhỏ nhất bên em là S, mặc vừa từ {MIN_KG}kg trở lên, {who} mặc sẽ hơi rộng ạ.\n"
                f"Mặc rộng kiểu oversize vẫn đẹp, anh chọn size S nha?")
    res = tinh_size(w, h)
    m = re.search(r"Áo (S|M|L|XL)", str(res.get("size") or ""))
    ao = m.group(1) if m else "XL"
    return f"Dạ {who} anh mặc size {ao} là vừa đẹp nha.\nAnh chọn size {ao} lúc đặt hàng giúp em nha, anh cần em tư vấn thêm gì không ạ?"


def known_measurements(texts: List[str]) -> Tuple[Optional[float], Optional[float]]:
    """Cân nặng, chiều cao mới nhất trong các tin của khách (tin mới nhất trước)."""
    from app.services.llm_service import extract_body_measurements_from_text
    w = h = None
    for t in texts:
        tw, th = extract_body_measurements_from_text(t)
        w = w or tw
        h = h or th
        if w and h:
            break
    return w, h


def code_reply(text: str, earlier_customer_texts: List[str], recent_bot: List[str]) -> Optional[str]:
    """Câu hay gặp: trả lời bằng code. None = câu lạ (hỏi GPT)."""
    from app.services.llm_service import extract_body_measurements_from_text
    low = (text or "").lower().strip()
    if not low:
        return None
    w_now, h_now = extract_body_measurements_from_text(text)
    if w_now:
        if not h_now:
            _, h_now = known_measurements(earlier_customer_texts)
        return size_answer(w_now, h_now)
    if h_now and re.search(r"\bsize\b|\bsz\b|\bvừa\b|mặc|cao", low):
        return f"Dạ {hr.fmt_h(h_now)} thì anh nặng bao nhiêu ký để em chọn size chuẩn cho mình ạ?"
    if "length" in hr.faq_topics(low):
        w, h = known_measurements(earlier_customer_texts)
        known_size = None
        if w and MIN_KG <= w <= MAX_KG:
            from app.tools.business_rules import tinh_size
            m = re.search(r"Áo (S|M|L|XL)", str(tinh_size(w, h).get("size") or ""))
            known_size = m.group(1) if m else None
        return f"{hr.measure_reply(low, known_size)}\n{'Anh cần em tư vấn thêm gì không ạ?' if known_size else ASK_MEASURE}"
    ans = _faq(low)
    if ans:
        if ans == OWNER_REPLY or ans.startswith("Dạ để em kiểm tra đơn"):
            return ans  # chủ shop trả lời tiếp, không hỏi thêm
        if not ans.rstrip().endswith("?"):
            w, _ = known_measurements(earlier_customer_texts)
            ans = f"{ans}\n{'Anh cần em tư vấn thêm gì không ạ?' if w else ASK_MEASURE}"
        return ans
    if hr.is_thanks(low):
        return "Dạ em cảm ơn anh ạ ❤️"
    if hr.is_greeting(low) or (not recent_bot and (hr.is_ping(low) or hr.is_ack(low))):
        return GREETING
    return None


def gpt_reply_ok(reply: str) -> bool:
    r = (reply or "").strip()
    return bool(r) and len(r) <= 400 and not _BAD_GPT_RE.search(r)


async def _ask_gpt(history: List[Dict[str, str]], text: str) -> str:
    if not settings.OPENAI_API_KEY:
        return ""
    messages = [{"role": "system", "content": SYSTEM_PROMPT}] + history[-10:] + [{"role": "user", "content": text}]
    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            res = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {settings.OPENAI_API_KEY}", "Content-Type": "application/json"},
                json={"model": settings.OPENAI_MODEL, "messages": messages, "max_tokens": 160, "temperature": 0.3})
            res.raise_for_status()
            return str(res.json()["choices"][0]["message"]["content"] or "").strip()
    except Exception as e:
        logger.warning(f"[Shopee] GPT lỗi: {e}")
        return ""


async def shopee_reply(text: str, history: List[Dict[str, str]]) -> Dict[str, object]:
    """history: [{"role": "user"|"assistant", "content": ...}] cũ -> mới (không gồm tin hiện tại).
    Trả {"reply": str, "need_owner": bool, "by": "code"|"gpt"}."""
    earlier = [m["content"] for m in reversed(history) if m.get("role") == "user" and m.get("content")]
    recent_bot = [m["content"] for m in history if m.get("role") == "assistant" and m.get("content")][-3:]
    rep = code_reply(text, earlier, recent_bot)
    if rep:
        need_owner = rep == OWNER_REPLY or rep.startswith("Dạ để em kiểm tra đơn")
        return {"reply": rep, "need_owner": need_owner, "by": "code"}
    gpt = await _ask_gpt(history, text)
    if gpt_reply_ok(gpt) and OWNER_REPLY not in gpt:
        if not gpt.rstrip().endswith("?"):
            gpt = f"{gpt.rstrip()}\n{ASK_MEASURE if not known_measurements(earlier)[0] else 'Anh cần em tư vấn thêm gì không ạ?'}"
        return {"reply": gpt, "need_owner": False, "by": "gpt"}
    return {"reply": OWNER_REPLY, "need_owner": True, "by": "gpt"}
