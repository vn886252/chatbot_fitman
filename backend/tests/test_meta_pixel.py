"""Meta Pixel trên website: chỉ gắn khi có META_PIXEL_ID hợp lệ."""
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

client = TestClient(app)


def test_no_pixel_when_id_missing(monkeypatch):
    monkeypatch.setattr(settings, "META_PIXEL_ID", "")
    html = client.get("/").text
    assert "fbevents.js" not in html
    assert "<!-- META_PIXEL -->" not in html


def test_pixel_injected_on_home_and_thank_you(monkeypatch):
    monkeypatch.setattr(settings, "META_PIXEL_ID", "123456789012345")
    for path in ("/", "/thank-you.html"):
        html = client.get(path).text
        assert html.count("fbq('init', '123456789012345')") == 1
        assert "fbq('track', 'PageView')" in html
        assert html.index("fbevents.js") < html.index("</head>")


def test_invalid_pixel_id_is_ignored(monkeypatch):
    monkeypatch.setattr(settings, "META_PIXEL_ID", "12');alert(1);//")
    assert "fbevents.js" not in client.get("/").text
