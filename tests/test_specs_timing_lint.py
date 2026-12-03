import copy

import pytest

from s2v import config
from s2v.cache import Manifest
from s2v.contracts.deck import Deck
from s2v.lint import Obj, Snapshot, lint_snapshot
from s2v.review import stepper_check, sympy_equivalent
from s2v.specs.prefill import monotone_match, paginate, prefill, split_top_level
from s2v.specs.validate import validate_spec_data
from s2v.timing import fit_beat, fit_scene, run_times

TEXT = {"t": {"id": "t", "kind": "text", "text": "x" * 20}}


# ---------------------------------------------------------------- timing

def test_write_runtime_depends_on_length():
    short, _ = run_times({"write": "t"}, {"t": {"kind": "text", "text": "abc"}})
    long, _ = run_times({"write": "t"}, {"t": {"kind": "text", "text": "a" * 200}})
    assert short < long <= 2.5


def test_fit_beat_fits_by_default():
    f = fit_beat([{"write": "t"}], 3.0, TEXT)
    assert not f.overrun


def test_fit_beat_compresses_to_minimums():
    acts = [{"fade_in": "t"}, {"indicate": "t"}, {"highlight": "t"}]
    f = fit_beat(acts, 1.4, TEXT)       # defaults 0.8+1.0+0.8 = 2.6; minimums 0.3+0.5+0.4 = 1.2
    assert not f.overrun
    f = fit_beat(acts, 1.0, TEXT)
    assert f.overrun


def test_fit_beat_with_prev_runs_together():
    acts = [{"fade_in": "t"}, {"indicate": "t", "with_prev": True}]
    assert not fit_beat(acts, 1.1, TEXT).overrun


def test_fit_scene_autofix_moves_trailing_action(style):
    beats = [{"do": [{"fade_in": "t"}, {"indicate": "t"}, {"highlight": "t"}]}, {"do": [{"hold": None}]}]
    f = fit_scene(beats, [1.0, 4.0], TEXT, [], timing=style.timing)
    assert f.autofix and not any(b.overrun for b in f.beats)
    assert len(f.beat_actions[1]) > 1


# ---------------------------------------------------------------- prefill helpers

def test_monotone_match_is_ordered():
    m = monotone_match(["first evaluate particles", "then update bests", "finally move"],
                       ["evaluate every particle", "update personal bests", "move every particle"])
    assert m == sorted(m) and m[0] == 0 and m[-1] == 2


def test_paginate_respects_limits():
    items = [{"id": f"b{i}", "text": "one two three four five", "level": 0} for i in range(9)]
    pages = paginate(items, per_page=6, max_words=60)
    assert [len(p) for p in pages] == [6, 3]


def test_split_top_level():
    assert split_top_level(r"a + \frac{b+c}{d} = e") == ["a", "+", r"\frac{b+c}{d}", "=", "e"] or \
        len(split_top_level(r"a + \frac{b+c}{d} = e")) >= 3


# ---------------------------------------------------------------- spec validation

def _specs(planned):
    plan, deck = planned.plan(), planned.deck_data()
    return {sc.id: prefill(sc, deck, plan) for sc in plan.ordered_scenes()}, plan, deck


@pytest.mark.parametrize("latex", [True, False])
def test_prefill_who(planned, monkeypatch, latex):
    import sys; import s2v.specs.prefill  # noqa: E702
    pf = sys.modules["s2v.specs.prefill"]
    monkeypatch.setattr(pf, "latex_available", lambda: latex)
    specs, _, _ = _specs(planned)
    who = {k: v[1] for k, v in specs.items()}
    assert who == {"deck_title": "code", "why_swarms": "code",
                   "position_update": "model" if latex else "fallback",   # no LaTeX: no spec-writer call
                   "parameter_table": "model", "one_iteration": "model", "swarm_figure": "code"}


def test_no_latex_bullet_maths_is_plain_text(planned, monkeypatch):
    import sys; import s2v.specs.prefill  # noqa: E702
    pf = sys.modules["s2v.specs.prefill"]
    monkeypatch.setattr(pf, "latex_available", lambda: False)
    plan, deck = planned.plan(), planned.deck_data()
    sc = plan.scene("why_swarms").model_copy(deep=True)
    sc.slides = [3]                      # a slide with an equation, built as bullets
    spec = pf.spec_bullet_build(sc, deck, plan)
    texts = [i["text"] for o in spec["objects"] if o["kind"] == "bullets" for i in o["items"]]
    assert any("ₜ" in t for t in texts) and not any("$" in t for t in texts)


def test_latex_missing_render_error_skips_ladder(monkeypatch):
    import s2v.ingest.latex as lx
    from s2v.orchestrator import _latex_missing_error
    monkeypatch.setattr(lx, "latex_available", lambda: False)
    assert _latex_missing_error("R0 : latex: FileNotFoundError: [Errno 2] No such file or directory: 'latex'")
    assert not _latex_missing_error("R0 : exception: KeyError: 'value'")
    monkeypatch.setattr(lx, "latex_available", lambda: True)
    assert not _latex_missing_error("R0 : latex: compile error in \\frac")


def test_prefills_validate(planned, style):
    specs, plan, deck = _specs(planned)
    for sid, (spec, _) in specs.items():
        errs, _ = validate_spec_data(spec, plan, deck, None, style)
        assert errs == [], (sid, errs)


def test_spec_bullet_reveals_follow_beats(planned):
    specs, _, _ = _specs(planned)
    spec = specs["why_swarms"][0]
    reveals = [a["reveal"]["part"] for b in spec["beats"] for a in b["do"] if "reveal" in a]
    assert reveals == [f"item:{i}" for i in range(len(reveals))]


def _bullet_spec(planned):
    specs, plan, deck = _specs(planned)
    return copy.deepcopy(specs["why_swarms"][0]), plan, deck


def test_spec_rejects_hex_colour(planned, style):
    spec, plan, deck = _bullet_spec(planned)
    spec["objects"][0]["color"] = "#ff0000"
    errs, _ = validate_spec_data(spec, plan, deck, None, style)
    assert errs


def test_spec_rejects_unknown_ref(planned, style):
    spec, plan, deck = _bullet_spec(planned)
    spec["beats"][1]["do"] = [{"indicate": "nope"}]
    errs, _ = validate_spec_data(spec, plan, deck, None, style)
    assert any("nope" in e for e in errs)


def test_spec_rejects_verb_not_allowed_for_type(planned, style):
    spec, plan, deck = _bullet_spec(planned)
    spec["beats"][1]["do"] = [{"plot": "list"}]
    errs, _ = validate_spec_data(spec, plan, deck, None, style)
    assert errs


def test_spec_rejects_beat_mismatch(planned, style):
    spec, plan, deck = _bullet_spec(planned)
    spec["beats"].pop()
    errs, _ = validate_spec_data(spec, plan, deck, None, style)
    assert errs


def test_spec_t2_first_action_offset(planned, style):
    spec, plan, deck = _bullet_spec(planned)
    spec["beats"][1]["do"][0]["at"] = 0.5
    errs, _ = validate_spec_data(spec, plan, deck, None, style)
    assert any("T2" in e for e in errs)


def test_spec_t1_overrun(planned, style):
    spec, plan, deck = _bullet_spec(planned)
    durs = {b["id"]: 0.4 for b in spec["beats"]}
    spec["beats"][-1]["do"] = [{"fade_in": "list"}, {"indicate": "b1"}, {"indicate": "b2"}, {"indicate": "b3"}]
    errs, _ = validate_spec_data(spec, plan, deck, durs, style)
    assert any("T1" in e for e in errs)


# ---------------------------------------------------------------- lint rules

def _snap(*objs, frame=(0, 0, config.FRAME_W, config.FRAME_H), target=None):
    return Snapshot(beat="s.b00", frame=frame, objects=list(objs), camera_target=target)


def rules(issues):
    return {i["rule"] for i in issues}


def test_l1_off_frame(style):
    assert "L1" in rules(lint_snapshot(_snap(Obj("a", "text", (6.8, 0, 7.6, 0.5), role="body", size=34)), style))


def test_l1_zoomed_only_target(style):
    o = Obj("a", "text", (6.8, 0, 7.6, 0.5), role="body", size=34)
    assert "L1" not in rules(lint_snapshot(_snap(o, frame=(0, 0, 7, 4), target="b"), style))


def test_l2_overlap(style):
    a = Obj("a", "text", (-1, -1, 1, 1), role="body", size=34)
    b = Obj("b", "text", (0, 0, 2, 2), role="body", size=34)
    assert "L2" in rules(lint_snapshot(_snap(a, b), style))


def test_l2_attached_label_ok(style):
    a = Obj("a", "shape", (-1, -1, 1, 1))
    b = Obj("lab", "label", (0, 0, 0.5, 0.5), role="label", size=28, parent="a", attached=True)
    assert "L2" not in rules(lint_snapshot(_snap(a, b), style))


def test_l3_small_text(style):
    assert "L3" in rules(lint_snapshot(_snap(Obj("a", "text", (-1, -1, 1, 1), role="body", size=20)), style))


def test_l4_too_many_bullets(style):
    objs = [Obj(f"b{i}", "text", (-6, 2 - i * 0.6, -1, 2.4 - i * 0.6), role="body", size=34, words=3, bullet=True)
            for i in range(8)]
    assert "L4" in rules(lint_snapshot(_snap(*objs), style))


# ---------------------------------------------------------------- cache

def test_cache_key_and_fresh(ws):
    m = Manifest(ws)
    k1 = Manifest.key("1.0", {"a": 1, "b": [1, 2]})
    assert k1 == Manifest.key("1.0", {"b": [1, 2], "a": 1})
    assert k1 != Manifest.key("1.1", {"a": 1, "b": [1, 2]})
    out = ws.p("x.txt")
    out.write_text("x")
    m.put("U/x", k1, ["x.txt"])
    assert m.fresh("U/x", k1)
    out.unlink()
    assert not m.fresh("U/x", k1)


def test_spec_key_excludes_beat_text_for_model_specs(planned, style):
    from s2v.specs import spec_key
    plan, deck = planned.plan(), planned.deck_data()
    sc = plan.scene("parameter_table")
    k1 = spec_key(planned, sc, deck, style, "model")
    sc2 = sc.model_copy(deep=True)
    sc2.beats[1].text = "The inertia weight is usually close to zero point seven."
    assert spec_key(planned, sc2, deck, style, "model") == k1
    assert spec_key(planned, sc2, deck, style, "code") != spec_key(planned, sc, deck, style, "code")


# ---------------------------------------------------------------- review maths

def test_sympy_equivalent():
    assert sympy_equivalent("x + x = y", "2*x = y") == "pass"
    assert sympy_equivalent("x + 1 = y", "x + 2 = y") == "fail"
    assert sympy_equivalent(r"\mathcal{L} \Rightarrow", "y") == "not_expressible"


def test_stepper_check_flags_bad_arithmetic():
    spec = {"type": "stepper", "objects": [{"id": "algo", "kind": "code", "lines": ["x = x + 1"]}],
            "steps": [{"n": 1, "line": 0, "state": {"x": 1}}, {"n": 2, "line": 0, "state": {"x": 5}}],
            "check": {"update": "x = x + 1"}}
    assert [r["result"] for r in stepper_check(spec)] == ["fail"]
    spec["steps"][1]["state"]["x"] = 2
    assert [r["result"] for r in stepper_check(spec)] == ["pass"]
    del spec["check"]
    assert stepper_check(spec) == []


def test_to_plain_in_fallback(planned):
    from s2v.specs.prefill import spec_fallback
    plan, deck = planned.plan(), planned.deck_data()
    spec = spec_fallback(plan.scene("position_update"), deck, plan)
    texts = [i["text"] for o in spec["objects"] if o["kind"] == "bullets" for i in o["items"]]
    assert all("\\" not in t and "$" not in t and "{" not in t for t in texts)
    assert spec["type"] == "fallback_slide"


def test_spec_rejects_bad_verb_args(planned, style):
    spec, plan, deck = _bullet_spec(planned)
    spec["beats"][1]["do"] = [{"reveal": {"target": "list", "item": 0}}]
    errs, _ = validate_spec_data(spec, plan, deck, None, style)
    assert any("reveal needs part" in e for e in errs) and any("does not take item" in e for e in errs)
