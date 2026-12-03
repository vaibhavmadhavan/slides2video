"""`s2v web`: a very basic local frontend. Upload a deck, run the pipeline, approve gates, watch and download.

Standard library only; binds to 127.0.0.1. "Run" starts `s2v drive`, which runs every step and launches each
Claude role as one direct `claude -p` call (needs the `claude` CLI).
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from . import config
from .util import slugify

MAX_UPLOAD = 200 * 1024 * 1024
DOWNLOADS = {"video.mp4": ("final/video.mp4", "video/mp4"),
             "chapters.txt": ("final/chapters.txt", "text/plain; charset=utf-8"),
             "review.md": ("review.md", "text/markdown; charset=utf-8")}


def orch_env() -> dict:
    """Environment for `s2v drive`: this interpreter's bin dir first on PATH, so `s2v` resolves for the
    Claude roles it launches without activating the venv."""
    bindir = str(Path(sys.executable).parent)
    return {**os.environ, "PATH": bindir + os.pathsep + os.environ.get("PATH", ""),
            "S2V_WORK": str(config.WORK_ROOT), "PYTHONUNBUFFERED": "1"}


JOBS: dict[str, dict] = {}
LOCK = threading.Lock()


def _s2v(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "s2v", *args], capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, "S2V_WORK": str(config.WORK_ROOT)})


def deck_dir(deck: str) -> Path | None:
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", deck):
        return None
    p = config.WORK_ROOT / deck
    return p if p.is_dir() else None


def list_decks() -> list[str]:
    root = config.WORK_ROOT
    return sorted(p.name for p in root.iterdir() if (p / "state.json").exists()) if root.exists() else []


def gate_state(d: Path) -> dict:
    try:
        g = json.loads((d / "state.json").read_text()).get("gates", {})
    except Exception:
        g = {}
    return {n: bool((g.get(n) or {}).get("approved") or (g.get(n) or {}).get("at")) for n in ("gate1", "gate2")}


def summary(deck: str, d: Path) -> str:
    """Read-only status from state.json (`s2v status` would advance the orchestrator)."""
    try:
        st = json.loads((d / "state.json").read_text())
    except Exception:
        return "no state"
    g = gate_state(d)
    lines = [f"gate 1: {'approved' if g['gate1'] else 'open'}   gate 2: {'approved' if g['gate2'] else 'open'}",
             f"tokens used: {st.get('budget', {}).get('deck_tokens_used', 0)}"]
    bad = [f"{k}: {u.get('status')}" for k, u in sorted((st.get("units") or {}).items())
           if u.get("status") in ("failed", "fallback", "needs_operator", "spawned", "retrying")]
    if bad:
        lines += ["needs attention:"] + [f"  {b}" for b in bad]
    if (d / "final" / "video.mp4").exists():
        lines.append("video: ready")
    return "\n".join(lines)


def log_path(d: Path) -> Path:
    return d / "web.log"


def _lock_path(d: Path) -> Path:
    return d / ".web-run.lock"


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        return False


def is_running(deck: str, d: Path) -> bool:
    """A job runs here, or in another live `s2v web` process (the lock survives a server restart)."""
    if deck in JOBS:
        return True
    try:
        pid = int(json.loads(_lock_path(d).read_text())["pid"])
    except Exception:
        return False
    return pid != os.getpid() and _pid_alive(pid)


def _stream(args: list[str], log) -> int:
    """Runs `s2v <args>` with its output streamed into the deck's log, so the page shows progress live."""
    p = subprocess.Popen([sys.executable, "-m", "s2v", *args], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True, env=orch_env(), cwd=config.REPO_ROOT)
    for line in p.stdout:
        log.write(line)
        log.flush()
    return p.wait()


def run_job(deck: str, d: Path, claude: bool = True, revise_notes: str | None = None) -> bool:
    """Advance the pipeline with `s2v drive` (Claude roles as direct calls).
    With revise_notes: one planner revision, then back to Gate 1. Returns False if a job is already running."""
    def work():
        try:
            with open(log_path(d), "w") as log:
                if (claude or revise_notes is not None) and not shutil.which("claude"):
                    log.write("The `claude` CLI is not on PATH; the writing roles cannot run from here.\n")
                    return
                if revise_notes is not None:
                    _stream(["--deck", deck, "revise", "--notes", revise_notes], log)
                    _stream(["--deck", deck, "run", "--until", "gate1"], log)    # re-opens Gate 1
                    return
                # Python runs every step and launches each Claude role directly (no orchestrator session)
                _stream(["--deck", deck, "drive"] if claude else ["--deck", deck, "run", "--until", "done"], log)
        finally:
            with LOCK:
                JOBS.pop(deck, None)
                _lock_path(d).unlink(missing_ok=True)

    with LOCK:
        if is_running(deck, d):
            return False
        from .util import atomic_write_json, now_iso
        atomic_write_json(_lock_path(d), {"pid": os.getpid(), "started": now_iso()})
        JOBS[deck] = {"thread": threading.Thread(target=work, daemon=True)}
        JOBS[deck]["thread"].start()
    return True


def deck_budget(d: Path) -> int | None:
    try:
        import yaml
        return int(yaml.safe_load((d / "style.yaml").read_text())["budgets"]["deck_tokens"])
    except Exception:
        return None


def set_budget(d: Path, tokens: int) -> None:
    import yaml
    from .util import atomic_write_text
    st = yaml.safe_load((d / "style.yaml").read_text())
    st["budgets"]["deck_tokens"] = int(tokens)
    atomic_write_text(d / "style.yaml", yaml.safe_dump(st, sort_keys=False))


# ---------------------------------------------------------------- pages

CSS = """body{font:16px/1.5 system-ui,sans-serif;max-width:860px;margin:2rem auto;padding:0 1rem;color:#1b1b1f}
h1{font-size:1.4rem}.card{border:1px solid #d0d0d8;border-radius:8px;padding:1rem;margin:1rem 0}
button,.btn{background:#2a5bd7;color:#fff;border:0;border-radius:6px;padding:.5rem 1rem;font-size:1rem;cursor:pointer;
text-decoration:none;display:inline-block}button:disabled{background:#999}pre{background:#f4f4f7;padding:.75rem;
border-radius:6px;overflow:auto;max-height:22rem;font-size:.85rem}video{width:100%;border-radius:8px;background:#000}
a{color:#2a5bd7}img{max-width:100%;border-radius:6px}textarea{width:100%;font:inherit}.warn{border-color:#d9a400;background:#fff8e1}.muted{color:#666}.row{display:flex;gap:.5rem;flex-wrap:wrap;align-items:center}"""


def page(title: str, body: str, refresh: bool = False) -> bytes:
    meta = '<meta http-equiv="refresh" content="5">' if refresh else ""
    return (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"{meta}<title>{html.escape(title)}</title><style>{CSS}</style>{body}").encode()


def index_page() -> bytes:
    decks = "".join(f"<li><a href='/deck/{d}'>{html.escape(d)}</a></li>" for d in list_decks()) or \
        "<li class=muted>No decks yet.</li>"
    body = f"""<h1>Slides to video</h1>
<div class=card><b>Upload a lecture deck</b> (.pptx or .pdf)
<p><input type=file id=f accept=".pptx,.pdf"> <button id=b>Upload</button> <span id=m class=muted></span></p></div>
<div class=card><b>Decks</b><ul>{decks}</ul></div>
<script>
b.onclick=async()=>{{const f=document.getElementById('f').files[0];if(!f){{m.textContent='Choose a file first.';return}}
b.disabled=true;m.textContent='Uploading...';
const r=await fetch('/upload',{{method:'POST',headers:{{'X-Filename':encodeURIComponent(f.name)}},body:f}});
const j=await r.json();if(j.deck){{location='/deck/'+j.deck}}else{{m.textContent=j.error||'Failed';b.disabled=false}}}}
</script>"""
    return page("Slides to video", body)


def deck_page(deck: str, d: Path) -> bytes:
    running = is_running(deck, d)
    st = summary(deck, d)
    gates = gate_state(d)
    parts = [f"<p><a href='/'>&larr; All decks</a></p><h1>{html.escape(deck)}</h1>"]
    video = d / "final" / "video.mp4"
    if video.exists():
        parts.append(f"<div class=card><video controls src='/deck/{deck}/file/video.mp4'></video>"
                     "<p class=row>" + "".join(
                         f"<a class=btn href='/deck/{deck}/file/{n}' download>Download {n}</a>"
                         for n, (rel, _) in DOWNLOADS.items() if (d / rel).exists()) + "</p></div>")
        ch = d / "final" / "chapters.txt"
        if ch.exists():
            parts.append(f"<div class=card><b>Chapters</b><pre>{html.escape(ch.read_text())}</pre></div>")
    log_text = log_path(d).read_text() if log_path(d).exists() else ""
    if "sign-in ends" in log_text:
        m = re.search(r"sign-in ends[^\n]*", log_text)
        parts.append(f"<div class='card warn'><b>Claude sign-in expiring.</b> {html.escape(m.group(0) if m else '')} "
                     "Run <code>claude auth login</code> in a terminal before then, or long runs will fail.</div>")
    if not running and (d / "gate1.md").exists() and not gates["gate1"]:
        parts.append(f"<div class=card><b>Gate 1: approve the plan</b><pre>{html.escape((d / 'gate1.md').read_text())}</pre>"
                     f"<form method=post action='/deck/{deck}/approve/gate1'><button>Approve plan</button></form>"
                     f"<form method=post action='/deck/{deck}/revise'><p><b>Or ask for changes</b> (the planner "
                     "revises the plan, changing nothing else):</p><textarea name=notes rows=3 maxlength=2000 "
                     "placeholder='e.g. merge scenes 4 and 5; skip slide 31; use a diagram for slide 12'></textarea>"
                     "<p><button>Revise plan</button></p></form></div>")
    if not running and (d / "gate2.md").exists() and not gates["gate2"]:
        img = (f"<p><a href='/deck/{deck}/contact.png' target=_blank><img src='/deck/{deck}/contact.png' "
               "alt='Frames from every scene'></a></p>") if (d / "contact" / "contact_all.png").exists() else ""
        rv = (d / "review.md").read_text() if (d / "review.md").exists() else (d / "gate2.md").read_text()
        parts.append(f"<div class=card><b>Gate 2: approve the review</b>{img}<pre>{html.escape(rv)}</pre>"
                     f"<form method=post action='/deck/{deck}/approve/gate2'><button>Approve and build final video"
                     "</button></form></div>")
    budget = deck_budget(d)
    if budget and not running and re.search(r"STOP budget", log_text[-3000:]):
        parts.append(f"<div class=card><b>Token budget reached</b> ({budget:,} tokens for this deck). "
                     f"<form method=post action='/deck/{deck}/budget' class=row><input type=number name=tokens "
                     f"min=100000 max=5000000 step=50000 value={budget + 300000}><button>Raise budget</button></form></div>")
    try:
        units = json.loads((d / "state.json").read_text()).get("units") or {}
    except Exception:
        units = {}
    stuck = [k for k, u in sorted(units.items()) if u.get("status") == "needs_operator"]
    if stuck and not running:
        rows = "".join(f"<form method=post action='/deck/{deck}/retry' class=row><input type=hidden name=unit "
                       f"value='{html.escape(k)}'><code>{html.escape(k)}</code>: {html.escape(units[k].get('note') or '')}"
                       f" <button>Retry</button></form>" for k in stuck)
        parts.append(f"<div class=card><b>Waiting for you</b><p class=muted>Retry re-runs the step from scratch; "
                     f"then press Run / continue.</p>{rows}</div>")
    state = "Running..." if running else "Idle"
    parts.append(f"<div class=card><div class=row><form method=post action='/deck/{deck}/run'>"
                 f"<button {'disabled' if running else ''}>Run / continue</button></form>"
                 f"<span class=muted>{state}</span></div>"
                 "<p class=muted>Runs every step, calling Claude directly for the writing roles. This uses your "
                 "Claude usage; if the usage limit is reached it waits for the reset and carries on. It stops at "
                 "each gate for your approval.</p></div>")
    parts.append(f"<div class=card><b>Status</b><pre>{html.escape(st)}</pre>")
    if budget:
        parts.append(f"<p class=muted>Budget: {budget:,} tokens</p>")
    if log_text:
        parts.append(f"<b>Last run log</b><pre>{html.escape(log_text[-4000:])}</pre>")
    parts.append("</div>")
    return page(deck, "".join(parts), refresh=running)


# ---------------------------------------------------------------- server

class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code: int, body: bytes, ctype: str = "text/html; charset=utf-8", headers: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def redirect(self, to: str):
        self.send_response(303)
        self.send_header("Location", to)
        self.end_headers()

    def local_only(self) -> bool:
        # blocks DNS-rebinding and cross-site POSTs: Host must be loopback
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            self.send(403, b"forbidden")
            return False
        return True

    def do_GET(self):
        if not self.local_only():
            return
        path = unquote(urlparse(self.path).path)
        if path == "/":
            return self.send(200, index_page())
        m = re.fullmatch(r"/deck/([^/]+)", path)
        if m and (d := deck_dir(m.group(1))):
            return self.send(200, deck_page(m.group(1), d))
        m = re.fullmatch(r"/deck/([^/]+)/contact\.png", path)
        if m and (d := deck_dir(m.group(1))):
            return self.send_file(d / "contact" / "contact_all.png", "image/png")
        m = re.fullmatch(r"/deck/([^/]+)/file/([^/]+)", path)
        if m and (d := deck_dir(m.group(1))) and m.group(2) in DOWNLOADS:
            rel, ctype = DOWNLOADS[m.group(2)]
            return self.send_file(d / rel, ctype, attachment="download" in self.path)
        self.send(404, b"not found", "text/plain")

    def send_file(self, p: Path, ctype: str, attachment: bool = False):
        if not p.is_file():
            return self.send(404, b"not found", "text/plain")
        size = p.stat().st_size
        start, end, code = 0, size - 1, 200
        rng = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if rng and (rng.group(1) or rng.group(2)):      # video seeking needs Range
            if rng.group(1):
                start = int(rng.group(1))
                end = int(rng.group(2)) if rng.group(2) else end
            else:
                start = max(0, size - int(rng.group(2)))
            end = min(end, size - 1)
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        if attachment:
            self.send_header("Content-Disposition", f'attachment; filename="{p.name}"')
        self.end_headers()
        try:
            with open(p, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_POST(self):
        if not self.local_only():
            return
        path = unquote(urlparse(self.path).path)
        if path == "/upload":
            return self.upload()
        m = re.fullmatch(r"/deck/([^/]+)/(run|retry|revise|budget|approve/gate[12])", path)
        if m and (d := deck_dir(m.group(1))):
            deck = m.group(1)
            n = int(self.headers.get("Content-Length") or 0)
            form = parse_qs(self.rfile.read(min(n, 8192)).decode()) if n else {}
            if is_running(deck, d) and m.group(2) != "run":
                return self.redirect(f"/deck/{deck}")       # no operator changes under a running job
            if m.group(2) == "revise":
                notes = (form.get("notes") or [""])[0].strip()[:2000]
                if notes:
                    run_job(deck, d, revise_notes=notes)
            elif m.group(2) == "budget":
                try:
                    tokens = int((form.get("tokens") or ["0"])[0])
                except ValueError:
                    tokens = 0
                if 100_000 <= tokens <= 5_000_000:
                    set_budget(d, tokens)
            elif m.group(2) == "retry":
                unit = (form.get("unit") or [""])[0]
                if re.fullmatch(r"[a-z]+/[A-Za-z0-9_]+", unit):
                    _s2v("retry", "--unit", unit, "--deck", deck)
            elif m.group(2) == "run":
                run_job(deck, d, claude=True)
            else:
                _s2v("approve", m.group(2).split("/")[1], "--deck", deck)
            return self.redirect(f"/deck/{deck}")
        self.send(404, b"not found", "text/plain")

    def upload(self):
        def fail(code, msg):
            self.send(code, json.dumps({"error": msg}).encode(), "application/json")
        name = Path(unquote(self.headers.get("X-Filename", ""))).name
        ext = Path(name).suffix.lower()
        if ext not in (".pptx", ".pdf"):
            return fail(400, "Only .pptx and .pdf files are accepted.")
        n = int(self.headers.get("Content-Length") or 0)
        if not 0 < n <= MAX_UPLOAD:
            return fail(413, "File is empty or larger than 200 MB.")
        deck = slugify(Path(name).stem) or "deck"
        base, i = deck, 2
        while (config.WORK_ROOT / deck).exists():
            deck, i = f"{base}-{i}", i + 1
        tmp = config.WORK_ROOT / f".upload-{os.getpid()}-{threading.get_ident()}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            f = tmp / f"{deck}{ext}"
            with open(f, "wb") as out:
                left = n
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        break
                    out.write(chunk)
                    left -= len(chunk)
            p = _s2v("init", str(f))
            if p.returncode != 0:
                return fail(400, (p.stderr or p.stdout).strip()[-300:])
            m = re.search(r"deck id: ([A-Za-z0-9_-]+)", p.stdout)
            if not m:
                return fail(500, "Could not read the deck id.")
            self.send(200, json.dumps({"deck": m.group(1)}).encode(), "application/json")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


def serve(port: int = 8765) -> None:
    config.WORK_ROOT.mkdir(parents=True, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"s2v web: http://127.0.0.1:{port}  (workspaces in {config.WORK_ROOT})")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
