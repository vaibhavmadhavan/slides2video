import copy

from conftest import PLAN, SCRIPTS
from s2v.contracts.plan import Plan
from s2v.plan import plan_hash, validate_plan_data
from s2v.script import beat_issues, check_script_data
from s2v.voice import apply_lexicon
from s2v.contracts.style import Lexicon


def test_plan_valid(ws, style):
    plan, errs, _ = validate_plan_data(copy.deepcopy(PLAN), ws.deck_data(), style)
    assert errs == [] and plan is not None


def test_plan_missing_slide(ws, style):
    p = copy.deepcopy(PLAN)
    p["skipped"] = []
    _, errs, _ = validate_plan_data(p, ws.deck_data(), style)
    assert any("9" in e for e in errs)


def test_plan_hidden_slide_rejected(ws, style):
    p = copy.deepcopy(PLAN)
    p["scenes"][1]["slides"] = [2, 4]
    _, errs, _ = validate_plan_data(p, ws.deck_data(), style)
    assert errs


def test_plan_custom_limit(ws, style):
    p = copy.deepcopy(PLAN)
    p["scenes"][1].update(type="custom", custom=True)
    _, errs, _ = validate_plan_data(copy.deepcopy(p), ws.deck_data(), style)
    assert errs == []                      # one custom scene is always allowed
    p["scenes"][3].update(type="custom", custom=True)
    _, errs, _ = validate_plan_data(p, ws.deck_data(), style)
    assert any("custom" in e for e in errs)


def test_plan_bad_camera_move(ws, style):
    p = copy.deepcopy(PLAN)
    p["scenes"][0]["camera"] = [{"move": "DOLLY ZOOM"}]
    _, errs, _ = validate_plan_data(p, ws.deck_data(), style)
    assert errs


def test_plan_hash_ignores_beats_and_approval():
    a = Plan.model_validate(copy.deepcopy(PLAN))
    b = copy.deepcopy(PLAN)
    b["lexicon_suggestions"] = [{"word": "PSO", "say": "P S O"}]
    b["scenes"][0]["beats"] = [{"id": "deck_title.b00", "text": "Hello there everyone and welcome.",
                                "source": "slide", "slides": [1]}]
    assert plan_hash(a) == plan_hash(Plan.model_validate(b))
    c = copy.deepcopy(PLAN)
    c["scenes"][0]["goal"] = "Something else."
    assert plan_hash(a) != plan_hash(Plan.model_validate(c))


def test_beat_rejects_symbols_and_banned_phrases():
    errs, _ = beat_issues("So x_t equals x plus v right here.")
    assert errs
    errs, _ = beat_issues("As you can see, the particle moves forward each step.")
    assert errs
    errs, warns = beat_issues("The new position is the old position plus the new velocity.")
    assert errs == []


def test_beat_word_limits():
    errs, _ = beat_issues("Too short.")
    assert errs
    errs, _ = beat_issues(" ".join(["word"] * 31) + ".")
    assert errs


def test_script_ok():
    plan = Plan.model_validate(copy.deepcopy(PLAN))
    _, errs, _ = check_script_data(copy.deepcopy(SCRIPTS["sec01"]), plan)
    assert errs == []


def test_script_added_fraction():
    plan = Plan.model_validate(copy.deepcopy(PLAN))
    s = copy.deepcopy(SCRIPTS["sec02"])
    s["scenes"]["position_update"]["beats"].pop()   # 1 added of 3 > 30%
    _, errs, _ = check_script_data(s, plan)
    assert any("added" in e for e in errs)


def test_script_added_needs_why():
    plan = Plan.model_validate(copy.deepcopy(PLAN))
    s = copy.deepcopy(SCRIPTS["sec02"])
    del s["scenes"]["position_update"]["beats"][0]["why"]
    _, errs, _ = check_script_data(s, plan)
    assert errs


def test_script_unknown_scene():
    plan = Plan.model_validate(copy.deepcopy(PLAN))
    s = copy.deepcopy(SCRIPTS["sec01"])
    s["scenes"]["nope"] = s["scenes"]["why_swarms"]
    _, errs, _ = check_script_data(s, plan)
    assert errs


def test_merge_assigns_ids(planned):
    plan = planned.plan()
    ids = [b.id for b in plan.scene("why_swarms").beats]
    assert ids == [f"why_swarms.b{i:02d}" for i in range(5)]
    assert plan.approved and plan.approved.plan_hash


def test_lexicon():
    lex = Lexicon.model_validate({"schema_version": 1, "entries": {
        "PSO": {"say": "P S O"}, "Kokoro": {"ipa": "kˈOkəɹO"}}})
    assert apply_lexicon("PSO is neat; PSOs too", lex) == "P S O is neat; PSOs too"
    assert apply_lexicon("Kokoro speaks", lex) == "[Kokoro](/kˈOkəɹO/) speaks"
    assert apply_lexicon("Kokoro speaks", lex, engine="say") == "Kokoro speaks"


def test_voice_stale_when_voice_settings_change(planned, monkeypatch):
    import numpy as np
    import yaml
    import s2v.voice
    from s2v.orchestrator import voice_stale
    from s2v.voice import run_voice
    monkeypatch.setattr(s2v.voice, "synth_kokoro",
                        lambda text, lang, voice, speed: np.full(24000, 0.2, dtype=np.float32))
    assert voice_stale(planned)
    run_voice(planned, log=lambda *a: None)
    assert not voice_stale(planned)
    st = yaml.safe_load(planned.style_path.read_text())
    st["voice"]["speed"] = 1.1
    planned.style_path.write_text(yaml.safe_dump(st))
    assert voice_stale(planned)



def test_plan_rejects_oversized_table_build(ws, style):
    from s2v.util import atomic_write_json
    deck = ws.deck_data()
    t = deck.slide(5).tables[0]
    t.rows = [["a", "b", "c"]] * 12
    p = copy.deepcopy(PLAN)
    _, errs, _ = validate_plan_data(p, deck, style)
    assert any("table_build limit" in e for e in errs)
