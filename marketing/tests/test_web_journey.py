"""Bot trên máy shop kéo hành trình khách từ web về, báo phễu (kyle 25/12).

Chạy:  cd marketing && python -m pytest tests -q
"""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import web_journey as wj  # noqa: E402


class FakeResp:
    def __init__(self, status, data):
        self.status_code = status
        self._data = data

    def json(self):
        return self._data


class FakeWeb:
    """Giả web: trả sự kiện theo since/limit giống /api/track/export."""

    def __init__(self, events, status=200):
        self.events = events
        self.status = status
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        if self.status != 200:
            return FakeResp(self.status, {"detail": "x"})
        since, limit = int(params["since"]), int(params["limit"])
        evs = [e for e in self.events if e["st"] > since]
        page = evs[:limit]
        return FakeResp(200, {"events": page, "next": page[-1]["st"] if page else since,
                              "more": len(evs) > limit, "server_ms": 1})


@pytest.fixture(autouse=True)
def tmp_files(tmp_path, monkeypatch):
    monkeypatch.setattr(wj, "EVENTS_PATH", tmp_path / "web_events.jsonl")
    monkeypatch.setattr(wj, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(wj, "SECRET_PATH", tmp_path / "secret.json")
    monkeypatch.delenv("ADMIN_PASSWORD", raising=False)
    yield


def _ev(i, name="page_view", sid="ses-aaaaaa", **kw):
    return {"id": f"e-{i:06d}", "ev": name, "st": 1766700000000 + i, "vid": "vis-aaaaaa", "sid": sid,
            "src": {}, "ref": "", "dev": "m", "landing": "/", **kw}


def test_pull_needs_password():
    with pytest.raises(wj.PullError, match="web_matkhau"):
        wj.pull(FakeWeb([]))


def test_pull_pages_dedups_and_resumes():
    wj.save_password("mk")
    web = FakeWeb([_ev(i) for i in range(7)])
    orig = wj.requests
    assert wj.pull(web) == 7
    assert web.calls[0][2]["X-Admin-Password"] == "mk"
    assert wj.load_state()["since"] == 1766700000006
    # lần sau chỉ hỏi từ mốc cũ, không ghi trùng
    web.events.append(_ev(7))
    assert wj.pull(web) == 1
    assert web.calls[-1][1]["since"] == 1766700000006
    ids = [e["id"] for e in wj.load_events()]
    assert len(ids) == len(set(ids)) == 8
    assert wj.requests is orig


def test_pull_errors_are_explained():
    wj.save_password("mk")
    with pytest.raises(wj.PullError, match="Sai mật khẩu"):
        wj.pull(FakeWeb([], status=401))
    with pytest.raises(wj.PullError, match="chưa đặt ADMIN_PASSWORD"):
        wj.pull(FakeWeb([], status=403))


def test_report_uses_local_events_and_gives_advice(monkeypatch):
    import time
    now = int(time.time() * 1000)
    evs = []
    for k in range(40):
        sid = f"ses-{k:06d}"
        evs.append({**_ev(k * 10, sid=sid), "st": now - 60000 + k})
        if k < 10:
            evs.append({**_ev(k * 10 + 1, "product_view", sid=sid, pid="CBUM_09"), "st": now - 50000 + k})
    with open(wj.EVENTS_PATH, "w", encoding="utf-8") as f:
        for e in evs:
            f.write(json.dumps(e) + "\n")
    txt = wj.build_report(1)
    assert "40 lượt vào" in txt and "CBUM_09" in txt and "Gợi ý" in txt
    assert "vào rồi đi ngay" in txt  # 30/40 khách chỉ xem 1 trang rồi đi
    assert "Shopee" not in txt and "TikTok" not in txt


def test_few_sessions_no_conclusion():
    s = wj.report.summary([_ev(1)], days=36500)
    assert "cần khoảng 30 lượt" in wj.advice(s)[0]
