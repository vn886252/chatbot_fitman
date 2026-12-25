"""SEO cho website FITMAN: trang riêng cho từng mẫu áo, sitemap.xml, robots.txt, JSON-LD.

Mọi đường dẫn tuyệt đối (canonical, Open Graph, sitemap) lấy từ settings.SERVER_BASE_URL,
nên khi có tên miền riêng chỉ cần đổi biến môi trường đó trên Render.
"""
from __future__ import annotations

import html
import json
import os
import re
from typing import Any, Dict, List, Optional

from app.config import settings

CATALOG_PATH = os.path.join(os.path.dirname(__file__), "data", "catalog_individual.json")
MESSENGER_URL = "https://m.me/fitmanvnn"
FANPAGE_URL = "https://facebook.com/fitmanvnn"
BRAND = "FITMAN"
DEFAULT_OG_IMAGE = "/static/products/mau_moi_1.png"
# Khoá IndexNow (Bing, Yandex, Cốc Cốc... dùng để xác nhận web của shop). Không phải mật khẩu:
# web phải công khai file /<khoá>.txt. Phải giống INDEXNOW_KEY trong seo_auto/run_seo.py.
INDEXNOW_KEY = "b7cb2db1f631814d71bf18de15a4c690"

FAQ = [
    ("Chính sách đổi size tại Fitman như thế nào?",
     "Fitman hỗ trợ đổi size miễn phí trong 7 ngày nếu hàng còn nguyên tem mác và chưa qua giặt. "
     "Khách chỉ cần nhắn chiều cao, cân nặng để shop gửi đổi chiếc vừa nhất tận nhà."),
    ("Thời gian giao hàng toàn quốc mất bao lâu?",
     "Đơn được gửi qua chuyển phát nhanh, nhận hàng trong 1-4 ngày tuỳ khu vực. "
     "Có ship COD, được kiểm tra hàng trước khi trả tiền."),
    ("Giá áo gym Fitman bao nhiêu, mua mấy áo thì freeship?",
     "1 áo 150.000đ + 30.000đ ship. 2 áo 300.000đ freeship, 3 áo 400.000đ freeship, "
     "từ áo thứ 4 chỉ thêm 130.000đ mỗi áo."),
    ("Áo gym Fitman làm từ vải gì?",
     "Áo dùng vải cotton 100% định lượng 260GSM, dày dặn, đứng form vai ngực, thoáng mát khi tập."),
    ("Áo thun form CBUM khác gì so với áo thun thông thường?",
     "Áo form CBUM có vai mở rộng tôn cầu vai, nách rộng cho cơ xô thoải mái, tay áo dài ngang khuỷu "
     "và thân áo suông nhẹ che bụng."),
]


def base_url() -> str:
    return (settings.SERVER_BASE_URL or "").rstrip("/")


def abs_url(path: str) -> str:
    if path.startswith("http://") or path.startswith("https://"):
        return path
    return base_url() + (path if path.startswith("/") else "/" + path)


def load_products() -> List[Dict[str, Any]]:
    try:
        with open(CATALOG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def product_slug(p: Dict[str, Any]) -> str:
    dest = str(p.get("dest") or "").strip()
    if dest:
        return os.path.splitext(dest)[0]
    return "ao-gym-fitman-" + str(p.get("id", "")).lower()


def product_path(p: Dict[str, Any]) -> str:
    return f"/san-pham/{product_slug(p)}"


def find_product_by_slug(slug: str) -> Optional[Dict[str, Any]]:
    for p in load_products():
        if product_slug(p) == slug:
            return p
    return None


def _ld(data: Dict[str, Any]) -> str:
    # Chặn "</script>" lọt trong dữ liệu
    text = json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/")
    return f'<script type="application/ld+json">\n{text}\n</script>'


def _offer(p: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "@type": "Offer",
        "url": abs_url(product_path(p)),
        "price": str(int(p.get("price") or 150000)),
        "priceCurrency": "VND",
        "availability": "https://schema.org/InStock",
        "itemCondition": "https://schema.org/NewCondition",
        "seller": {"@type": "Organization", "name": BRAND},
        "shippingDetails": {
            "@type": "OfferShippingDetails",
            "shippingRate": {"@type": "MonetaryAmount", "value": "30000", "currency": "VND"},
            "shippingDestination": {"@type": "DefinedRegion", "addressCountry": "VN"},
            "deliveryTime": {
                "@type": "ShippingDeliveryTime",
                "handlingTime": {"@type": "QuantitativeValue", "minValue": 0, "maxValue": 1, "unitCode": "DAY"},
                "transitTime": {"@type": "QuantitativeValue", "minValue": 1, "maxValue": 4, "unitCode": "DAY"},
            },
        },
        "hasMerchantReturnPolicy": {
            "@type": "MerchantReturnPolicy",
            "applicableCountry": "VN",
            "returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow",
            "merchantReturnDays": 7,
            "returnMethod": "https://schema.org/ReturnByMail",
            "returnFees": "https://schema.org/FreeReturn",
        },
    }


def product_schema(p: Dict[str, Any]) -> Dict[str, Any]:
    data = {
        "@type": "Product",
        "@id": abs_url(product_path(p)) + "#product",
        "name": p.get("name", ""),
        "sku": p.get("id", ""),
        "image": [abs_url(p.get("image", DEFAULT_OG_IMAGE))],
        "description": p.get("desc") or p.get("name", ""),
        "brand": {"@type": "Brand", "name": BRAND},
        "material": p.get("fabric", "Cotton 100% 260GSM"),
        "offers": _offer(p),
    }
    if p.get("color"):
        data["color"] = p["color"]
    return data


def organization_schema() -> Dict[str, Any]:
    return {
        "@type": "ClothingStore",
        "@id": abs_url("/#organization"),
        "name": "FITMAN Sportswear",
        "url": abs_url("/"),
        "logo": abs_url("/static/brand/logo_horizontal_light.png"),
        "image": abs_url(DEFAULT_OG_IMAGE),
        "description": "Áo thun gym oversize form CBUM, cotton 100% 260GSM, bán online, giao toàn quốc, ship COD.",
        "priceRange": "150.000đ - 400.000đ",
        "currenciesAccepted": "VND",
        "paymentAccepted": "Tiền mặt (COD), Chuyển khoản",
        "telephone": "+84794763225",
        "address": {"@type": "PostalAddress", "addressCountry": "VN"},
        "areaServed": {"@type": "Country", "name": "Việt Nam"},
        "sameAs": [FANPAGE_URL],
    }


def home_jsonld() -> str:
    products = load_products()
    graph = [
        organization_schema(),
        {
            "@type": "WebSite",
            "@id": abs_url("/#website"),
            "url": abs_url("/"),
            "name": "FITMAN Sportswear",
            "inLanguage": "vi-VN",
            "publisher": {"@id": abs_url("/#organization")},
        },
        {
            "@type": "ItemList",
            "@id": abs_url("/#catalog"),
            "name": "Áo gym oversize Fitman",
            "numberOfItems": len(products),
            "itemListElement": [
                {"@type": "ListItem", "position": i + 1, "url": abs_url(product_path(p)), "name": p.get("name", "")}
                for i, p in enumerate(products)
            ],
        },
        {
            "@type": "FAQPage",
            "@id": abs_url("/#faq"),
            "mainEntity": [
                {"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}}
                for q, a in FAQ
            ],
        },
    ]
    return _ld({"@context": "https://schema.org", "@graph": graph})


def home_product_links() -> str:
    """Danh sách link tới từng mẫu, có sẵn trong HTML để Google đọc được mà không cần chạy JS."""
    items = "".join(
        f'<li><a href="{html.escape(product_path(p))}">{html.escape(p.get("name", ""))} ({html.escape(str(p.get("id", "")))})</a></li>'
        for p in load_products()
    )
    return f'<ul class="seo-product-links">{items}</ul>'


def home_faq_html() -> str:
    parts = []
    for i, (q, a) in enumerate(FAQ):
        parts.append(
            f'        <div class="faq-item{" active" if i == 0 else ""}">\n'
            f'          <button class="faq-question"><span>{html.escape(q)}</span><span class="faq-icon">+</span></button>\n'
            f'          <div class="faq-answer"><p>{html.escape(a)}</p></div>\n'
            f'        </div>'
        )
    return "\n".join(parts)


def fill_home(page: str) -> str:
    page = page.replace("{{BASE_URL}}", base_url())
    page = page.replace("<!-- SEO_FAQ -->", home_faq_html(), 1)
    page = page.replace("<!-- SEO_JSONLD -->", home_jsonld(), 1)
    page = page.replace("<!-- SEO_PRODUCT_LINKS -->", home_product_links(), 1)
    from app import blog  # import muộn: blog.py dùng lại hàm của file này
    page = page.replace("<!-- SEO_BLOG_LINK -->", blog.home_links_html(), 1)
    return page


def sitemap_xml() -> str:
    rows = [
        f"  <url>\n    <loc>{html.escape(abs_url('/'))}</loc>\n"
        f"    <image:image><image:loc>{html.escape(abs_url(DEFAULT_OG_IMAGE))}</image:loc></image:image>\n  </url>"
    ]
    for p in load_products():
        img = abs_url(p.get("image", DEFAULT_OG_IMAGE))
        rows.append(
            f"  <url>\n    <loc>{html.escape(abs_url(product_path(p)))}</loc>\n"
            f"    <image:image><image:loc>{html.escape(img)}</image:loc></image:image>\n  </url>"
        )
    from app import blog
    rows += blog.sitemap_rows()
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        'xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n'
        + "\n".join(rows)
        + "\n</urlset>\n"
    )


def robots_txt() -> str:
    return (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /admin\n"
        "Disallow: /api/\n"
        "Disallow: /webhook\n"
        "Disallow: /thank-you\n"
        "Disallow: /media/custom/\n"
        f"\nSitemap: {abs_url('/sitemap.xml')}\n"
    )


def _price_table() -> str:
    rows = [("1 áo", "150.000đ + 30.000đ ship"), ("2 áo", "300.000đ, freeship"),
            ("3 áo", "400.000đ, freeship"), ("Từ áo thứ 4", "thêm 130.000đ mỗi áo")]
    return "".join(f"<tr><td>{a}</td><td><strong>{b}</strong></td></tr>" for a, b in rows)


def product_title(p: Dict[str, Any]) -> str:
    """Tiêu đề trang mẫu, gọn dưới 60 ký tự để Google không cắt."""
    name = str(p.get("name", ""))
    code = str(p.get("id", ""))
    short = re.sub(r"^(Áo Thun Gym Oversize Fitman|Quần Đùi Tập Gym Fitman)\s*", "", name).strip()
    short = re.sub(r"\s*\(Mã [^)]*\)\s*$", "", short)
    kind = "Quần Short Gym" if p.get("category") == "quan" else "Áo Gym"
    tail = f" {code} | FITMAN"
    head = short if short.lower().startswith("quần") else f"{kind} {short}"
    if len(head) + len(tail) > 60:
        head = head[: 60 - len(tail) - 1].rstrip(" -,") + "…"
    return head + tail


def product_page(p: Dict[str, Any], pixel_snippet: str = "") -> str:
    e = html.escape
    name = p.get("name", "")
    code = str(p.get("id", ""))
    url = abs_url(product_path(p))
    img = abs_url(p.get("image", DEFAULT_OG_IMAGE))
    is_pants = p.get("category") == "quan"
    kind = "Quần short gym" if is_pants else "Áo thun gym oversize"
    title = product_title(p)
    short_name = title.rsplit(" | ", 1)[0]
    fabric = str(p.get("fabric") or "").strip()
    material = (f"quần short gym vải {fabric.lower()}" if fabric else "quần short tập gym") if is_pants \
        else "cotton 100% 260GSM form oversize"
    desc = (f"{short_name}, {material}. 150k, 2 món 300k freeship, "
            f"ship COD toàn quốc, đổi size 7 ngày.")
    if len(desc) > 158:
        desc = desc[:157].rstrip(" ,.") + "…"

    related = [x for x in load_products() if x.get("category") == p.get("category") and x.get("id") != code][:8]
    related_html = "".join(
        f'<a class="pp-rel" href="{e(product_path(x))}"><img src="{e(x.get("image", ""))}" alt="{e(x.get("name", ""))}" '
        f'loading="lazy" width="300" height="330" /><span>{e(x.get("name", ""))}</span><small>Mã {e(str(x.get("id", "")))}</small></a>'
        for x in related
    )
    breadcrumb = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Trang chủ", "item": abs_url("/")},
            {"@type": "ListItem", "position": 2, "name": p.get("category_name", "Sản phẩm"), "item": abs_url("/#catalog")},
            {"@type": "ListItem", "position": 3, "name": name, "item": url},
        ],
    }
    jsonld = _ld({"@context": "https://schema.org", "@graph": [product_schema(p), breadcrumb]})
    pixel_view = ""
    if pixel_snippet:
        pixel_view = (
            "<script>if(window.fbq){fbq('track','ViewContent',"
            + json.dumps({"content_ids": [code], "content_name": name, "content_type": "product",
                          "value": int(p.get("price") or 150000), "currency": "VND"}, ensure_ascii=False).replace("</", "<\\/")
            + ");}</script>"
        )
    size_note = ("Size quần M, L, XL." if is_pants else
                 "Size áo: S dưới 60kg, M 60-72kg, L 73-81kg, XL 82-105kg. Cao dưới 1m65 hoặc có bụng thì lên 1 size.")
    msg_url = f"{MESSENGER_URL}?ref=web_{code}"
    fit_note = ((f"Vải {e(fabric.lower())}, " if fabric else "") + "thoải mái khi squat, chạy bộ hay tập chân."
                if is_pants else
                "Form áo Fitman là form oversize: vai rộng, nách thoải mái, thân suông che bụng, nên thích mặc ôm "
                "thì giữ đúng size theo cân nặng, thích rộng hơn thì lên 1 size.")

    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{e(title)}</title>
  <meta name="description" content="{e(desc)}" />
  <meta name="robots" content="index, follow, max-image-preview:large" />
  <link rel="canonical" href="{e(url)}" />
  <link rel="icon" type="image/png" href="/static/brand/logo_icon.png" />
  <meta name="theme-color" content="#FF7A1A" />
  <meta property="og:type" content="product" />
  <meta property="og:site_name" content="FITMAN Sportswear" />
  <meta property="og:url" content="{e(url)}" />
  <meta property="og:title" content="{e(title)}" />
  <meta property="og:description" content="{e(desc)}" />
  <meta property="og:image" content="{e(img)}" />
  <meta property="og:locale" content="vi_VN" />
  <meta property="product:price:amount" content="{int(p.get('price') or 150000)}" />
  <meta property="product:price:currency" content="VND" />
  <meta name="twitter:card" content="summary_large_image" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap" />
  <link rel="stylesheet" href="/static/css/style.css?v=3.7" />
  <link rel="preload" as="image" href="{e(p.get('image', ''))}" />
{jsonld}
{pixel_snippet}
</head>
<body class="product-page" data-pid="{e(code)}">
  <header class="pp-header">
    <div class="container pp-header-inner">
      <a href="/" class="pp-logo"><img src="/static/brand/logo_icon.png" alt="FITMAN" width="34" height="34" /><span>FITMAN</span></a>
      <a href="/#catalog" class="pp-back">Xem tất cả mẫu</a>
    </div>
  </header>
  <main class="container pp-main">
    <nav class="pp-crumbs" aria-label="breadcrumb"><a href="/">Trang chủ</a> / <a href="/#catalog">{e(p.get('category_name', 'Sản phẩm'))}</a> / <span>Mã {e(code)}</span></nav>
    <article class="pp-grid">
      <div class="pp-media"><img src="{e(p.get('image', ''))}" alt="{e(name)} - mã {e(code)}" width="600" height="660" fetchpriority="high" /></div>
      <div class="pp-info">
        <span class="pp-code">Mã {e(code)}{(' • ' + e(p['color'])) if p.get('color') else ''}</span>
        <h1>{e(name)}</h1>
        <p class="pp-price"><strong>150.000đ</strong> / {'cái' if not is_pants else 'quần'} <span>• 2 món 300k freeship</span></p>
        <p class="pp-desc">{e(p.get('desc', ''))}</p>
        <ul class="pp-facts">
          <li><strong>Chất liệu:</strong> {e(p.get('fabric', 'Cotton 100% 260GSM'))}</li>
          <li><strong>Form:</strong> oversize chuẩn form thể hình</li>
          <li><strong>Size:</strong> {e(size_note)}</li>
          <li><strong>Giao hàng:</strong> toàn quốc 1-4 ngày, ship COD, được kiểm tra hàng</li>
          <li><strong>Đổi size:</strong> miễn phí trong 7 ngày</li>
        </ul>
        <div class="pp-actions">
          <a class="btn btn-primary" href="/?add={e(code)}#catalog">Chọn mua mẫu này</a>
          <a class="btn btn-outline" href="{e(msg_url)}" target="_blank" rel="noopener">Nhắn Messenger tư vấn size</a>
        </div>
        <table class="pp-prices"><caption>Bảng giá combo (áo và quần tính chung)</caption><tbody>{_price_table()}</tbody></table>
      </div>
    </article>
    <section class="pp-guide">
      <h2>Chọn size và mua {e(kind.lower())} {e(code)} thế nào?</h2>
      <p>{e(size_note)} {fit_note} Chưa chắc size thì nhắn chiều cao, cân nặng qua Messenger, shop tư vấn ngay.</p>
      <p>Giá lẻ 150.000đ, cộng 30.000đ phí ship khi mua 1 món. Mua 2 món bất kỳ (áo và quần tính chung) là 300.000đ freeship, 3 món 400.000đ, từ món thứ 4 chỉ thêm 130.000đ mỗi món. Shop giao toàn quốc trong 1-4 ngày, nhận hàng được kiểm tra rồi mới trả tiền (COD), mặc không vừa được đổi size miễn phí trong 7 ngày.</p>
      <p>Để {"quần" if is_pants else "áo"} giữ form và hình in lâu: lộn trái khi giặt, giặt nước thường hoặc nước lạnh, không ngâm thuốc tẩy, phơi trong bóng râm và không ủi trực tiếp lên hình in.</p>
    </section>
    {('<section class="pp-related"><h2>Mẫu cùng dòng</h2><div class="pp-rel-grid">' + related_html + '</div></section>') if related_html else ''}
  </main>
  <footer class="pp-footer"><div class="container">© 2026 FITMAN Sportswear • <a href="{FANPAGE_URL}" rel="noopener" target="_blank">Fanpage Facebook</a> • Hotline/Zalo 0794 763 225</div></footer>
{pixel_view}
<script src="/static/js/journey.js?v=1" defer></script>
</body>
</html>
"""
