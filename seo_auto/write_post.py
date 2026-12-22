#!/usr/bin/env python3
"""Viết 1 bài blog SEO cho web FITMAN bằng AI (OpenAI), theo cách lên dàn ý của claude-seo.

Mỗi lần chạy:
  1. Lấy chủ đề kế tiếp trong seo_auto/blog_topics.json chưa có bài (bỏ qua chủ đề đang chờ duyệt).
  2. Gửi AI dàn ý kiểu content brief: từ khoá chính, ý định người tìm, cấu trúc H2, FAQ,
     link nội bộ tới trang sản phẩm, và BẢNG SỰ THẬT của shop (giá, size, chính sách).
  3. Kiểm tra bài: độ dài, tiêu đề, mô tả, giá/size không lệch bảng giá, không nhắc Shopee/TikTok,
     link sản phẩm có thật. Sai thì bắt AI viết lại (tối đa 3 lần).
  4. Chấm bài bằng page_checks.py của claude-seo (nếu có --tools).
  5. Lưu backend/app/content/blog/<slug>.md và in kết quả (JSON) cho GitHub Actions.

Cần biến môi trường OPENAI_API_KEY. Mặc định dùng gpt-6.2-sol (lùi sang gpt-6.1-terra, gpt-4o-mini nếu lỗi);
đổi bằng biến BLOG_OPENAI_MODEL.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app import blog, seo  # noqa: E402

TOPICS = Path(__file__).resolve().parent / "blog_topics.json"
VN_TZ = timezone(timedelta(hours=7))
BANNED = ["shopee", "tiktok", "tik tok", "lazada", "tiki"]
# Các con số tiền được phép xuất hiện (nghìn đồng): giá lẻ, ship, combo
ALLOWED_PRICES_K = {150, 30, 300, 400, 130, 180}

SHOP_FACTS = """BẢNG SỰ THẬT CỦA SHOP (chỉ được dùng đúng các thông tin này, không tự thêm):
- Shop: FITMAN Sportswear, bán online đồ tập gym nam form oversize phong cách thể hình (CBUM, RAW, YoungLA, Wolves, áo bóng rổ).
- Giá: 1 món 150.000đ + 30.000đ ship. 2 món 300.000đ freeship. 3 món 400.000đ freeship. Từ món thứ 4 thêm 130.000đ mỗi món. Áo và quần tính chung.
- Áo: cotton 100% 260GSM, form oversize: vai rộng, nách rộng, tay dài ngang khuỷu, thân suông che bụng.
- Size áo theo cân nặng: S dưới 60kg, M 60-72kg, L 73-81kg, XL 82-105kg. Cao dưới 1m65 hoặc có bụng thì lên 1 size. Trên 105kg shop chưa có size. Không có size 2XL.
- Quần short: size M, L, XL. Vải tuỳ mẫu: dù co giãn 4 chiều, lưới mesh 2 lớp thoáng khí, thun nỉ da cá co giãn.
- Giao hàng toàn quốc 1-4 ngày, ship COD, được kiểm tra hàng trước khi trả tiền.
- Đổi size miễn phí trong 7 ngày (hàng còn tem mác, chưa giặt).
- Tư vấn size qua Messenger: nhắn chiều cao, cân nặng.
- Trang có công cụ tư vấn size: /#size-finder. Danh sách mẫu: /#catalog."""

RULES = """LUẬT VIẾT:
- Tiếng Việt tự nhiên, xưng "anh em" với người đọc, giọng người tập gym lâu năm, thẳng thắn, không sến.
- Viết cho NGƯỜI ĐỌC trước: trả lời đúng câu hỏi họ tìm ngay đoạn đầu, có mẹo cụ thể, ví dụ số đo thật.
- Từ khoá chính xuất hiện tự nhiên trong tiêu đề, câu đầu tiên và 1-2 tiêu đề H2. Không nhồi từ khoá.
- Dài 900-1400 chữ. 4-6 mục "## " (H2), có thể có "### ". Cuối bài có mục "## Câu hỏi thường gặp" 3 câu hỏi dạng "### Câu hỏi?" kèm trả lời ngắn.
- Chỉ dùng Markdown: "## ", "### ", đoạn văn, "- " gạch đầu dòng, "1. " danh sách số, **đậm**, [chữ](/đường-dẫn). Không bảng, không ảnh, không HTML, không "# " (H1).
- Chèn 2-4 link nội bộ: tới trang sản phẩm trong danh sách được cho (đúng đường dẫn /san-pham/...), /#size-finder hoặc /#catalog. Không link web khác.
- Chỉ nói về giá, size, vải, giao hàng, đổi trả đúng BẢNG SỰ THẬT. Không bịa số liệu, không bịa đánh giá khách, không hứa giảm giá/khuyến mãi.
- TUYỆT ĐỐI không nhắc Shopee, TikTok, Lazada, Tiki hay sàn thương mại điện tử nào.
- Không lời khuyên y tế, thuốc, thực phẩm chức năng. Bài về tập luyện thì khuyên hỏi huấn luyện viên khi cần.
- Nhắc sản phẩm của shop tối đa 2-3 lần, tự nhiên, không biến bài thành quảng cáo.
TRẢ VỀ JSON: {"title": "...", "description": "...", "body": "...markdown..."}
- title: 40-60 ký tự, có từ khoá chính, không có chữ FITMAN.
- description: 120-155 ký tự, có từ khoá, nói rõ người đọc được gì."""


def slugify(text: str) -> str:
    t = text.lower().replace("đ", "d")
    t = unicodedata.normalize("NFD", t)
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9]+", "-", t).strip("-")
    return t[:70].rstrip("-")


def pick_topic(skip: List[str], slug_arg: Optional[str]) -> Optional[Dict[str, Any]]:
    topics = json.loads(TOPICS.read_text(encoding="utf-8"))
    existing = {p["slug"] for p in blog.load_posts(include_future=True)}
    for t in topics:
        t["slug"] = slugify(t["keyword"])
        if slug_arg:
            if t["slug"] == slug_arg:
                return t
            continue
        if t["slug"] not in existing and t["slug"] not in skip:
            return t
    return None


def product_lines(ids: str) -> List[Dict[str, str]]:
    want = [x.strip().upper() for x in ids.split(",") if x.strip()]
    by_id = {str(p.get("id", "")).upper(): p for p in seo.load_products()}
    out = []
    for i in want:
        p = by_id.get(i)
        if p:
            out.append({"id": str(p["id"]), "name": p.get("name", ""), "url": seo.product_path(p),
                        "fabric": p.get("fabric", ""), "desc": p.get("desc", "")})
    return out


IMAGE_RULES = """
ẢNH MINH HOẠ: thêm vào JSON khoá "images" gồm đúng 3 phần tử {"scene": "...", "alt": "..."}.
- Ảnh sẽ do AI vẽ người mẫu nam châu Á, dáng thể hình, lần lượt MẶC TỪNG MẪU ÁO trong danh sách sản phẩm, cả ảnh
  quay mặt trước lẫn quay lưng (máy tự chọn), khung hình từ giữa đùi trở lên, trông như ảnh chụp thật.
- scene: tiếng Anh, 1-2 câu tả bối cảnh NGOÀI TRỜI có thật ngoài đời + việc người mẫu đang làm, hợp nội dung bài
  (máy vẽ ảnh chỉ làm được cảnh ngoài trời: sân bóng rổ, đường phố, vỉa hè, công viên, bãi tập ngoài trời), vd:
  "old concrete neighborhood basketball court in Vietnam on an overcast afternoon, chain-link fence, trees and low
  houses behind him, holding a basketball at his hip, small natural smile". Bối cảnh ở Việt Nam, đời thường.
  Ánh sáng dịu cho giống ảnh chụp thật: trời râm, bóng mát, nắng sớm nhẹ; tránh ngược sáng, nắng gắt, hoàng hôn,
  đèn đêm (dễ ra ảnh như ghép). Không tả chân, giày, mặt đất (máy chụp nửa người). Không ghi hướng nhìn (trước/sau), không mô tả lại chiếc áo, không nhắc chữ in trên áo, không thêm chữ/logo,
  không người thứ hai, không dùng chữ kiểu "cinematic", "8k", "epic", "dramatic". 3 ảnh khác bối cảnh hoặc tư thế.
- alt: tiếng Việt, 8-15 chữ tả đúng bối cảnh ảnh, có liên quan từ khoá chính. KHÔNG ghi tên/mã mẫu áo (cùng 1
  bối cảnh dùng cho nhiều mẫu, máy tự ghi thêm tên mẫu).
- Chủ shop chọn 1 ảnh đặt đầu bài và tối đa 6 ảnh rải trong bài: KHÔNG chèn ảnh vào body, máy tự chèn."""


def brief(topic: Dict[str, Any], prods: List[Dict[str, str]], with_images: bool = False) -> str:
    plist = "\n".join(f"- {p['name']} (mã {p['id']}, {p['fabric']}): {p['desc']} -> link {p['url']}" for p in prods)
    others = [p["title"] for p in blog.load_posts()][:10]
    return f"""CONTENT BRIEF
Từ khoá chính: {topic['keyword']}
Ý định người tìm: muốn được hướng dẫn/giải thích rõ ràng, áp dụng được ngay.
Hướng bài: {topic['angle']}
Sản phẩm của bài: PHẢI nhắc MỖI mẫu dưới đây ít nhất 1 lần ở chỗ hợp ý, kèm đúng link (cuối bài hiện các mẫu này kèm ảnh):
{plist or '- (không có)'}
Bài đã có trên blog (đừng viết trùng ý): {', '.join(others) or 'chưa có'}

{SHOP_FACTS}

{RULES}{IMAGE_RULES if with_images else ""}"""


# Model viết bài (bảng giá OpenAI 12/2026, mỗi 1 triệu token vào/ra): gpt-6.2-sol 2$/10$, khoảng
# 0,02-0,03$ một bài, viết tốt hơn hẳn gpt-4o-mini. Kyle 22/12: không cần astra (8$/40$) cho bài SEO.
# Không gọi được thì lùi sang model rẻ hơn.
DEFAULT_MODELS = ["gpt-6.2-sol", "gpt-6.1-terra", "gpt-4o-mini"]
USED_MODEL: Dict[str, str] = {}


def _parse_json(text: str) -> Dict[str, Any]:
    text = (text or "").strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


def call_ai(messages: List[Dict[str, str]]) -> Dict[str, Any]:
    key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not key:
        raise RuntimeError("Thiếu OPENAI_API_KEY")
    # Biến riêng cho blog: OPENAI_MODEL trong .env máy kyle là model của chatbot (gpt-4o-mini)
    chosen = os.environ.get("BLOG_OPENAI_MODEL", "").strip()
    models = [chosen] if chosen else ([USED_MODEL["m"]] if "m" in USED_MODEL else DEFAULT_MODELS)
    base = (os.environ.get("OPENAI_BASE_URL", "").strip() or "https://api.openai.com/v1").rstrip("/")
    last = ""
    for model in models:
        # Model mới có thể không nhận temperature / response_format: bỏ dần từng thứ rồi thử lại
        # Model gpt-6 không nhận temperature (lỗi 400) nên không gửi; nếu không nhận JSON mode thì bỏ luôn
        for extra in ({"response_format": {"type": "json_object"}}, {}):
            r = requests.post(f"{base}/chat/completions", timeout=300,
                              headers={"Authorization": f"Bearer {key}"},
                              json={"model": model, "messages": messages, **extra})
            if r.status_code < 400:
                USED_MODEL["m"] = model
                usage = r.json().get("usage") or {}
                print(f"Model {model}: {usage.get('prompt_tokens')} token vào, "
                      f"{usage.get('completion_tokens')} token ra", file=sys.stderr)
                return _parse_json(r.json()["choices"][0]["message"]["content"])
            last = f"{model}: {r.status_code} {r.text[:300]}"
            print(f"OpenAI lỗi {last}", file=sys.stderr)
            if r.status_code in (401, 429) and "quota" in r.text.lower():
                raise RuntimeError(f"OpenAI lỗi (hết tiền hoặc key sai) {last}")
            if r.status_code != 400 or "model" in r.text.lower() and "not" in r.text.lower() and "exist" in r.text.lower():
                break  # lỗi không do tham số: thử model kế tiếp
    raise RuntimeError(f"OpenAI lỗi {last}")


def check_post(data: Dict[str, Any], topic: Dict[str, Any], with_images: bool = False) -> List[str]:
    errs: List[str] = []
    title = str(data.get("title", "")).strip()
    desc = str(data.get("description", "")).strip()
    body = str(data.get("body", "")).strip()
    if not 30 <= len(title) <= 62:
        errs.append(f"title dài {len(title)} ký tự, cần 40-60")
    if not 110 <= len(desc) <= 160:
        errs.append(f"description dài {len(desc)} ký tự, cần 120-155")
    words = blog.word_count(body)
    if words < 800:
        errs.append(f"bài chỉ có {words} chữ, cần 900-1400")
    low = (title + " " + desc + " " + body).lower()
    for b in BANNED:
        if b in low:
            errs.append(f'bài có chữ "{b}": không được nhắc sàn TMĐT')
    for m in re.finditer(r"2xl|xxl|3xl", low):
        if "không" not in low[max(0, m.start() - 40):m.start()]:
            errs.append("shop không có size 2XL/XXL, chỉ được nói là không có")
            break
    if body.count("\n## ") + body.startswith("## ") < 4:
        errs.append("cần ít nhất 4 mục ## (H2)")
    if re.search(r"^# ", body, re.M):
        errs.append('không dùng "# " (H1) trong thân bài')
    kw_words = topic["keyword"].lower().split()
    if sum(w in title.lower() for w in kw_words) < max(2, (len(kw_words) + 1) // 2 + 1):
        errs.append(f'tiêu đề phải có từ khoá chính "{topic["keyword"]}"')
    # Giá: mọi số tiền phải nằm trong bảng giá
    for m in re.finditer(r"(\d{1,3}(?:[.,]\d{3})+|\d{2,3})\s*(k\b|đ(?![a-zà-ỹ])|nghìn|ngàn|vnđ|vnd)", low):
        num = int(re.sub(r"[.,]", "", m.group(1)))
        k = num // 1000 if num >= 1000 else num
        if k not in ALLOWED_PRICES_K:
            errs.append(f'số tiền "{m.group(0)}" không có trong bảng giá shop')
    # Link nội bộ phải có thật
    valid = {seo.product_path(p) for p in seo.load_products()} | {"/", "/#size-finder", "/#catalog", "/blog"}
    valid |= {blog.post_path(p) for p in blog.load_posts()}
    links = re.findall(r"\]\(([^)\s]+)\)", body)
    for href in links:
        if href not in valid:
            errs.append(f"link {href} không có trên web (chỉ dùng link được cho)")
    if len([h for h in links if h in valid]) < 2:
        errs.append("cần ít nhất 2 link nội bộ")
    # Mỗi mẫu của bài phải được nhắc kèm link: cuối bài hiện các mẫu này, bot vẽ ảnh từng mẫu (kyle 23/12)
    for p in product_lines(topic.get("products", "")):
        if p["url"] not in links:
            errs.append(f'chưa nhắc mẫu {p["name"]} (mã {p["id"]}) kèm link {p["url"]}')
    if with_images:
        imgs = data.get("images")
        if not isinstance(imgs, list) or len(imgs) < 2 or not all(
                isinstance(i, dict) and str(i.get("scene", "")).strip() and str(i.get("alt", "")).strip() for i in imgs[:3]):
            errs.append('thiếu "images": cần 3 ảnh, mỗi ảnh có "scene" (tiếng Anh) và "alt" (tiếng Việt)')
    return errs


def page_check(tools: Optional[Path], post: Dict[str, Any]) -> List[str]:
    if not tools:
        return []
    page = blog.post_page(post)
    with tempfile.NamedTemporaryFile("w", suffix=".html", delete=False, encoding="utf-8") as f:
        f.write(page)
        path = f.name
    try:
        p = subprocess.run([sys.executable, str(tools / "page_checks.py"), "--file", path,
                            "--base-url", seo.abs_url(blog.post_path(post)), "--json"],
                           capture_output=True, text=True, timeout=120)
        res = json.loads(p.stdout or "{}")
        return [f"{x.get('id')}: {x.get('message', '')[:100]}" for x in res.get("findings", [])
                if x.get("severity") not in ("Info", "Low")]
    except Exception as e:  # noqa: BLE001
        return [f"không chạy được page_checks: {e}"]
    finally:
        os.unlink(path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tools", help="Thư mục scripts của claude-seo (để chấm bài)")
    ap.add_argument("--skip", default="", help="Các slug đang chờ duyệt, cách nhau dấu phẩy")
    ap.add_argument("--slug", help="Viết đúng chủ đề này")
    ap.add_argument("--date", help="Ngày đăng YYYY-MM-DD (mặc định hôm nay giờ VN)")
    ap.add_argument("--out", default="", help="Ghi kết quả JSON ra file này")
    args = ap.parse_args()

    topic = pick_topic([s.strip() for s in args.skip.split(",") if s.strip()], args.slug)
    def emit(result: Dict[str, Any]) -> None:
        print(json.dumps(result, ensure_ascii=False))
        if args.out:
            Path(args.out).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")

    if not topic:
        emit({"ok": False, "reason": "hết chủ đề trong blog_topics.json, cần thêm chủ đề mới"})
        return 2
    prods = product_lines(topic.get("products", ""))
    messages = [{"role": "system", "content": "Bạn là người viết nội dung SEO tiếng Việt cho shop đồ tập gym. Chỉ trả về JSON."},
                {"role": "user", "content": brief(topic, prods)}]
    data: Dict[str, Any] = {}
    errs: List[str] = ["chưa viết"]
    for attempt in range(3):
        data = call_ai(messages)
        errs = check_post(data, topic)
        print(f"Lần {attempt + 1}: {len(errs)} lỗi {errs}", file=sys.stderr)
        if not errs:
            break
        messages += [{"role": "assistant", "content": json.dumps(data, ensure_ascii=False)},
                     {"role": "user", "content": "Sửa các lỗi sau rồi trả lại TOÀN BỘ bài dạng JSON như cũ:\n- " + "\n- ".join(errs)}]
    if errs:
        emit({"ok": False, "slug": topic["slug"], "errors": errs})
        return 1

    day = args.date or datetime.now(VN_TZ).date().isoformat()
    title = str(data["title"]).strip().replace("\n", " ")
    desc = str(data["description"]).strip().replace("\n", " ")
    body = str(data["body"]).strip()
    # Chỉ ghi mẫu bài thật sự nhắc tới (mục "Mẫu nhắc tới trong bài" cuối bài)
    products = ", ".join(blog.mentioned_ids(body, topic.get("products", "")))
    post = {"slug": topic["slug"], "title": title, "description": desc, "date": day,
            "keyword": topic["keyword"], "products": products, "body": body}
    findings = page_check(Path(args.tools).resolve() if args.tools else None, post)
    blog_dir = Path(blog.POSTS_DIR)
    blog_dir.mkdir(parents=True, exist_ok=True)
    md = (f"---\ntitle: {title}\ndescription: {desc}\ndate: {day}\nkeyword: {topic['keyword']}\n"
          f"products: {products}\n---\n\n{body}\n")
    (blog_dir / f"{topic['slug']}.md").write_text(md, encoding="utf-8")
    result = {"ok": True, "slug": topic["slug"], "title": title, "description": desc, "model": USED_MODEL.get("m", ""),
              "words": blog.word_count(body), "path": blog.post_path(post), "seo_findings": findings}
    emit(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
