"""Bài AI viết phải nhắc + gắn link MỖI mẫu của bài (cuối bài hiện các mẫu đó, bot vẽ ảnh từng mẫu)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "seo_auto"))
import write_post as wp  # noqa: E402
from app import seo  # noqa: E402


def _url(pid):
    return seo.product_path(next(p for p in seo.load_products() if p["id"] == pid))


def test_every_listed_product_must_be_linked():
    topic = {"keyword": "cách chọn size áo gym oversize", "products": "B1, R4, R9"}
    body = f"Mở bài [áo B1]({_url('B1')}) và [size](/#size-finder)."
    errs = wp.check_post({"title": "t", "description": "d", "body": body}, topic)
    missing = [e for e in errs if e.startswith("chưa nhắc mẫu")]
    assert len(missing) == 2 and "R4" in missing[0] and "R9" in missing[1]
    body += f" Cùng form: [R4]({_url('R4')}), [R9]({_url('R9')})."
    errs = wp.check_post({"title": "t", "description": "d", "body": body}, topic)
    assert not [e for e in errs if e.startswith("chưa nhắc mẫu")]
    assert "PHẢI nhắc MỖI mẫu" in wp.brief({**topic, "angle": "a"}, wp.product_lines(topic["products"]))
