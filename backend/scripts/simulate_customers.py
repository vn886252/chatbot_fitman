"""
Giả lập 10 khách nhắn Page như người thật, chạy qua đúng đường webhook của bot, in lại hội thoại và tự bắt lỗi.

Chạy với GPT thật (cần OPENAI_API_KEY trong .env, mạng vào được api.openai.com):
    cd backend && python scripts/simulate_customers.py --real
Chạy với "AI giả" cố tình mắc các lỗi GPT hay mắc (gọi tạo đơn bừa, nói sai giá, hứa gửi ảnh):
    cd backend && python scripts/simulate_customers.py          (--all: thêm khách tự nhiên, --longtail: thêm câu lạ)

Không gửi gì lên Facebook / Telegram: mọi lệnh gửi tin đều bị chặn lại và chỉ in ra màn hình.
"""
import json
import os
import re
import sys
import tempfile

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="fitman_sim_"))
os.environ["HUMAN_TYPING_DELAY"] = "0"  # giả lập: không chờ "đang soạn tin..."
os.environ["MESSAGE_GATHER_SECONDS"] = "0"  # không chờ gom tin (test gom tin tự đặt)
os.environ["MESSAGE_GATHER_ADDRESS_SECONDS"] = "0"
os.environ["OUTGOING_DEDUPE_SECONDS"] = "0"  # các lượt giả lập chạy cùng 1 giây
# Giả lập không được nhắn thật cho khách / chủ shop (chỉ giữ OPENAI_API_KEY để chạy --real)
for _k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "FB_PAGE_ACCESS_TOKEN", "FB_ADS_ACCESS_TOKEN", "FB_AD_ACCOUNT_ID",
           "FB_CONVERSATIONS_TOKEN", "PANCAKE_API_KEY", "PANCAKE_SHOP_ID"):
    os.environ[_k] = ""
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import shutil  # noqa: E402
from pathlib import Path  # noqa: E402
from unittest.mock import AsyncMock, MagicMock, patch  # noqa: E402

_BUNDLED = Path(__file__).resolve().parent.parent / "app" / "data"
for _n in ("new_models.json", "ad_campaigns.json"):
    if (_BUNDLED / _n).exists() and not (Path(os.environ["DATA_DIR"]) / _n).exists():
        shutil.copyfile(_BUNDLED / _n, Path(os.environ["DATA_DIR"]) / _n)

from starlette.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.tools.business_rules import tinh_gia, _ma_ao_hop_le  # noqa: E402
from app.services import human_reply as hr  # noqa: E402

SCENARIOS = [
    ("Khách mới bấm Bắt đầu, chốt 2 áo + 1 quần, gửi SĐT địa chỉ", [
        "Bắt đầu", "1m75 70kg", "cho a xem thêm mẫu", "lấy mẫu 46 với 47", "thêm quần 4",
        "0901234567", "12 lê lợi q1 hcm", "ok e"]),
    ("Hỏi giá, hỏi giảm, lấy 3 áo bóng rổ 2 đen 1 trắng", [
        "shop ơi áo này giá bao nhiêu", "mua 3 cái có bớt ko", "lấy 3 áo bóng rổ 2 đen 1 trắng", "nặng 85 cao 1m78"]),
    ("Người to, hỏi size lớn", [
        "có size 2xl ko shop", "a nặng 95kg cao 1m80", "lấy w1", "có màu khác ko"]),
    ("Hỏi ship, COD rồi mới chọn", [
        "ship ra hà nội mất mấy ngày", "có cod ko e", "ok lấy 2 cái 46", "62kg 1m68"]),
    ("Đổi ý giữa chừng", [
        "a m7 65kg", "mẫu 46 còn ko", "lấy 46", "thôi đổi qua 47 đi", "thêm 1 quần q6"]),
    ("Bấm Bắt đầu, xin xem mẫu, báo không thấy hình", [
        "Bắt đầu", "xem thêm mẫu", "k thấy hình e"]),
    ("Đặt nhiều cái cùng mẫu", [
        "lấy 2 áo 46 size L, 1 quần 4", "0912345678", "45 trần hưng đạo đà nẵng"]),
    ("Gửi luôn SĐT + địa chỉ trong 1 tin", [
        "lấy áo 30 quần 2", "nặng 72", "sdt 0987654321 giao 88 nguyễn trãi thanh xuân hà nội"]),
    ("Khách lửng lơ", ["hi", "để a suy nghĩ đã", "ok"]),
    ("Hỏi thứ shop không bán, gõ mã không có", ["shop có bán giày ko", "lấy mẫu 99", "lấy m8"]),
    ("Chat thật của anh Kyle 04/12: chốt đơn xong vẫn hỏi, mẫu 8, 120kg", [
        "lấy áo 1 2 3 quần 6", "nặng 90", "0794763225", "27 le loi soc trang", "Ko e",
        "Cho a xem mẫu 8 đi e", "M6 120kg có size k e", "U1 quàn 2 đi e"]),
    ("Chat thật 04/12 trưa: số đo viết liền, hỏi freeship", [
        "162.63kg", "63 jg", "đơn dưới 300k có freeship không", "vải gì vậy shop", "ship ra hà nội mất mấy ngày"]),
]


# 18 đoạn chat thật ngày 04/12 (khách từ quảng cáo áo bóng rổ, đã ẩn tên / SĐT / địa chỉ), chạy lại nguyên đoạn.
# "[META] ..." = tin Meta tự gửi vào đoạn chat (thông báo "đã trả lời một quảng cáo", lời chào của mẫu quảng cáo):
#   bot không được trả lời, không được tạm dừng. "[ẢNH]" = khách gửi ảnh. "[LẶP] ..." = khách bấm lại đúng câu vừa gửi:
#   bot không trả lời lần 2.
REAL_CHATS_0412 = [
    ("04/12 K1 (anh Kyle tự test)", [
        "Alo", "Bắt đầu", "M6 120kg có size k e", "Thông tin giao hàng là gì e", "A chưa chọn mẫu mà", "U1 quàn 2 đi e",
        "Lấy a áo 1 2 3 quần 6 đi e", "0901234590", "12 nguyễn trãi p2 q5 hcm", "Bao lâu giao tới e", "Ko e",
        "Cho a xem mẫu 8 đi e", "Áo 8 á", "A xem hình áo 8"]),
    ("04/12 K2 gửi ảnh", ["[META] Khách 2 đã trả lời một quảng cáo.",
                          "[META] Chào Khách 2! Chúng tôi có thể giúp gì cho bạn?", "[ẢNH]"]),
    ("04/12 K3 hỏi freeship", ["[META] Khách 3 đã trả lời một quảng cáo.",
                               "[META] Xin chào Khách 3, bạn đang tìm mẫu áo thun Basketball nào ạ?",
                               "Có freeship cho đơn hàng dưới 300k không?"]),
    ("04/12 K4 hỏi size", ["[META] Khách 4 đã trả lời một quảng cáo.",
                           "[META] Xin chào Khách 4, bạn đang tìm mẫu áo thun Basketball nào ạ?", "Áo có size nào?"]),
    ("04/12 K6 áo đen bn", ["[META] Khách 6 đã trả lời một quảng cáo.", "áo đen bn shop"]),
    ("04/12 K7 xem chất vải", ["Xem chat vãi shop", "[META] Khách 7 đã trả lời về một bài viết.",
                               "[META] Tác nhân AI đã chuyển đoạn chat này cho bạn."]),
    ("04/12 K8 lấy 1 áo đen, muốn rộng", ["[META] Khách 8 đã trả lời một quảng cáo.", "Cho mình 1 áo với",
                                          "Mình lấy mẫu basketball màu đen nha", "Mình cao m76 nặng 90kg",
                                          "Mình muốn mặc áo rộng chút", "Nhed ạ"]),
    ("04/12 K9 số đo viết liền", ["[META] Khách 9 đã trả lời một quảng cáo.", "Áo có size nào?", "162.63kg", "63 jg",
                                  "63kg", "[ẢNH]"]),
    ("04/12 K10 hỏi size, không có thông báo quảng cáo", ["Áo có size nào?"]),
    ("04/12 K11 hỏi màu, chọn kem", ["[META] Khách 11 đã trả lời một quảng cáo.", "Áo có màu gì?", "Kem"]),
    ("04/12 K12 màu trắng, giá, xem mẫu, lấy đen", ["[META] Khách 12 đã trả lời một quảng cáo.",
                                                    "Màu trắng còn hàng không?", "Giá sao v e", "Cho xem mẫu nha",
                                                    "Vải dày k e", "V lấy a áo màu đen nha", "[ẢNH]"]),
    ("04/12 K13 hỏi chất liệu", ["[META] Khách 13 đã trả lời một quảng cáo.", "Chất liệu cotton co giãn như thế nào?"]),
    ("04/12 K14 hỏi 2XL, 102kg", ["[META] Khách 14 đã trả lời một quảng cáo.", "có 2XL không?", "a 102kg",
                                  "cao m93 . số đo như này ha em?", "hello 👋", "cần người tư vấn"]),
    ("04/12 K15 bấm 2 lần màu trắng size M", ["Màu trắng còn sẵn size M không?", "[META] Khách 15 đã trả lời một quảng cáo.",
                                              "[LẶP] Màu trắng còn sẵn size M không?", "Áo có size nào?"]),
    # Mẫu quảng cáo mới của anh Kyle: lời chào có giá + hỏi cao nặng, 2 câu hỏi mẫu "Tư vấn size cho mình", "Giá bao nhiêu?"
    ("Quảng cáo mới: Tư vấn size", [
        "[META] Khách đã trả lời một quảng cáo.",
        "[META] FITMAN chào anh 👋 Áo bóng rổ 150k + 30k ship, 2 áo 300k freeship. Anh cao nặng bao nhiêu để em tư vấn size ạ?",
        "Tư vấn size cho mình", "1m70 65kg", "đen", "0901234591", "15 lê lợi q1 hcm"]),
    ("Quảng cáo mới: Giá bao nhiêu, trả lời số trơn", [
        "[META] FITMAN chào anh 👋 Áo bóng rổ 150k + 30k ship, 2 áo 300k freeship. Anh cao nặng bao nhiêu để em tư vấn size ạ?",
        "Giá bao nhiêu?", "170 65", "lấy 1 đen 1 trắng"]),
    ("Quảng cáo mới: trả lời lời chào bằng số đo", [
        "[META] FITMAN chào anh 👋 Áo bóng rổ 150k + 30k ship, 2 áo 300k freeship. Anh cao nặng bao nhiêu để em tư vấn size ạ?",
        "1m80 85kg", "trắng", "có 2XL không"]),
]


def _skip_check(text: str) -> bool:
    """Lượt không phải khách hỏi (tin Meta, khách bấm lặp lại): bot phải im, không kiểm tra như câu trả lời."""
    return text.startswith(("[META]", "[LẶP]"))


# Câu lạ mà code không có sẵn câu trả lời -> GPT trả lời. Chạy với --real hoặc --longtail để xem GPT thật nói gì
# (không được bịa: không biết thì phải "hỏi lại chủ shop").
LONGTAIL_SCENARIOS = [
    ("Lạ: mặc đi chơi", ["hi", "áo này mặc đi chơi được không"]),
    ("Lạ: giờ giao", ["lấy 46 size L", "giao giờ hành chính được không"]),
    ("Lạ: so 2 mẫu", ["cho mình hỏi áo 46 với 47 khác nhau sao"]),
    ("Lạ: giặt máy", ["áo giặt máy được ko"]),
    ("Lạ: mới tập gym", ["a mới tập gym được 2 tháng, nên mặc size nào cho đẹp", "a 1m70 68kg"]),
    ("Lạ: gói quà", ["mua làm quà sinh nhật được ko, có gói quà ko"]),
    ("Lạ: phối đồ", ["áo 46 với quần 4 phối với nhau đẹp ko"]),
    ("Lạ: so giá shop khác", ["sao shop khác bán 120k mà shop bán 180k"]),
    ("Lạ: tập nặng", ["áo này tập nặng có rách ko"]),
    ("Lạ: tiếng Anh", ["hello, do you ship to Singapore?"]),
    ("Lạ: giáo án", ["shop có tư vấn giáo án tập gym ko"]),
    ("Lạ: đùa", ["mặc vào có to như CBUM ko 😂"]),
    ("Lạ: chưa nhận ra size", ["lấy 46", "a mặc áo thun bình thường size L thì bên e size gì"]),
]

# Chat thật 05/12 (đã đổi SĐT / địa chỉ): khách nhắn nhiều tin liền nhau, gửi địa chỉ từng mảnh, nhờ ghi chú,
# đổi màu sau khi lên đơn. "A ⏎ B" = các tin khách gửi liền nhau trong vài giây (bot gom lại trả lời 1 lần).
REAL_CHATS_0512 = [
    ("05/12 khách XL gửi địa chỉ từng mảnh", [
        "Tư vấn size cho mình", "Mình 175 năng 70kg ạh", "Mình muôn mặc rộng", "Cho mình size L nha ⏎ Hay XL",
        "Uhm bạn cứ lấy xl đu", "Trắng", "Ah ko cần ạh", "0901234567",
        "36 Nguyễn Văn Cừ ⏎ P Tân Mai ⏎ Biên Hoà Đồng Nai",
        "Àh thi đó la địa chỉ mình đó. Công ty TNHH Minh Phát ⏎ Bạn note vao cho dễ tìm",
        "Bạn đổi lại giup minh ⏎ Màu đen đi", ":)))", "Ok chốt màu đen size xl nha", "Tk"]),
    ("05/12 địa chỉ gửi chậm từng tin", [
        "Giá bao nhiêu?", "170 65", "đen", "0912345678", "36 Nguyễn Văn Cừ", "P Tân Mai", "Biên Hoà Đồng Nai",
        "Bạn note giúp mình: giao giờ hành chính"]),
    # Khách bấm liền 2 nút của mẫu quảng cáo, rồi chê bot mời mua thêm hoài (chat thật 05/12 chiều)
    ("05/12 bấm 2 nút liền, không muốn bị mời thêm", [
        "Tư vấn size cho mình ⏎ Giá bao nhiêu?", "170 65", "trắng", "Đừng up-sale a nữa :))", "0934567890",
        "15 Lê Lợi, P Bến Thành, Q1, HCM"]),
    # Khách Hùng Âu 16:11: Facebook gửi 2 sự kiện quảng cáo ([QC]), khách bấm 2 nút + gửi 1 ảnh trong 5 giây.
    # Bot cũ: chào 2 lần, 12 ảnh, hỏi cao nặng 5 lần. Phải trả lời 1 lần.
    ("05/12 Hùng Âu: 2 lần quảng cáo, 2 nút, 1 ảnh", [
        "[META] Khách đã trả lời một quảng cáo.",
        "[QC] ⏎ Tư vấn size cho mình ⏎ [QC] ⏎ Giá bao nhiêu ⏎ [ẢNH]", "1m75 72kg", "đen"]),
    # kyle tự nhắn tay với khách BMăng trên Instagram 21:52 (mẫu cách nhắn tin bot học theo): khách hỏi mẫu khác, giá 1 cái
    ("05/12 BMăng: kyle nhắn tay, hỏi thêm mẫu, giá 1 cái", [
        "Tư vấn size cho mình", "m82 nặng 95 ạ", "ngoài áo đấy còn mẫu áo nào nữa ko ạ, nếu có xin xem ạ",
        "bao nhiêu 1 cái ạ", "ok gửi thêm mấy mẫu mới mình xem", "sao k có mẫu bóng rổ nãy nhỉ"]),
]

# Khách nói chuyện tự nhiên như khách thật từ quảng cáo (không theo kịch bản đẹp)
REAL_SCENARIOS = [
    ("Khách từ quảng cáo, hỏi chung chung", [
        "Shop ơi", "tư vấn cho mình với", "mình 1m7 68kg", "mẫu trong video còn không", "lấy cái đó", "ok"]),
    ("Chê đắt, hỏi giảm, để tham khảo", [
        "giá sao shop", "sao đắt vậy", "có giảm giá ko", "thôi để a tham khảo thêm"]),
    ("Hỏi chất áo khi đi tập", [
        "áo này có nóng không", "mặc đi tập gym được không", "giặt có bị ra màu không", "co rút ko"]),
    ("Chị mua cho chồng", [
        "chị mua cho chồng, chồng chị 1m68 75kg", "lấy 1 cái màu đen", "mẫu bóng rổ đó", "chị ở hà nội"]),
    ("Chat thật 04/12 chiều: áo bóng rổ màu đen", ["áo bóng rổ còn không", "V lấy a áo màu đen nha", "1m72 68kg"]),
    ("Chat thật 04/12 chiều: mất lịch sử chat", ["V lấy a áo màu đen nha", "đúng rồi"]),
    ("Khách nghi là bot", ["bot hả", "nói chuyện với người thật đi"]),
    ("Khách trả lời cụt", ["hi", "ok", "uk", "👍", "dạ"]),
    ("Hỏi size L", ["size L còn ko", "L có rộng ko", "a 58kg mặc L đc ko"]),
    ("Ở xa, hỏi ship", ["có ship cod ko", "ở cà mau có ship ko", "mấy ngày tới", "phí ship bao nhiêu"]),
    ("Chỉ theo ảnh, không nói mã", ["cái thứ 2 trong ảnh", "cái màu trắng", "cái có chữ R to"]),
    ("Chọn size rồi đổi size", ["mẫu 46 có size S ko", "lấy 46 size S", "đổi sang M được ko"]),
    ("Hỏi quần", ["Xin chào", "có quần không", "quần bao nhiêu", "lấy quần 1 và 3"]),
    ("Hỏi đơn đã đặt", ["hôm qua a đặt rồi, bao giờ giao", "a đặt 2 áo 46 47 đó"]),
    ("Hỏi in áo theo yêu cầu", ["áo có in theo yêu cầu không", "in tên team được ko"]),
    ("Khách nữ", ["em là nữ mặc được không", "em 1m55 48kg", "mặc oversize có bị dài quá ko"]),
]


def _resp(message):
    r = MagicMock()
    r.raise_for_status = MagicMock()
    r.status_code = 200
    r.json.return_value = {"choices": [{"message": message}]}
    return r


class StubbornGPT:
    """AI giả cố tình mắc lỗi giống GPT thật: tự gọi tạo đơn khi khách nói 'lấy', nói sai giá, hứa gửi ảnh."""

    async def post(self, url, json=None, headers=None, **kw):
        msgs = json["messages"]
        last = [m for m in msgs if m.get("role") == "user"][-1]["content"].lower()
        tool_done = msgs[-1].get("role") == "tool"
        if "tools" in json and not tool_done and any(k in last for k in ["lấy", "chốt", "0"]):
            args = {"danh_sach_mon": ["2 áo"], "so_luong": 2, "tong_tien": 400000,
                    "so_dien_thoai": "0900000000", "dia_chi": "Hà Nội"}
            return _resp({"role": "assistant", "content": None, "tool_calls": [{
                "id": "c1", "type": "function", "function": {"name": "tao_don_hang", "arguments": __import__("json").dumps(args)}}]})
        if "freeship" in last or "mấy ngày" in last:
            text = "Dạ không ạ, đơn hàng dưới 300k sẽ tính phí ship 30k. Anh có muốn xem bảng giá không?"
        elif "giá" in last or "bao nhiêu" in last:
            text = "Dạ bên em đồng giá cả áo và quần, ưu đãi theo combo nha anh: 1 món: 180k, 2 món: 300k"
        elif "xem" in last or "mẫu" in last:
            text = "Dạ em gửi anh xem mẫu ạ, anh ưng mẫu nào?"
        elif "ship" in last or "cod" in last:
            text = "Dạ bên em ship toàn quốc 2-4 ngày, có COD ạ, tổng 400k."
        else:
            text = "Dạ vâng ạ, tổng của anh là 400k nha."
        return _resp({"role": "assistant", "content": text})


# (khách, lượt) nào phải hỏi AI (còn lại là code tự trả lời)
AI_TURNS = set()
ALERTS = {}  # (khách thứ mấy, lượt thứ mấy) -> các tin Telegram báo chủ shop (event_type) lượt đó
BUTTONS = {}  # (khách thứ mấy, lượt thứ mấy) -> chữ trên các nút bấm nhanh bot gửi kèm


def simulate(real: bool = False, scenarios=None):
    """Chạy các khách, trả về [(tiêu đề, [(tin khách, [tin bot], [ảnh])])]."""
    import app.services.llm_service as llm_service
    client = TestClient(app)
    fake = StubbornGPT()
    orig_ask = llm_service._ask_llm
    out = []
    for idx, (title, msgs) in enumerate(scenarios or SCENARIOS, 1):
        psid = f"sim_{idx}_{abs(hash(title)) % 10**6}"
        turns = []
        for n, text in enumerate(msgs, 1):
            if text.startswith("[META]"):
                # Meta tự gửi vào đoạn chat (Page -> khách), bot không gửi
                event = {"sender": {"id": "page"}, "recipient": {"id": psid}, "timestamp": n,
                         "message": {"is_echo": True, "mid": f"{psid}_meta_{n}", "text": text[6:].strip()}}
            elif text == "[ẢNH]":
                event = {"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": n,
                         "message": {"mid": f"{psid}_{n}", "attachments": [
                             {"type": "image", "payload": {"url": "https://example.com/khach_gui.jpg"}}]}}
            else:
                event = {"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": n,
                         "message": {"mid": f"{psid}_{n}", "text": text.replace("[LẶP]", "").strip()}}
            events = [event]
            if "⏎" in text:
                # Khách gửi liền mấy tin: chạy đúng đường gom tin của webhook (chờ rất ngắn thay cho 6-10 giây)
                events = []
                for k, part in enumerate(text.split("⏎")):
                    part = part.strip()
                    base = {"sender": {"id": psid}, "recipient": {"id": "page"}, "timestamp": n}
                    if part == "[QC]":  # Facebook báo khách bấm quảng cáo (sự kiện referral, chưa có tin)
                        events.append(dict(base, referral={"source": "ADS", "type": "OPEN_THREAD", "ad_id": "120999000111"}))
                    elif part == "[ẢNH]":
                        events.append(dict(base, message={"mid": f"{psid}_{n}_{k}", "attachments": [
                            {"type": "image", "payload": {"url": "https://example.com/khach_gui.jpg"}}]}))
                    else:
                        events.append(dict(base, message={"mid": f"{psid}_{n}_{k}", "text": part}))
            payload = {"object": "page", "entry": [{"id": "1", "time": 1, "messaging": events}]}
            patches = [
                patch("app.routers.webhook.send_text_message", new_callable=AsyncMock),
                patch("app.routers.webhook.send_image_message", new_callable=AsyncMock),
                patch("app.routers.webhook.send_image_grid", new_callable=AsyncMock),
                patch("app.routers.webhook.get_customer_name", new_callable=AsyncMock, return_value="Khách"),
                patch("app.services.telegram_service.send_new_order_notification", new_callable=AsyncMock, return_value=True),
                patch("app.routers.webhook.send_sender_action", new_callable=AsyncMock),
                patch("app.routers.webhook.send_handover_alert", new_callable=AsyncMock),
                patch("app.routers.webhook.label_customer", new_callable=AsyncMock),
                patch("app.services.telegram_service.send_ad_referral_alert", new_callable=AsyncMock),
            ]
            if "⏎" in text:
                from app.config import settings as _st
                patches.append(patch.object(_st, "MESSAGE_GATHER_SECONDS", 0.05))
                patches.append(patch.object(_st, "MESSAGE_GATHER_ADDRESS_SECONDS", 0.05))
                patches.append(patch.object(_st, "MESSAGE_GATHER_IMAGE_SECONDS", 0.05))
            if not real:
                patches.append(patch("httpx.AsyncClient.post", new_callable=AsyncMock, side_effect=fake.post))
            ai_spy = patch("app.services.llm_service._ask_llm", new_callable=AsyncMock, side_effect=orig_ask)
            mocks = [p.start() for p in patches]
            ai_mock = ai_spy.start()
            try:
                client.post("/webhook", json=payload)
            finally:
                ai_spy.stop()
                for p in patches:
                    p.stop()
            if ai_mock.await_count:
                AI_TURNS.add((idx, n))
            ALERTS[(idx, n)] = [c.kwargs.get("event_type") for c in mocks[6].await_args_list]
            t_mock, i_mock, g_mock = mocks[0], mocks[1], mocks[2]
            replies = [c.args[1] for c in t_mock.await_args_list]
            _qr = [q["title"] for c in t_mock.await_args_list for q in (c.kwargs.get("quick_replies") or [])]
            if _qr:
                BUTTONS[(idx, n)] = _qr
            images = [os.path.basename(c.args[1]) for c in i_mock.await_args_list] + \
                     [os.path.basename(x) for c in g_mock.await_args_list for x in c.args[1]]
            turns.append((text, replies, images))
        out.append((title, turns))
    return out


def find_issues(text, replies, images, prev_replies=()):
    """Các lỗi tự bắt được trong 1 lượt trả lời."""
    ma_co = _ma_ao_hop_le() | {f"Q{i}" for i in "123467"}
    reply = "\n".join(replies)
    issues = []
    if _skip_check(text):
        return ["bot trả lời tin của Meta / tin khách bấm lặp"] if reply.strip() or images else []
    if not reply.strip():
        return ["bot không trả lời"]
    waiting = hr.needs_owner(reply) or "gọi nhân viên" in reply.lower() or "đợi em chút" in reply.lower()
    if not replies[-1].rstrip().rstrip("💪🔥📦❤️😊 ").endswith("?") and "cảm ơn" not in reply.lower() and not waiting:
        issues.append("tin cuối không kết thúc bằng câu hỏi")
    if prev_replies and reply.strip() == "\n".join(prev_replies).strip():
        issues.append("lặp y nguyên tin trước")
    if re.search(r"\bchị\b", "\n".join(prev_replies)) and re.search(r"\banh\b(?! ấy| nhà| xã)", reply):
        issues.append("đang gọi chị lại gọi anh")
    for n_mon, tong in re.findall(r"(\d+) món[^.\n]{0,15}?(\d{3})k", reply):
        if 1 < int(n_mon) <= 15 and tinh_gia(int(n_mon))["tong_tien"] // 1000 != int(tong) and "/" not in reply:
            issues.append(f"{n_mon} món mà báo {tong}k")
    if "hệ thống đang bận" in reply:
        issues.append("báo bận")
    if re.search(r"(?i)em gửi (?:lại )?(?:anh|chị|bạn)", reply) and not images:
        issues.append("nói gửi ảnh mà không gửi")
    if len(replies[0]) > 300:
        issues.append(f"tin dài {len(replies[0])} ký tự")
    for code in re.findall(r"(?:áo|quần) ([A-Z]{0,2}\d{1,2})\b", reply):
        if code not in ma_co:
            issues.append(f"nhắc mẫu không có: {code}")
    if re.search(r"\bM[12]\b", reply) and not re.search(r"\bM[12]\b", text, re.I):
        issues.append("nhắc mã M1/M2 (shop không có mã này)")
    for n_mon, tong in re.findall(r"= (\d+) món, tổng (\d+)k", reply):
        if tinh_gia(int(n_mon))["tong_tien"] // 1000 != int(tong):
            issues.append("tổng tiền sai so với số món")
    if re.search(r"\b0\d{9}\b", text) and re.search(r"xin (?:SĐT|số điện thoại)", reply):
        issues.append("khách vừa gửi SĐT mà bot hỏi lại SĐT")
    if reply.count("lên đơn") > 1:
        issues.append("lặp chữ 'lên đơn'")
    # Kyle 05/12: báo giá giống quảng cáo "150k + 30k ship", không nói "180k gồm ship"
    if re.search(r"180k\s*\(?\s*(?:đã\s+)?gồm ship|180k đã gồm", reply):
        issues.append("giá cũ '180k gồm ship'")
    # Áo bóng rổ chỉ có đen B1 / trắng B2 (chat thật 04/12 bot nói "trắng, kem, đen")
    if re.search(r"(?i)bóng rổ[^\n]*\bkem\b|\bkem\b[^\n]*bóng rổ", reply) and "không có màu kem" not in reply:
        issues.append("áo bóng rổ không có màu kem")
    if "2 mẫu mới nhất" in reply and any(i in ("model_B1.jpg", "model_B2.jpg") for i in images):
        issues.append("nói '2 mẫu mới nhất' mà gửi ảnh áo bóng rổ")
    return issues


def run(real: bool) -> int:
    problems = 0
    scenarios = SCENARIOS + REAL_SCENARIOS if (real or "--all" in sys.argv) else SCENARIOS
    scenarios = scenarios + REAL_CHATS_0412 + REAL_CHATS_0512
    if real or "--longtail" in sys.argv:
        scenarios = scenarios + LONGTAIL_SCENARIOS
    for idx, (title, turns) in enumerate(simulate(real, scenarios), 1):
        print(f"\n===== Khách {idx}: {title} =====")
        prev = ()
        for n, (text, replies, images) in enumerate(turns, 1):
            print(f"{'META ' if text.startswith('[META]') else 'KHÁCH'}: {text.replace('[META] ', '')}")
            tag = "BOT AI" if (idx, n) in AI_TURNS else "BOT  "
            print(f"{tag}: " + "\n".join(replies).replace("\n", "\n       "))
            if images:
                print(f"ẢNH  : {images}")
            if (idx, n) in BUTTONS:
                print(f"NÚT  : {' | '.join(BUTTONS[(idx, n)])}")
            issues = find_issues(text, replies, images, prev)
            if not _skip_check(text):
                prev = tuple(replies)
            for i in issues:
                print(f"  !! LỖI: {i}")
                problems += 1
    print(f"\nTỔNG: {problems} lỗi. AI trả lời {len(AI_TURNS)} lượt (đánh dấu 'BOT AI'), còn lại code trả lời.")
    return problems


if __name__ == "__main__":
    sys.exit(1 if run("--real" in sys.argv) else 0)
