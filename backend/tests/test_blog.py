"""Blog SEO: Markdown an toàn, bài tương lai chưa hiện, trang + sitemap."""
import json
import re

from fastapi.testclient import TestClient

from app import blog
from app.main import app

client = TestClient(app)

POST = """---
title: Cách chọn size áo gym oversize chuẩn theo cân nặng
description: Hướng dẫn chọn size áo gym oversize theo cân nặng và chiều cao.
date: 2026-01-02
products: B1, KHONG_CO
---

Mở bài có **đậm** và [link size](/#size-finder).

## Mục một
- ý 1
- ý 2

<script>alert(1)</script> [xấu](javascript:alert(1)) [ngoài](//evil.com)
"""


def _setup(tmp_path, monkeypatch, extra=None):
    d = tmp_path / "blog"
    d.mkdir()
    (d / "cach-chon-size.md").write_text(POST, encoding="utf-8")
    for name, text in (extra or {}).items():
        (d / name).write_text(text, encoding="utf-8")
    monkeypatch.setattr(blog, "POSTS_DIR", str(d))


def test_markdown_is_escaped_and_links_are_safe():
    out = blog.md_to_html("<script>x</script> [a](javascript:alert(1)) [b](//evil.com) [c](/san-pham/x) **d**")
    assert "<script>" not in out and "&lt;script&gt;" in out
    assert "javascript:" not in out and "evil.com" not in out
    assert '<a href="/san-pham/x">c</a>' in out and "<strong>d</strong>" in out


def test_post_page_and_index(tmp_path, monkeypatch):
    future = POST.replace("date: 2026-01-02", "date: 2999-01-01")
    _setup(tmp_path, monkeypatch, {"bai-tuong-lai.md": future, "Sai_Ten.md": POST})
    r = client.get("/blog/cach-chon-size")
    assert r.status_code == 200
    html = r.text
    assert len(re.findall(r"<h1", html)) == 1 and "<h2>Mục một</h2>" in html
    assert "<script>alert" not in html and "javascript:" not in html
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
    assert {g["@type"] for g in ld["@graph"]} == {"BlogPosting", "BreadcrumbList"}
    assert "/san-pham/" in html  # thẻ sản phẩm B1
    assert client.get("/blog/bai-tuong-lai").status_code == 404
    assert client.get("/blog/khong-co").status_code == 404
    idx = client.get("/blog").text
    assert "cach-chon-size" in idx and "bai-tuong-lai" not in idx and "noindex" not in idx
    sm = client.get("/sitemap.xml").text
    assert "/blog/cach-chon-size</loc>" in sm and "bai-tuong-lai" not in sm
    assert 'href="/blog"' in client.get("/").text


def test_empty_blog_is_noindex_and_hidden(tmp_path, monkeypatch):
    monkeypatch.setattr(blog, "POSTS_DIR", str(tmp_path / "none"))
    assert "noindex" in client.get("/blog").text
    assert "/blog" not in client.get("/sitemap.xml").text
    assert 'href="/blog"' not in client.get("/").text


def test_blog_images_only_local_and_sized():
    out = blog.md_to_html("![Anh em tập ngực](/static/blog/bai-1.jpg)\n\n![x](https://evil.com/a.jpg)\n\n![y](/static/blog/../x.jpg)")
    assert '<img src="/static/blog/bai-1.jpg" alt="Anh em tập ngực" loading="lazy" width="1200" height="1500"' in out
    assert "evil.com" not in out.split("<p>")[0] and "<img src=\"https" not in out
    assert out.count("<img") == 1
    assert blog.word_count("![a b c](/static/blog/x.jpg)\nmột hai") == 2
