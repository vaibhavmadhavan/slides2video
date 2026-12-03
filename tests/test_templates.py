"""Template fixtures (evaluation.md L2): hand-written specs for the redraw types and a custom helpers
scene, linted and draft-rendered through the real Manim runner. LaTeX-free by design."""
import copy

import numpy as np
import pytest
import yaml

from conftest import PLAN, has_manim
from s2v.util import atomic_write_yaml

pytestmark = [pytest.mark.manim, pytest.mark.skipif(not has_manim(), reason="needs manim")]

T_PLAN = copy.deepcopy(PLAN)
T_PLAN["sections"] = [
    {"id": "sec01", "title": "Templates", "scenes": ["deck_title", "t_plot", "t_diagram"]},
    {"id": "sec02", "title": "More", "scenes": ["t_comp", "t_custom", "swarm_figure"]},
]
T_PLAN["scenes"] = [
    PLAN["scenes"][0],
    {"id": "t_plot", "section": "sec01", "slides": [2], "type": "plot", "goal": "See a curve drawn.",
     "diagram": "redraw", "custom": False},
    {"id": "t_diagram", "section": "sec01", "slides": [3], "type": "diagram", "goal": "See the flow.",
     "diagram": "redraw", "custom": False},
    {"id": "t_comp", "section": "sec02", "slides": [5], "type": "comparison", "goal": "Compare two options.",
     "diagram": "none", "custom": False},
    {"id": "t_custom", "section": "sec02", "slides": [6, 7, 8], "type": "custom", "goal": "See particles move.",
     "diagram": "redraw", "custom": True},
    PLAN["scenes"][-1],
]
BEATS = ["The first idea appears on screen right now.", "A second idea joins the first one here.",
         "Finally the picture is complete and we pause."]

SPECS = {
    "t_plot": {
        "objects": [
            {"id": "ax", "kind": "axes", "x_range": [-3, 3, 1], "y_range": [0, 9, 3], "x_label": "x", "y_label": "loss",
             "position": "body"},
            {"id": "curve", "kind": "graph", "axes": "ax", "fn": "x**2", "color": "accent1"},
            {"id": "dot", "kind": "tracker", "axes": "ax", "on": "curve", "from": -2.5, "to": 0},
        ],
        "beats": [[{"write": "ax"}], [{"plot": "curve"}], [{"set_value": {"target": "dot", "value": 0}}]],
    },
    "t_diagram": {
        "objects": [
            {"id": "a", "kind": "node", "label": "Evaluate", "shape": "box", "pos": [-4, 0]},
            {"id": "b", "kind": "node", "label": "Update", "shape": "box", "pos": [0, 0]},
            {"id": "c", "kind": "node", "label": "Move", "shape": "round", "pos": [4, 0]},
            {"id": "ab", "kind": "edge", "from": "a", "to": "b", "directed": True},
            {"id": "bc", "kind": "edge", "from": "b", "to": "c", "directed": True, "label": "then"},
        ],
        "beats": [[{"fade_in": "a"}], [{"fade_in": "b"}, {"connect": "ab", "with_prev": True}],
                  [{"fade_in": "c"}, {"connect": "bc"}, {"highlight": {"target": "c", "style": "box"}}]],
    },
    "t_comp": {
        "layout": "comparison",
        "objects": [
            {"id": "left", "kind": "bullets", "title": "Gradient descent", "position": "left",
             "items": [{"id": "l1", "text": "Needs a gradient"}, {"id": "l2", "text": "One point at a time"}]},
            {"id": "right", "kind": "bullets", "title": "Swarm", "position": "right",
             "items": [{"id": "r1", "text": "No gradient needed"}, {"id": "r2", "text": "Many points at once"}]},
        ],
        "beats": [[{"write": "left"}, {"write": "right", "with_prev": True}],
                  [{"reveal": {"target": "left", "part": "item:0"}}, {"reveal": {"target": "right", "part": "item:0"}}],
                  [{"reveal": {"target": "left", "part": "item:1"}}, {"reveal": {"target": "right", "part": "item:1"}}]],
    },
}

CUSTOM_PY = '''from s2v.helpers import *
import numpy as np


class TCustom(S2VScene):
    def construct(self):
        rng = np.random.default_rng(3)
        pts = rng.uniform([-5, -2.5], [5, 2.5], size=(12, 2))
        dots = VGroup(*[Dot([x, y, 0], color=self.palette.accent1) for x, y in pts])
        self.register("swarm", dots, role=None, kind="points")
        best = Star(color=self.palette.highlight).scale(0.3).move_to([2, 1, 0])
        self.register("best", best, role=None, kind="shape")
        with self.beat(0):
            self.play(FadeIn(dots))
        with self.beat(1):
            self.play(FadeIn(best))
        with self.beat(2):
            self.fit(*[d.animate.move_to(best.get_center() + 0.4 * (d.get_center() - best.get_center()))
                       for d in dots], share=0.8)
'''


def fake_kokoro(text, lang, voice, speed):
    n = int(24000 * max(1.0, len(text.split()) / 2.6))
    return (0.3 * np.sin(2 * np.pi * 220 * np.arange(n) / 24000)).astype(np.float32)


@pytest.fixture
def tws(ws, monkeypatch):
    import s2v.voice
    from s2v.plan import approve_gate1
    from s2v.script import merge_scripts
    from s2v.specs import accept_spec, run_specs
    from s2v.voice import run_voice
    monkeypatch.setattr(s2v.voice, "synth_kokoro", fake_kokoro)
    atomic_write_yaml(ws.plan_path, T_PLAN)
    approve_gate1(ws)
    ws.script_dir.mkdir(parents=True, exist_ok=True)
    for sec in T_PLAN["sections"]:
        scenes = {}
        for sid in sec["scenes"]:
            sc = next(s for s in T_PLAN["scenes"] if s["id"] == sid)
            n = 1 if sc["type"] == "title" else 3
            scenes[sid] = {"beats": [{"text": BEATS[i], "source": "slide", "slides": sc["slides"][:1]} for i in range(n)]}
        atomic_write_yaml(ws.script_path(sec["id"]), {"schema_version": 1, "section": sec["id"], "scenes": scenes,
                                                      "lexicon_suggestions": [], "notes_to_operator": []})
    merge_scripts(ws)
    run_voice(ws, log=lambda *a: None)
    run_specs(ws, log=lambda *a: None)
    plan = ws.plan()
    for sid, body in SPECS.items():
        sc = plan.scene(sid)
        spec = {"schema_version": 1, "scene": sid, "type": sc.type, "slides": sc.slides, "camera": [],
                "objects": body["objects"],
                "beats": [{"id": b.id, "text": b.text, "do": acts} for b, acts in zip(sc.beats, body["beats"])]}
        if "layout" in body:
            spec["layout"] = body["layout"]
        atomic_write_yaml(ws.spec_path(sid), spec)
        ok, errs = accept_spec(ws, sid)
        assert ok, (sid, errs)
    env = yaml.safe_load(ws.prefill_path("t_custom").read_text())
    atomic_write_yaml(ws.spec_path("t_custom"), env)
    ws.scene_py("t_custom").parent.mkdir(parents=True, exist_ok=True)
    ws.scene_py("t_custom").write_text(CUSTOM_PY)
    return ws


@pytest.mark.parametrize("scene", ["t_plot", "t_diagram", "t_comp", "t_custom", "swarm_figure"])
def test_template_renders(tws, scene):
    import json
    from s2v.render import draft_one, validate_custom
    if scene == "t_custom":
        errs, _ = validate_custom(tws, scene)
        assert errs == [], errs
    res = draft_one(tws, scene, log=lambda *a: None)
    lint = json.loads(tws.lint_path(scene).read_text())
    assert res["status"] == "ok", [i for i in lint["issues"] if i["severity"] == "error"]
    assert (tws.contact_dir / f"{scene}.png").exists()


def test_custom_source_rules():
    from s2v.render import check_custom_source
    assert check_custom_source(CUSTOM_PY, "TCustom") == []
    bad = CUSTOM_PY.replace("import numpy as np", "import os\nimport numpy as np")
    assert check_custom_source(bad, "TCustom")
    assert check_custom_source(CUSTOM_PY + "\nopen('x')\n", "TCustom")
    assert check_custom_source(CUSTOM_PY, "Other")
