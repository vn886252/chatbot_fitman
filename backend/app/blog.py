"""Blog SEO của FITMAN: bài viết lưu thành file Markdown trong app/content/blog/.

Mỗi file có phần đầu dạng:
    ---
    title: Cách chọn size áo gym oversize theo chiều cao cân nặng
    description: Mô tả 120-160 ký tự hiện trên Google.
    date: 2026-12-21
    keyword: cách chọn size áo gym oversize
    products: B1, R4, SHORT_Q1
    ---
rồi tới nội dung. Tên file (bỏ .md) là địa chỉ bài: /blog/<tên-file>.

Nội dung chỉ dùng một phần nhỏ Markdown (## / ### tiêu đề, đoạn văn, gạch đầu dòng "- ",
danh sách số "1. ", **đậm**, [chữ](/đường-dẫn)). Mọi chữ đều được escape, link chỉ nhận
đường dẫn nội bộ "/" hoặc https, nên bài AI viết không chèn được mã lạ vào web.
"""
from __future__ import annotations

import html
import os
import re
from datetime import date
from typing import Any, Dict, List, Optional

from app import seo

POSTS_DIR = os.path.join(os.path.dirname(__file__), "content", "blog")
# Ảnh bài viết (ComfyUI tạo trên máy kyle) nằm ở static/blog/, luôn cắt sẵn 1200x1500 (4:5)
BLOG_IMG_PREFIX = "/static/blog/"
BLOG_IMG_W, BLOG_IMG_H = 1200, 1500
IMG_LINE_RE = re.compile(r"^!\[([^\]]*)\]\((/static/blog/[A-Za-z0-9._-]+\.(?:jpg|jpeg|png|webp))\)$")
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


def _parse(text: str) -> Optional[Dict[str, Any]]:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)$", text, re.S)
    if not m:
        return None
    meta: Dict[str, Any] = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip().lower()] = v.strip()
    meta["body"] = m.group(2).strip()
    return meta


def load_posts(include_future: bool = False) -> List[Dict[str, Any]]:
    """Các bài đã đăng, mới nhất trước. Bài có ngày ở tương lai chưa hiện."""
    posts: List[Dict[str, Any]] = []
    if not os.path.isdir(POSTS_DIR):
        return posts
    today = date.today().isoformat()
    for fn in os.listdir(POSTS_DIR):
        slug = fn[:-3]
        if not fn.endswith(".md") or not SLUG_RE.match(slug):
            continue
        try:
            with open(os.path.join(POSTS_DIR, fn), "r", encoding="utf-8") as f:
                post = _parse(f.read())
        except OSError:
            continue
        if not post or not post.get("title") or not post.get("body"):
            continue
        post["slug"] = slug
        post["date"] = str(post.get("date") or today)[:10]
        if post["date"] > today and not include_future:
            continue
        posts.append(post)
    posts.sort(key=lambda p: (p["date"], p["slug"]), reverse=True)
    return posts


def find_post(slug: str) -> Optional[Dict[str, Any]]:
    return next((p for p in load_posts() if p["slug"] == slug), None)


def post_path(post: Dict[str, Any]) -> str:
    return f"/blog/{post['slug']}"


# ---------- Markdown rút gọn ----------

def _safe_href(url: str) -> Optional[str]:
    url = url.strip()
    if url.startswith("/") and not url.startswith("//"):
        return url
    if url.startswith("https://"):
        return url
    return None


def _inline(text: str) -> str:
    out = html.escape(text, quote=True)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)

    def link(m: "re.Match[str]") -> str:
        href = _safe_href(html.unescape(m.group(2)))
        if not href:
            return m.group(1)
        ext = "" if href.startswith("/") else ' target="_blank" rel="noopener"'
        return f'<a href="{html.escape(href, quote=True)}"{ext}>{m.group(1)}</a>'

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, out)


def md_to_html(md: str) -> str:
    blocks: List[str] = []
    para: List[str] = []
    items: List[str] = []
    list_tag = ""

    def flush_para() -> None:
        if para:
            blocks.append("<p>" + _inline(" ".join(para)) + "</p>")
            para.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if items:
            blocks.append(f"<{list_tag}>" + "".join(f"<li>{_inline(i)}</li>" for i in items) + f"</{list_tag}>")
            items.clear()
        list_tag = ""

    for raw in md.splitlines():
        line = raw.strip()
        if not line:
            flush_para()
            flush_list()
            continue
        img = IMG_LINE_RE.match(line)
        if img:
            flush_para()
            flush_list()
            alt = html.escape(img.group(1), quote=True)
            blocks.append(f'<figure class="blog-figure"><img src="{img.group(2)}" alt="{alt}" loading="lazy" '
                          f'width="{BLOG_IMG_W}" height="{BLOG_IMG_H}" />'
                          + (f"<figcaption>{alt}</figcaption>" if alt else "") + "</figure>")
            continue
        h = re.match(r"^(#{2,3})\s+(.*)$", line)
        ul = re.match(r"^[-*]\s+(.*)$", line)
        ol = re.match(r"^\d+[.)]\s+(.*)$", line)
        if h:
            flush_para()
            flush_list()
            lvl = len(h.group(1))
            blocks.append(f"<h{lvl}>{_inline(h.group(2))}</h{lvl}>")
        elif ul or ol:
            flush_para()
            tag = "ul" if ul else "ol"
            if list_tag and list_tag != tag:
                flush_list()
            list_tag = tag
            items.append((ul or ol).group(1))
        elif line.startswith("#"):
            # "# " (H1) không dùng trong thân bài: trang đã có H1 là tiêu đề
            flush_para()
            flush_list()
            blocks.append("<h2>" + _inline(line.lstrip("#").strip()) + "</h2>")
        else:
            flush_list()
            para.append(line)
    flush_para()
    flush_list()
    return "\n".join(blocks)


def word_count(md: str) -> int:
    md = re.sub(r"^!\[[^\]]*\]\([^)]*\)$", "", md, flags=re.M)
    return len(re.findall(r"\w+", re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", md)))


# ---------- Trang ----------

def mentioned_ids(body: str, ids: str = "") -> List[str]:
    """Mã sản phẩm bài THẬT SỰ nhắc tới: có link /san-pham/... trong bài hoặc ghi mã (B1, CBUM_01).

    Danh sách "products:" ở đầu bài chỉ là mẫu AI được phép nhắc; mẫu nào bài không nhắc thì không hiện
    ở mục "Mẫu nhắc tới trong bài" (kyle 23/12: bài chỉ nói B1 mà cuối bài hiện cả R4, R9)."""
    products = seo.load_products()
    by_id = {str(p.get("id", "")).upper(): p for p in products}
    by_path = {seo.product_path(p): str(p.get("id", "")).upper() for p in products}
    links = re.findall(r"\]\((/san-pham/[^)\s#?]+)", body)
    want = [x.strip().upper() for x in str(ids or "").split(",") if x.strip()]
    want += [by_path[h] for h in links if h in by_path]
    out: List[str] = []
    for i in want:
        p = by_id.get(i)
        if not p or i in out:
            continue
        code = re.escape(i).replace("_", "[_ ]?")
        if seo.product_path(p) in links or re.search(rf"(?<![A-Za-z0-9]){code}(?![A-Za-z0-9])", body, re.I):
            out.append(i)
    return out


def _products_for(post: Dict[str, Any]) -> List[Dict[str, Any]]:
    by_id = {str(p.get("id", "")).upper(): p for p in seo.load_products()}
    return [by_id[i] for i in mentioned_ids(str(post.get("body", "")), str(post.get("products", "")))][:4]


def _head(title: str, desc: str, url: str, image: str, og_type: str, jsonld: str, pixel: str, robots: str) -> str:
    e = html.escape
    return f"""<!DOCTYPE html>
<html lang="vi">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{e(title)}</title>
  <meta name="description" content="{e(desc)}" />
  <meta name="robots" content="{robots}" />
  <link rel="canonical" href="{e(url)}" />
  <link rel="icon" type="image/png" href="/static/brand/logo_icon.png" />
  <meta name="theme-color" content="#FF7A1A" />
  <meta property="og:type" content="{og_type}" />
  <meta property="og:site_name" content="FITMAN Sportswear" />
  <meta property="og:url" content="{e(url)}" />
  <meta property="og:title" content="{e(title)}" />
  <meta property="og:description" content="{e(desc)}" />
  <meta property="og:image" content="{e(image)}" />
  <meta property="og:locale" content="vi_VN" />
  <meta name="twitter:card" content="summary_large_image" />
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap" />
  <link rel="stylesheet" href="/static/css/style.css?v=3.7" />
{jsonld}
{pixel}
</head>
<body class="product-page blog-page">
  <header class="pp-header">
    <div class="container pp-header-inner">
      <a href="/" class="pp-logo"><img src="/static/brand/logo_icon.png" alt="FITMAN" width="34" height="34" /><span>FITMAN</span></a>
      <a href="/#catalog" class="pp-back">Xem tất cả mẫu</a>
    </div>
  </header>
"""


def _footer() -> str:
    return (f'  <footer class="pp-footer"><div class="container">© 2026 FITMAN Sportswear • <a href="/blog">Blog</a> • '
            f'<a href="{seo.FANPAGE_URL}" rel="noopener" target="_blank">Fanpage Facebook</a> • Hotline/Zalo 0794 763 225'
            f"</div></footer>\n<script src=\"/static/js/journey.js?v=1\" defer></script>\n</body>\n</html>\n")


def _fmt_date(d: str) -> str:
    try:
        y, m, dd = d.split("-")
        return f"{dd}/{m}/{y}"
    except ValueError:
        return d


def post_title_tag(post: Dict[str, Any]) -> str:
    t = post["title"].strip()
    suffix = " | FITMAN"
    if len(t) + len(suffix) <= 60:
        return t + suffix
    return t if len(t) <= 60 else t[:59].rstrip(" ,.-:") + "…"


def post_page(post: Dict[str, Any], pixel_snippet: str = "") -> str:
    e = html.escape
    url = seo.abs_url(post_path(post))
    desc = str(post.get("description") or "")[:160]
    prods = _products_for(post)
    image = seo.abs_url(post.get("image") or (prods[0].get("image") if prods else seo.DEFAULT_OG_IMAGE))
    article = {
        "@type": "BlogPosting",
        "headline": post["title"][:110],
        "description": desc,
        "datePublished": post["date"],
        "dateModified": post.get("updated") or post["date"],
        "inLanguage": "vi-VN",
        "mainEntityOfPage": url,
        "image": image,
        "author": {"@type": "Organization", "name": "FITMAN Sportswear", "url": seo.abs_url("/")},
        "publisher": {"@type": "Organization", "name": "FITMAN Sportswear",
                      "logo": {"@type": "ImageObject", "url": seo.abs_url("/static/brand/logo_icon.png")}},
    }
    crumbs = {
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": 1, "name": "Trang chủ", "item": seo.abs_url("/")},
            {"@type": "ListItem", "position": 2, "name": "Blog", "item": seo.abs_url("/blog")},
            {"@type": "ListItem", "position": 3, "name": post["title"], "item": url},
        ],
    }
    jsonld = seo._ld({"@context": "https://schema.org", "@graph": [article, crumbs]})
    cards = "".join(
        f'<a class="pp-rel" href="{e(seo.product_path(p))}"><img src="{e(p.get("image", ""))}" alt="{e(p.get("name", ""))}" '
        f'loading="lazy" width="300" height="330" /><span>{e(p.get("name", ""))}</span><small>Mã {e(str(p.get("id", "")))}</small></a>'
        for p in prods
    )
    hero_src = post.get("image") or (prods[0].get("image") if prods else "")
    own = str(hero_src).startswith(BLOG_IMG_PREFIX)
    w, h = (BLOG_IMG_W, BLOG_IMG_H) if own else (600, 660)
    hero = (f'<img class="blog-hero{" blog-hero-own" if own else ""}" src="{e(hero_src)}" '
            f'alt="{e(post.get("image_alt") or post["title"])}" width="{w}" height="{h}" fetchpriority="high" />'
            if hero_src else "")
    others = [p for p in load_posts() if p["slug"] != post["slug"]][:3]
    more = "".join(f'<li><a href="{e(post_path(p))}">{e(p["title"])}</a></li>' for p in others)
    return (
        _head(post_title_tag(post), desc, url, image, "article", jsonld, pixel_snippet, "index, follow, max-image-preview:large")
        + f"""  <main class="container pp-main">
    <nav class="pp-crumbs" aria-label="breadcrumb"><a href="/">Trang chủ</a> / <a href="/blog">Blog</a> / <span>{e(post["title"])}</span></nav>
    <article class="blog-article">
      <h1>{e(post["title"])}</h1>
      <p class="blog-meta">FITMAN • {e(_fmt_date(post["date"]))}</p>
      {hero}
      <div class="blog-body">
{md_to_html(post["body"])}
      </div>
      <div class="pp-actions blog-cta">
        <a class="btn btn-primary" href="/#catalog">Xem hơn 50 mẫu áo gym</a>
        <a class="btn btn-outline" href="{e(seo.MESSENGER_URL)}?ref=blog_{e(post['slug'][:40])}" target="_blank" rel="noopener">Nhắn Messenger tư vấn size</a>
      </div>
    </article>
    {('<section class="pp-related"><h2>Mẫu nhắc tới trong bài</h2><div class="pp-rel-grid">' + cards + '</div></section>') if cards else ''}
    {('<section class="blog-more"><h2>Bài viết khác</h2><ul>' + more + '</ul></section>') if more else ''}
  </main>
"""
        + _footer()
    )


def index_page(pixel_snippet: str = "") -> str:
    e = html.escape
    posts = load_posts()
    url = seo.abs_url("/blog")
    title = "Blog kiến thức tập gym và chọn đồ tập | FITMAN"
    desc = "Kinh nghiệm chọn size áo gym oversize, phối đồ tập, giặt giữ form áo và mẹo tập luyện từ FITMAN Sportswear."
    items = "".join(
        f'<li class="blog-item"><a href="{e(post_path(p))}"><h2>{e(p["title"])}</h2></a>'
        f'<p>{e(str(p.get("description", "")))}</p><small>{e(_fmt_date(p["date"]))}</small></li>'
        for p in posts
    )
    jsonld = seo._ld({"@context": "https://schema.org", "@type": "Blog", "name": "Blog FITMAN", "url": url,
                      "blogPost": [{"@type": "BlogPosting", "headline": p["title"][:110], "url": seo.abs_url(post_path(p)),
                                    "datePublished": p["date"]} for p in posts[:20]]})
    robots = "index, follow" if posts else "noindex, follow"
    return (
        _head(title, desc, url, seo.abs_url(seo.DEFAULT_OG_IMAGE), "website", jsonld, pixel_snippet, robots)
        + f"""  <main class="container pp-main">
    <nav class="pp-crumbs" aria-label="breadcrumb"><a href="/">Trang chủ</a> / <span>Blog</span></nav>
    <h1 class="blog-title">Blog FITMAN: kiến thức tập gym và chọn đồ tập</h1>
    {('<ul class="blog-list">' + items + '</ul>') if items else '<p>Bài viết đầu tiên sắp lên, anh em quay lại sau nhé.</p>'}
  </main>
"""
        + _footer()
    )


def sitemap_rows() -> List[str]:
    posts = load_posts()
    if not posts:
        return []
    rows = [f"  <url>\n    <loc>{html.escape(seo.abs_url('/blog'))}</loc>\n    <lastmod>{posts[0]['date']}</lastmod>\n  </url>"]
    for p in posts:
        rows.append(f"  <url>\n    <loc>{html.escape(seo.abs_url(post_path(p)))}</loc>\n"
                    f"    <lastmod>{p.get('updated') or p['date']}</lastmod>\n  </url>")
    return rows


def home_links_html() -> str:
    """Link blog ở chân trang chủ (chỉ khi đã có bài)."""
    posts = load_posts()
    if not posts:
        return ""
    return '<li><a href="/blog">Blog kiến thức gym</a></li>'
