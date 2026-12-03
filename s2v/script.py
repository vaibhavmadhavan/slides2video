"""S4 script: `s2v check-script` (narration_guide.md §9) and `s2v merge-script`."""
from __future__ import annotations

import re

from pydantic import ValidationError

from . import config
from .cache import Manifest
from .contracts.plan import Beat, Plan, Script
from .util import hash_obj, read_yaml, sha256_file, words

BANNED_CHARS = set("$\\_^{}=+<>≤≥∑∫∇∈|~*#@`[]")
BANNED_PHRASES = ["as you can see", "on this slide", "in this video", "amazing", "simply", "basically",
                  "let's dive in", "lets dive in", "let us dive in"]
WARN_PHRASES = [r"\bjust\b"]
GREEK = set("αβγδεζηθικλμνξοπρστυφχψωΓΔΘΛΞΠΣΦΨΩ")


def beat_issues(text: str) -> tuple[list[str], list[str]]:
    errs, warns = [], []
    n = len(words(text))
    if n < config.BEAT_WORDS_MIN or n > config.BEAT_WORDS_MAX:
        errs.append(f"{n} words (allowed {config.BEAT_WORDS_MIN}-{config.BEAT_WORDS_MAX})")
    elif n > config.BEAT_WORDS_WARN:
        warns.append(f"{n} words (aim for at most {config.BEAT_WORDS_WARN})")
    bad = sorted({c for c in text if c in BANNED_CHARS or c in GREEK or ord(c) in range(0x2200, 0x2300)})
    if bad:
        errs.append("banned characters " + " ".join(bad) + " (say maths in words)")
    low = text.lower()
    for p in BANNED_PHRASES:
        if re.search(r"\b" + re.escape(p) + r"\b", low):
            errs.append(f"banned phrase '{p}'")
    for p in WARN_PHRASES:
        if re.search(p, low):
            warns.append(f"filler word '{p.strip(chr(92) + 'b')}'")
    if "..." in text or "…" in text:
        errs.append("pause markers ('…') are added by code")
    return errs, warns


def check_scene_beats(scene, beats, wpm: float = config.WPM_ESTIMATE) -> tuple[list[str], list[str]]:
    errs, warns = [], []
    pre = f"{scene.id}"
    short = scene.type in config.INTRO_TYPES
    lo, hi = (1, 3) if short else (config.SCENE_BEATS_MIN, config.SCENE_BEATS_MAX)
    if not lo <= len(beats) <= hi:
        errs.append(f"{pre}: {len(beats)} beats (allowed {lo}-{hi} for {scene.type})")
    n_added = 0
    for i, b in enumerate(beats):
        bp = f"{pre}.b{i:02d}"
        e, w = beat_issues(b.text)
        errs += [f"{bp}: {x}" for x in e]
        warns += [f"{bp}: {x}" for x in w]
        if b.source == "added":
            n_added += 1
            if not b.why:
                errs.append(f"{bp}: added beat needs why (bridge | intuition | example | restatement)")
        elif b.why:
            warns.append(f"{bp}: why is only for added beats")
        if not b.slides and scene.slides:
            errs.append(f"{bp}: slides is empty")
        for s in b.slides:
            if s not in scene.slides:
                errs.append(f"{bp}: slide {s} is not in scene {scene.id} {scene.slides}")
        if i and b.source == "added" and beats[i - 1].source == "added" and \
                "bridge" not in (b.why, beats[i - 1].why):
            errs.append(f"{bp}: two added beats in a row (allowed only if one is a bridge)")
    if beats and not short and n_added / len(beats) > config.ADDED_MAX_SCENE + 1e-9:
        errs.append(f"{pre}: {n_added}/{len(beats)} added beats exceed {config.ADDED_MAX_SCENE:.0%}")
    if short and n_added > 1:
        errs.append(f"{pre}: at most one added beat in a {scene.type} scene")
    secs = sum(len(words(b.text)) for b in beats) / wpm * 60
    if not short and beats and not config.SCENE_SECONDS_MIN <= secs <= config.SCENE_SECONDS_MAX:
        warns.append(f"{pre}: estimated {secs:.0f} s (aim for {config.SCENE_SECONDS_MIN}-{config.SCENE_SECONDS_MAX} s)")
    covered = {s for b in beats for s in b.slides}
    missing = [s for s in scene.slides if s not in covered]
    if missing:
        warns.append(f"{pre}: no beat is tagged with slide(s) {missing}")
    return errs, warns


def check_script_data(data, plan: Plan) -> tuple[Script | None, list[str], list[str]]:
    try:
        script = Script.model_validate(data)
    except ValidationError as e:
        return None, [".".join(map(str, x["loc"])) + ": " + x["msg"] for x in e.errors()], []
    errs, warns = [], []
    sec = next((s for s in plan.sections if s.id == script.section), None)
    if sec is None:
        return script, [f"section {script.section} is not in plan.yaml"], []
    for sid in sec.scenes:
        if sid not in script.scenes:
            errs.append(f"scene {sid} of {sec.id} has no beats")
    for sid, sc in script.scenes.items():
        if sid not in sec.scenes:
            errs.append(f"scene {sid} is not in section {sec.id}")
            continue
        e, w = check_scene_beats(plan.scene(sid), sc.beats)
        errs += e
        warns += w
    # deck-wide added share: this section's beats plus every other section's merged beats
    total = added = 0
    for sc in plan.scenes:
        bs = script.scenes[sc.id].beats if sc.id in script.scenes else sc.beats
        total += len(bs)
        added += sum(1 for b in bs if b.source == "added")
    if total and added / total > config.ADDED_MAX_DECK + 1e-9:
        msg = f"deck: {added}/{total} added beats exceed {config.ADDED_MAX_DECK:.0%}"
        merged_all = all(sc.beats or sc.id in script.scenes for sc in plan.scenes)
        (errs if merged_all else warns).append(msg)
    for s in script.lexicon_suggestions:
        if bool(s.say) == bool(s.ipa):
            errs.append(f"lexicon suggestion {s.word}: give exactly one of say / ipa")
    return script, errs, warns


def check_script(ws, section: str) -> tuple[list[str], list[str]]:
    path = ws.script_path(section)
    if not path.exists():
        return [f"{ws.rel(path)} does not exist"], []
    _, e, w = check_script_data(read_yaml(path), ws.plan())
    return e, w


def check_plan_beats(plan: Plan) -> tuple[list[str], list[str]]:
    """Runs the same checks over beats already merged into plan.yaml (operator edits)."""
    errs, warns = [], []
    for sc in plan.scenes:
        if sc.beats:
            e, w = check_scene_beats(sc, sc.beats)
            errs += e
            warns += w
    return errs, warns


# ---------------------------------------------------------------- merge

def section_key(ws, plan: Plan, section_id: str) -> str:
    """S4 cache key: its scenes minus beats, its slides' digest entries and notes, guide + brief version."""
    from .digest import digest_slice
    sec = next(s for s in plan.sections if s.id == section_id)
    scenes = []
    slides: list[int] = []
    for sid in sec.scenes:
        d = plan.scene(sid).model_dump(mode="json", by_alias=True)
        d.pop("beats", None)
        d.pop("fallback", None)
        scenes.append(d)
        slides += d["slides"]
    deck = ws.deck_data()
    notes = {i: deck.slide(i).notes for i in slides}
    return Manifest.key(config.NARRATION_GUIDE_VERSION + "/" + config.BRIEF_VERSIONS["scriptwriter"],
                        {"scenes": scenes, "digest": digest_slice(ws, slides), "notes": notes})


def merge_scripts(ws) -> list[str]:
    """Merges script/<sec>.yaml files whose content changed since their last merge into plan.yaml."""
    plan = ws.plan()
    man = Manifest(ws)
    merged = []
    for sec in plan.sections:
        path = ws.script_path(sec.id)
        if not path.exists():
            continue
        fh = sha256_file(path)
        entry = man.get(f"S4/merge/{sec.id}")
        if entry and entry.get("file_hash") == fh:
            continue
        script = Script.model_validate(read_yaml(path))
        for sid, ss in script.scenes.items():
            try:
                sc = plan.scene(sid)
            except KeyError:
                continue
            sc.beats = [Beat(id=f"{sid}.b{i:02d}", text=b.text, source=b.source, slides=b.slides, why=b.why)
                        for i, b in enumerate(ss.beats)]
        known = {s.word for s in plan.lexicon_suggestions}
        for s in script.lexicon_suggestions:
            if s.word not in known:
                plan.lexicon_suggestions.append(s)
                known.add(s.word)
        man.put(f"S4/merge/{sec.id}", hash_obj(fh), [ws.rel(path)], file_hash=fh,
                notes_to_operator=script.notes_to_operator)
        merged.append(sec.id)
    if merged:
        ws.save_plan(plan)
        man.save()
    return merged


def renumber_beats(plan: Plan) -> None:
    for sc in plan.scenes:
        for i, b in enumerate(sc.beats):
            b.id = f"{sc.id}.b{i:02d}"


def notes_to_operator(ws) -> list[str]:
    man = Manifest(ws)
    out = []
    for unit, e in sorted(man.units("S4/merge/").items()):
        out += [f"{unit.split('/')[-1]}: {n}" for n in e.get("notes_to_operator", [])]
    return out
