import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from s2v import config, web


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WORK_ROOT", tmp_path)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}", tmp_path
    srv.shutdown()


def req(url, data=None, headers=None, method=None):
    r = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def test_upload_page_and_download(server, decks):
    base, work = server
    assert req(base + "/")[0] == 200
    code, body, _ = req(base + "/upload", decks["pdf"].read_bytes(), {"X-Filename": "My%20Lecture.pdf"}, "POST")
    deck = json.loads(body)["deck"]
    assert code == 200 and (work / deck / "state.json").exists()
    page = req(f"{base}/deck/{deck}")[1].decode()
    assert deck in page and "Run / continue" in page and "Download" not in page
    # a finished video is playable (Range) and downloadable
    (work / deck / "final").mkdir()
    (work / deck / "final" / "video.mp4").write_bytes(bytes(range(256)) * 10)
    code, body, h = req(f"{base}/deck/{deck}/file/video.mp4", headers={"Range": "bytes=10-19"})
    assert code == 206 and body == bytes(range(10, 20)) and h["Content-Range"] == "bytes 10-19/2560"
    code, body, h = req(f"{base}/deck/{deck}/file/video.mp4?download=1")
    assert code == 200 and len(body) == 2560 and "attachment" in h["Content-Disposition"]
    assert "Download video.mp4" in req(f"{base}/deck/{deck}")[1].decode()


def test_rejects_bad_input(server):
    base, _ = server
    assert req(base + "/upload", b"x", {"X-Filename": "evil.exe"}, "POST")[0] == 400
    assert req(base + "/upload", b"", {"X-Filename": "a.pdf"}, "POST")[0] == 413
    assert req(base + "/deck/..%2f..%2fetc/file/video.mp4")[0] == 404
    assert req(base + "/deck/nope/file/secret.txt")[0] == 404
    assert req(base + "/", headers={"Host": "evil.example"})[0] == 403


def test_retry_needs_operator_unit(server, decks):
    base, work = server
    deck = json.loads(req(base + "/upload", decks["pdf"].read_bytes(), {"X-Filename": "r.pdf"}, "POST")[1])["deck"]
    st = json.loads((work / deck / "state.json").read_text())
    st["units"]["script/sec01"] = {"status": "needs_operator", "note": "validator blocked", "attempt": 1, "tier": "opus"}
    (work / deck / "state.json").write_text(json.dumps(st))
    page = req(f"{base}/deck/{deck}")[1].decode()
    assert "Waiting for you" in page and "validator blocked" in page
    req(f"{base}/deck/{deck}/retry", b"unit=script%2Fsec01", {"Content-Type": "application/x-www-form-urlencoded"}, "POST")
    u = json.loads((work / deck / "state.json").read_text())["units"]["script/sec01"]
    assert u["status"] == "pending" and u["attempt"] == 0 and u["tier"] is None
    assert "Waiting for you" not in req(f"{base}/deck/{deck}")[1].decode()



def test_gate_pages_revise_budget_and_lock(server, decks, monkeypatch):
    import os
    base, work = server
    deck = json.loads(req(base + "/upload", decks["pdf"].read_bytes(), {"X-Filename": "g.pdf"}, "POST")[1])["deck"]
    d = work / deck
    form = {"Content-Type": "application/x-www-form-urlencoded"}
    # Gate 1: approve or revise with notes
    (d / "gate1.md").write_text("GATE 1: plan for g")
    page = req(f"{base}/deck/{deck}")[1].decode()
    assert "Approve plan" in page and "Revise plan" in page
    calls = []
    monkeypatch.setattr(web, "run_job", lambda deck, d, **kw: calls.append(kw) or True)
    req(f"{base}/deck/{deck}/revise", b"notes=merge+scenes+4+and+5", form, "POST")
    assert calls == [{"revise_notes": "merge scenes 4 and 5"}]
    # Gate 2: contact sheet and review shown
    st = json.loads((d / "state.json").read_text())
    st["gates"]["gate1"]["approved"] = "2026-12-01T00:00:00Z"
    (d / "state.json").write_text(json.dumps(st))
    (d / "gate2.md").write_text("GATE 2")
    (d / "review.md").write_text("# Review: g\n## Fallbacks")
    (d / "contact").mkdir(exist_ok=True)
    (d / "contact" / "contact_all.png").write_bytes(b"\x89PNG fake")
    page = req(f"{base}/deck/{deck}")[1].decode()
    assert "contact.png" in page and "## Fallbacks" in page and "Approve and build final video" in page
    assert req(f"{base}/deck/{deck}/contact.png")[1] == b"\x89PNG fake"
    # budget: shown after a budget STOP, raised within limits only
    (d / "web.log").write_text("STOP budget: deck tokens 400000 used")
    assert "Raise budget" in req(f"{base}/deck/{deck}")[1].decode()
    req(f"{base}/deck/{deck}/budget", b"tokens=700000", form, "POST")
    assert web.deck_budget(d) == 700000
    req(f"{base}/deck/{deck}/budget", b"tokens=99999999", form, "POST")
    assert web.deck_budget(d) == 700000
    # a lock held by another live process means "running": no operator changes, no second job
    (d / ".web-run.lock").write_text(json.dumps({"pid": os.getppid()}))
    assert web.is_running(deck, d)
    req(f"{base}/deck/{deck}/budget", b"tokens=800000", form, "POST")
    assert web.deck_budget(d) == 700000
    (d / ".web-run.lock").write_text(json.dumps({"pid": 999999}))      # stale lock
    assert not web.is_running(deck, d)
