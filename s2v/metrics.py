"""metrics.csv (data_contracts.md §3.15), peak-RSS sampling (N5) and transcript harvest (roles.md §5)."""
from __future__ import annotations

import csv
import json
import os
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from .util import now_iso

COLUMNS = ["run_id", "deck", "stage", "unit", "role", "model", "effort", "tokens_in", "tokens_out",
           "tokens_total", "usage_pct_delta", "retries", "tier", "outcome", "started_at", "seconds",
           "peak_rss_mb", "notes"]

RUN_ID = os.environ.get("S2V_RUN_ID") or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]


def append(ws, **row) -> None:
    path: Path = ws.metrics_csv
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    out = {c: "" for c in COLUMNS}
    out.update({"run_id": RUN_ID, "deck": ws.deck, "started_at": now_iso()})
    out.update({k: ("" if v is None else v) for k, v in row.items() if k in COLUMNS})
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        if new:
            w.writeheader()
        w.writerow(out)


class RSSSampler:
    """Samples the RSS of this process tree every `interval` seconds; keeps the peak (MB)."""

    def __init__(self, interval: float = 2.0):
        self.interval = interval
        self.peak = 0
        self._stop = threading.Event()
        self._t: threading.Thread | None = None

    def _sample(self) -> int:
        try:
            import psutil
        except ImportError:
            return 0
        try:
            p = psutil.Process()
            total = p.memory_info().rss
            for c in p.children(recursive=True):
                try:
                    total += c.memory_info().rss
                except psutil.Error:
                    pass
            return total // (1024 * 1024)
        except Exception:
            return 0

    def _loop(self):
        while not self._stop.is_set():
            self.peak = max(self.peak, self._sample())
            self._stop.wait(self.interval)

    def __enter__(self):
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._t:
            self._t.join(timeout=1)
        self.peak = max(self.peak, self._sample())


@contextmanager
def stage(ws, stage_id: str, unit: str, role: str = "code", **extra):
    """Times a code stage and appends one metrics row. Yields a dict for outcome/notes."""
    info = {"outcome": "ok", "notes": ""}
    start = time.time()
    started = now_iso()
    with RSSSampler() as rss:
        try:
            yield info
        except BaseException as e:
            info["outcome"] = "failed"
            info["notes"] = (info.get("notes") or str(e))[:200]
            raise
        finally:
            append(ws, stage=stage_id, unit=unit, role=role, outcome=info["outcome"],
                   seconds=round(time.time() - start, 2), peak_rss_mb=rss.peak,
                   started_at=started, notes=info.get("notes", ""), **extra)


def read_rows(ws) -> list[dict]:
    if not ws.metrics_csv.exists():
        return []
    with open(ws.metrics_csv, newline="") as f:
        return list(csv.DictReader(f))


def _int(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def summary(ws, run_id: str | None = None) -> str:
    rows = read_rows(ws)
    if run_id == "last" and rows:
        run_id = rows[-1]["run_id"]
    if run_id:
        rows = [r for r in rows if r["run_id"] == run_id]
    by_stage: dict[str, dict] = {}
    for r in rows:
        s = by_stage.setdefault(r["stage"], {"tokens": 0, "seconds": 0.0, "rss": 0, "calls": 0, "fail": 0})
        s["tokens"] += _int(r["tokens_total"]) or (_int(r["tokens_in"]) + _int(r["tokens_out"]))
        s["seconds"] += float(r["seconds"] or 0)
        s["rss"] = max(s["rss"], _int(r["peak_rss_mb"]))
        s["calls"] += 1 if r["role"] != "code" else 0
        s["fail"] += 1 if r["outcome"] in ("failed", "fallback") else 0
    lines = [f"metrics for {ws.deck}" + (f" run {run_id}" if run_id else " (all runs)"),
             f"{'stage':<6} {'tokens':>9} {'calls':>5} {'seconds':>9} {'peak MB':>8} {'fail':>4}"]
    tot = 0
    for st in sorted(by_stage):
        s = by_stage[st]
        tot += s["tokens"]
        lines.append(f"{st:<6} {s['tokens']:>9} {s['calls']:>5} {s['seconds']:>9.1f} {s['rss']:>8} {s['fail']:>4}")
    lines.append(f"{'total':<6} {tot:>9}")
    return "\n".join(lines)


# ---------------------------------------------------------------- transcript harvest (best effort)

def harvest(ws, projects_dir: Path | None = None, since: str | None = None) -> dict:
    """Sum per-message `usage` in Claude Code session transcripts for this project.

    The transcript format is internal to Claude Code and may change (roles.md §5); this reads
    defensively and reports what it found instead of guessing. Returns totals split into fresh
    input, cache reads, cache writes and output.
    """
    from . import config
    if projects_dir is None:
        slug = str(config.REPO_ROOT).replace("/", "-")
        projects_dir = Path.home() / ".claude" / "projects" / slug
    tot = {"files": 0, "messages": 0, "input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
    if not projects_dir.exists():
        return tot
    for f in sorted(projects_dir.rglob("*.jsonl")):
        tot["files"] += 1
        with open(f, errors="replace") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if since and str(rec.get("timestamp", "")) < since:
                    continue
                msg = rec.get("message") if isinstance(rec.get("message"), dict) else None
                usage = (msg or {}).get("usage") or rec.get("usage")
                if not isinstance(usage, dict):
                    continue
                tot["messages"] += 1
                tot["input"] += _int(usage.get("input_tokens"))
                tot["cache_read"] += _int(usage.get("cache_read_input_tokens"))
                tot["cache_write"] += _int(usage.get("cache_creation_input_tokens"))
                tot["output"] += _int(usage.get("output_tokens"))
    return tot
