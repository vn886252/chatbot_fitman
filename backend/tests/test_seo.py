"""SEO website: JSON-LD hợp lệ, trang riêng từng mẫu, sitemap, robots."""
import json
import re
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient

from app import seo
from app.config import settings
from app.main import app

client = TestClient(app)


def _jsonld(html: str):
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert blocks, "không có JSON-LD"
    return [json.loads(b) for b in blocks]


def test_home_has_valid_jsonld_and_absolute_urls(monkeypatch):
    monkeypatch.setattr(settings, "SERVER_BASE_URL", "https://shop.example.vn/")
    html = client.get("/").text
    assert "{{BASE_URL}}" not in html and "<!-- SEO_" not in html
    assert '<link rel="canonical" href="https://shop.example.vn/" />' in html
    graph = _jsonld(html)[0]["@graph"]
    types = {g["@type"] for g in graph}
    assert {"ClothingStore", "WebSite", "ItemList", "FAQPage"} <= types
    items = next(g for g in graph if g["@type"] == "ItemList")["itemListElement"]
    assert len(items) == len(seo.load_products())
    assert items[0]["url"].startswith("https://shop.example.vn/san-pham/")
    # Câu hỏi trong schema phải hiện trên trang
    faq = next(g for g in graph if g["@type"] == "FAQPage")
    for q in faq["mainEntity"]:
        assert q["name"] in html
    # Link sản phẩm có sẵn trong HTML (không cần JS)
    assert html.count('href="/san-pham/') >= len(seo.load_products())
    assert len(re.findall(r"<title>", html)) == 1


def test_every_product_page_is_indexable_with_product_schema():
    for p in seo.load_products():
        r = client.get(seo.product_path(p))
        assert r.status_code == 200, p["id"]
        html = r.text
        assert html.count("<h1>") == 1
        assert f'<link rel="canonical" href="{seo.abs_url(seo.product_path(p))}" />' in html
        prod = next(g for g in _jsonld(html)[0]["@graph"] if g["@type"] == "Product")
        assert prod["sku"] == p["id"]
        assert prod["offers"]["price"] == "150000" and prod["offers"]["priceCurrency"] == "VND"
        assert f"/?add={p['id']}" in html


def test_unknown_product_is_404_noindex():
    r = client.get("/san-pham/khong-co-mau-nay")
    assert r.status_code == 404 and "noindex" in r.text


def test_sitemap_lists_home_and_all_products():
    r = client.get("/sitemap.xml")
    assert r.status_code == 200 and "xml" in r.headers["content-type"]
    root = ET.fromstring(r.content)
    locs = [e.text for e in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    from app import blog
    assert len(locs) == len(seo.load_products()) + 1 + len(blog.sitemap_rows())
    assert len(set(locs)) == len(locs)


def test_robots_points_to_sitemap_and_hides_private_pages():
    txt = client.get("/robots.txt").text
    assert "Sitemap: " + seo.abs_url("/sitemap.xml") in txt
    for path in ("/admin", "/api/", "/thank-you"):
        assert f"Disallow: {path}" in txt
    assert "noindex" in client.get("/thank-you.html").text


def test_products_api_includes_product_url():
    data = client.get("/api/products").json()
    assert all(p["url"].startswith("/san-pham/") for p in data["products"])


def test_product_title_and_description_fit_google_limits():
    import html as _html
    for p in seo.load_products():
        page = client.get(seo.product_path(p)).text
        title = _html.unescape(re.search(r"<title>(.*?)</title>", page).group(1))
        desc = _html.unescape(re.search(r'<meta name="description" content="([^"]*)"', page).group(1))
        assert len(title) <= 60, title
        assert len(desc) <= 160, desc
        assert str(p.get("id")) in title


def test_indexnow_key_file_served():
    r = client.get(f"/{seo.INDEXNOW_KEY}.txt")
    assert r.status_code == 200
    assert r.text.strip() == seo.INDEXNOW_KEY
