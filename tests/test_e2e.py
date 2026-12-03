"""End-to-end: drive `s2v next` from init to DONE with simulated subagents (evaluation.md L4).

Kokoro is replaced by a deterministic tone so the test runs offline. Needs Manim; assembly uses
ffmpeg (system or imageio-ffmpeg).
"""
import json
import shutil

import numpy as np
import pytest
import yaml

from conftest import PLAN, SCRIPTS, has_manim
from s2v import cli, config
from s2v.util import which

pytestmark = [pytest.mark.e2e, pytest.mark.manim,
              pytest.mark.skipif(not has_manim() or not which("ffmpeg"), reason="needs manim and ffmpeg")]


def fake_kokoro(text, lang, voice, speed):
    n = int(24000 * max(1.0, len(text.split()) / 2.6))
    t = np.arange(n) / 24000
    return (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)


def simulate(ws, unit: str):
    """Writes what the subagent for `unit` would write."""
    from s2v.review import added_beats, visual_targets
    kind, _, name = unit.partition("/")
    if kind == "plan":
        ws.plan_path.write_text(yaml.safe_dump(PLAN, sort_keys=False))
    elif kind == "script":
        ws.script_dir.mkdir(parents=True, exist_ok=True)
        for sec in name.split("+"):                      # batch units cover several sections
            ws.script_path(sec).write_text(yaml.safe_dump(SCRIPTS[sec], sort_keys=False))
    elif kind == "specs":
        # a spec writer that keeps the pre-fills unchanged
        for p in ws.prefill_dir.glob("*.yaml"):
            if not ws.spec_path(p.stem).exists():
                shutil.copy(p, ws.spec_path(p.stem))
    elif kind == "repair":
        return "failed"                                  # forces the ladder through to fallback
    elif kind == "review" and name == "claims":
        items = [{"beat": b.id, "verdict": "ok", "rewrite": None, "note": "", "escalate": False}
                 for _, b in added_beats(ws.plan())]
        ws.p("review").mkdir(exist_ok=True)
        ws.p("review", "claims.json").write_text(json.dumps({"schema_version": 1, "items": items}))
    elif kind == "review" and name == "visual":
        items = [{"scene": s, "beat": None, "kind": "ok", "note": ""} for s in visual_targets(ws)]
        ws.p("review", "visual.json").write_text(json.dumps({"schema_version": 1, "items": items}))
    else:
        raise AssertionError(f"unexpected unit {unit}")
    return "ok"


def test_pipeline_end_to_end(ws, monkeypatch):
    import s2v.voice
    from s2v.orchestrator import next_step
    monkeypatch.setattr(config, "WORK_ROOT", ws.root.parent)
    monkeypatch.setattr(s2v.voice, "synth_kokoro", fake_kokoro)
    seen, units = [], []
    for _ in range(80):
        step = next_step(ws)
        seen.append(step.kind)
        if step.kind == "RUN":
            rc = cli.main(step.command)
            assert rc in (0, None) or step.command[2] == "render", step.render()
        elif step.kind == "SPAWN":
            for line in step.lines:
                unit = next(t.split("=", 1)[1] for t in line.split() if t.startswith("unit="))
                units.append(unit)
                status = simulate(ws, unit)
                assert cli.main(["record", "--deck", ws.deck, "--unit", unit, "--status", status,
                                 "--tokens", "1000"]) == 0
        elif step.kind == "GATE":
            n = step.lines[0].split()[1]
            assert cli.main(["approve", f"gate{n}", "--deck", ws.deck]) == 0
        elif step.kind == "DONE":
            break
        else:
            pytest.fail(step.render())
    assert seen[-1] == "DONE"
    # option B: the small deck's sections are scripted in one call
    assert [u for u in units if u.startswith("script/")] == ["script/sec01+sec02"]
    from s2v.ingest.latex import latex_available
    if not latex_available():
        # the equation scene went straight to the slide fallback: no repair subagents were spent on it
        assert "LaTeX not installed" in ws.p("review.md").read_text()
        assert "repair/position_update" not in ws.state().units
    assert ws.p("final", "video.mp4").exists()
    chapters = ws.p("final", "chapters.txt").read_text().splitlines()
    assert len(chapters) == 6 and chapters[0].startswith("00:00")
    # AC2: audio and first visual change of every beat line up
    from s2v.assemble import measure_sync
    rep = measure_sync(ws)
    assert rep["pass"], rep["failures"]
    # durations: video and audio streams agree to a frame
    import av
    with av.open(str(ws.p("final", "video.mp4"))) as c:
        v, a = c.streams.video[0], c.streams.audio[0]
        assert abs(float(v.duration * v.time_base) - float(a.duration * a.time_base)) < 0.05
