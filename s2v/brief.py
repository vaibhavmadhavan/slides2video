"""`s2v brief <role> <unit>`: deterministic brief files for subagents (roles.md §1 "Briefs, not chat")."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import config
from .digest import digest_slice
from .util import atomic_write_text, dump_yaml, estimate_tokens, read_json, read_yaml, sha256_text

CATALOGUE = config.DOCS_DIR / "scene_catalogue.md"
GUIDE = config.DOCS_DIR / "narration_guide.md"
HELPERS_PYI = Path(__file__).with_name("helpers.pyi")


def _sections(path: Path, level: int) -> dict[str, str]:
    """Splits a markdown file at headings of `level` (## = 2). Key = heading text."""
    text = path.read_text()
    out: dict[str, str] = {}
    pat = re.compile(rf"^{'#' * level} (.+)$", re.M)
    ms = list(pat.finditer(text))
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        # stop at the next heading of a higher level too
        nxt = re.search(rf"^#{{1,{level - 1}}} ", text[m.end():end], re.M)
        out[m.group(1).strip()] = text[m.start(): m.end() + nxt.start() if nxt else end].rstrip()
    return out


def catalogue_slice(numbers: list[str], types: list[str] = ()) -> str:
    secs = _sections(CATALOGUE, 2)
    parts = []
    for n in numbers:
        key = next((k for k in secs if k.startswith(f"{n}.")), None)
        if key and n != "5":
            parts.append(secs[key])
    if types:
        tsecs = _sections(CATALOGUE, 3)
        for t in types:
            k = f"type: {t}"
            if k in tsecs:
                parts.append(tsecs[k])
    return "\n\n".join(parts)


def guide_slice() -> str:
    secs = _sections(GUIDE, 2)
    return "\n\n".join(v for k, v in secs.items() if re.match(r"[1-6]\.", k))


def _budget(ws, scene_ids: list[str] = ()) -> str:
    st = ws.state()
    style = ws.style()
    left = style.budgets.deck_tokens - st.budget.deck_tokens_used
    if scene_ids:
        per = [style.budgets.scene_tokens - st.budget.scene_tokens.get(s, 0) for s in scene_ids]
        return f"{min(left, sum(per))} tokens for this unit ({left} left for the deck)"
    return f"{left} tokens left for the deck"


def _slide_data(deck, slides: list[int], notes: bool = True) -> str:
    out = []
    for n in slides:
        s = deck.slide(n)
        d = {"slide": n, "title": s.title,
             "text": [{"id": t.id, "text": t.text, "level": t.level} for t in s.text],
             "equations": [{"id": e.id, "latex": e.latex, "compiles": e.compiles} for e in s.equations],
             "tables": [{"id": t.id, "rows": t.rows} for t in s.tables],
             "figures": [{"id": i.id, "kind": i.kind, "description": i.description} for i in s.images
                         if i.description or i.kind != "picture"]}
        if notes and s.notes:
            d["notes"] = s.notes
        d = {k: v for k, v in d.items() if v not in ([], None, "")}
        out.append(dump_yaml(d).rstrip())
    return "\n---\n".join(out)


def _write(ws, role: str, unit: str, task: str, reference: str, inp: str, output: str, budget: str) -> Path:
    body = (f"# Brief: {role} / {unit}\n\n## Task\n{task.strip()}\n\n## Reference\n{reference.strip() or 'none'}\n\n"
            f"## Input\n{inp.strip()}\n\n## Output\n{output.strip()}\n\n## Budget\n{budget}\n")
    path = ws.brief_path(role, unit)
    atomic_write_text(path, body)
    return path


def brief_hash(path: Path) -> str:
    return sha256_text(path.read_text())[:16]


def cmd(ws, sub: str) -> str:
    """Validator command with the subcommand first, so `Bash(s2v validate:*)` permissions match."""
    return f"s2v {sub} --deck {ws.deck}"


# ---------------------------------------------------------------- roles

PLAN_EXAMPLE = """schema_version: 1
deck: {deck}
approved: null
sections:
  - {{id: sec01, title: "Introduction", scenes: [deck_title]}}
  - {{id: sec02, title: "How a particle moves", scenes: [velocity_update]}}
scenes:
  - id: deck_title
    section: sec01
    slides: [1]
    type: title
    goal: "Know what the lecture covers."
    diagram: none
    custom: false
    camera: [{{move: WIDE}}]
  - id: velocity_update
    section: sec02
    slides: [12, 13]
    type: equation_derivation
    goal: "See how each velocity term pulls the particle."
    diagram: none
    custom: false
    continuity: {{uses: []}}
    camera: [{{move: WIDE}}, {{move: PUSH IN, target_hint: "social term"}}]
    notes_for_writer: "Stress that the random factors change every step."
skipped:
  - {{slide: 31, reason: "Reading list"}}
lexicon_suggestions: []
"""


def brief_planner(ws, notes: str | None = None) -> Path:
    deck = ws.deck_data()
    style = ws.style()
    groups = sorted({(s.step_group or s.repeat_group, s.idx) for s in deck.slides if s.step_group or s.repeat_group})
    gtxt = {}
    for g, i in groups:
        gtxt.setdefault(g, []).append(i)
    inp = (f"Custom limit: at most {style.planner.custom_max_fraction:.0%} of scenes.\n"
           f"Groups (gN = step group -> one stepper; rN = repeat-title run -> one build): "
           + (", ".join(f"{g}: slides {v}" for g, v in gtxt.items()) or "none")
           + f"\nHidden slides (never plan them): {[s.idx for s in deck.slides if s.hidden] or 'none'}\n\n"
           + "### digest.md\n" + ws.digest_md.read_text())
    role = "planner"
    task = "Plan the video for this deck: group slides into scenes and sections, choose scene types."
    if notes is not None and ws.plan_path.exists():
        role = "planner_revision"
        task = "Apply the operator's notes to the current plan. Change nothing else."
        inp += "\n\n### Current plan.yaml\n" + ws.plan_path.read_text() + "\n\n### Operator notes\n" + notes
    out = (f"Write `{ws.rel(ws.plan_path)}` (relative to {ws.root}) in exactly this format, without beats:\n"
           f"```yaml\n{PLAN_EXAMPLE.format(deck=ws.deck)}```\n"
           f"Validator: `{cmd(ws, f'validate plan')}`")
    return _write(ws, role, "deck", task, catalogue_slice(["1"]), inp, out, _budget(ws))


SCRIPT_EXAMPLE = """schema_version: 1
section: {sec}
scenes:
  {scene}:
    beats:
      - text: "Each particle updates its velocity using four ingredients."
        source: slide
        slides: [12]
      - text: "Inertia here means the particle keeps some of the speed it already has."
        source: added
        why: restatement
        slides: [12]
lexicon_suggestions: [{{word: "argmax", say: "arg max"}}]
notes_to_operator: []
"""


def _prev_last_beat(plan, section: str) -> str | None:
    idx = [s.id for s in plan.sections].index(section)
    for ps in reversed(plan.sections[:idx]):
        for sid in reversed(ps.scenes):
            b = plan.scene(sid).beats
            if b:
                return b[-1].text
    return None


def script_section_input(ws, plan, deck, section: str) -> str:
    """One section's input block: plan excerpt plus full slide content (the digest truncates bullets)."""
    sec = next(s for s in plan.sections if s.id == section)
    scenes, slides = [], []
    for sid in sec.scenes:
        d = plan.scene(sid).model_dump(mode="json", by_alias=True, exclude={"beats", "fallback"})
        scenes.append(d)
        slides += d["slides"]
    return (f"## Section {sec.id}: {sec.title}\n### Scenes (plan excerpt)\n{dump_yaml(scenes)}"
            f"### Slides (full content, with speaker notes)\n```yaml\n{_slide_data(deck, slides, notes=True)}\n```")


def batch_unit(names: list[str]) -> str:
    """Unit name for a batch of sections or scenes: `sec01+sec02`. `unit_parts` splits it again."""
    return "+".join(names)


def unit_parts(name: str) -> list[str]:
    return [x for x in name.split("+") if x]


def brief_scriptwriter(ws, sections: str | list[str]) -> Path:
    """One call for one or more sections (option B: fewer, bigger calls)."""
    plan = ws.plan()
    deck = ws.deck_data()
    sections = unit_parts(sections) if isinstance(sections, str) else list(sections)
    first = sections[0]
    prev_last = _prev_last_beat(plan, first)
    scene_ids = [sid for sec in plan.sections if sec.id in sections for sid in sec.scenes]
    inp = (f"Sections in this brief: {', '.join(sections)} (write them in this order; each section's first beat "
           f"may link from the previous section's last beat).\n"
           f"Last beat before {first}: {prev_last or 'none (this is the first section)'}\n\n"
           + "\n\n".join(script_section_input(ws, plan, deck, sec) for sec in sections))
    sec0 = next(s for s in plan.sections if s.id == first)
    paths = ", ".join(f"`{ws.rel(ws.script_path(sec))}`" for sec in sections)
    out = (f"Write one file per section: {paths} (relative to {ws.root}). Format of each:\n```yaml\n"
           f"{SCRIPT_EXAMPLE.format(sec=first, scene=sec0.scenes[0])}```\n"
           "Write all the files first (several Write calls in one turn), then validate them in one command.\n"
           f"Validator: `{cmd(ws, 'check-script --section ' + ','.join(sections))}`")
    task = ("Write the narration beats for every scene in this section." if len(sections) == 1 else
            f"Write the narration beats for every scene in these {len(sections)} sections.")
    return _write(ws, "scriptwriter", batch_unit(sections), task, guide_slice(), inp, out, _budget(ws, scene_ids))


def _beats_with_durations(ws, scene) -> str:
    d = ws.durations()
    rows = []
    for i, b in enumerate(scene.beats):
        secs = d.beats[b.id].seconds if d and b.id in d.beats else None
        rows.append(f"- {b.id} ({secs:.2f} s): {b.text}" if secs is not None else f"- {b.id}: {b.text}")
    return "\n".join(rows)


def spec_scene_input(ws, plan, deck, sid: str) -> str:
    sc = plan.scene(sid)
    pre = ws.prefill_path(sid)
    cam = ", ".join(f"{c.move}" + (f" ({c.target_hint})" if c.target_hint else "") for c in sc.camera) or "none"
    redo = ws.state().extra.get("redo_notes", {}).get(sid)
    return (f"### Scene {sid} ({sc.type})\nGoal: {sc.goal}\nCamera hints: {cam}\n"
            + (f"Operator note (redo): {redo}\n" if redo else "")
            + f"Beats with durations:\n{_beats_with_durations(ws, sc)}\n\n"
            f"Pre-filled spec ({ws.rel(pre)}):\n```yaml\n{pre.read_text() if pre.exists() else ''}```\n"
            f"Slide data:\n```yaml\n{_slide_data(deck, sc.slides, notes=False)}\n```")


def brief_specwriter(ws, unit: str, scene_ids: list[str]) -> Path:
    """One call for the model-written scenes of one or more sections (`unit` is `sec01+sec03`)."""
    plan = ws.plan()
    deck = ws.deck_data()
    types = sorted({plan.scene(s).type for s in scene_ids})
    blocks = [spec_scene_input(ws, plan, deck, sid) for sid in scene_ids]
    out = ("For each scene write `specs/<scene>.yaml` (relative to " + str(ws.root) + "), starting from its pre-fill.\n"
           "Paths: " + ", ".join(ws.rel(ws.spec_path(s)) for s in scene_ids) + "\n"
           "Write all the specs first (several Write calls in one turn), then validate them in one command.\n"
           f"Validator: `{cmd(ws, 'validate spec --scene ' + ','.join(scene_ids))}`")
    return _write(ws, "specwriter", unit, "Write the scene specs for these scenes.",
                  catalogue_slice(["2", "3", "4"], types), "\n\n".join(blocks), out, _budget(ws, scene_ids))


def brief_repair(ws, scene_id: str, error: str, tier: str) -> Path:
    plan = ws.plan()
    sc = plan.scene(scene_id)
    spec_text = ws.spec_path(scene_id).read_text() if ws.spec_path(scene_id).exists() else ""
    inp = (f"Scene {scene_id} ({sc.type}). Beats with durations:\n{_beats_with_durations(ws, sc)}\n\n"
           f"### Spec ({ws.rel(ws.spec_path(scene_id))})\n```yaml\n{spec_text}```\n\n### Error\n{error}")
    ref = catalogue_slice(["4"], [sc.type])
    if sc.type == "custom":
        ref = catalogue_slice(["2", "3", "7"]) + "\n\n### helpers.pyi\n```python\n" + HELPERS_PYI.read_text() + "```"
        inp += f"\n\n### Scene code ({ws.rel(ws.scene_py(scene_id))})\n```python\n" + \
            (ws.scene_py(scene_id).read_text() if ws.scene_py(scene_id).exists() else "") + "```"
    val = "validate custom" if sc.type == "custom" else "validate spec"
    out = (f"Fix `{ws.rel(ws.spec_path(scene_id))}`" + (f" / `{ws.rel(ws.scene_py(scene_id))}`" if sc.type == "custom" else "")
           + f" (relative to {ws.root}) in place.\nValidator: `{cmd(ws, f'{val} --scene {scene_id}')}`"
           + (f", then layout lint: `{cmd(ws, f'lint --scene {scene_id}')}`" if sc.type != "custom" else ""))
    return _write(ws, "repair", f"{scene_id}__{tier}", "Fix this scene so the check passes. Change only what the error requires.",
                  ref, inp, out, _budget(ws, [scene_id]))


def brief_coder(ws, scene_id: str) -> Path:
    plan = ws.plan()
    deck = ws.deck_data()
    sc = plan.scene(scene_id)
    pre = ws.prefill_path(scene_id)
    spec = read_yaml(pre) if pre.exists() else {}
    redo = ws.state().extra.get("redo_notes", {}).get(scene_id)
    inp = (f"Scene {scene_id}. Class name: {spec.get('class')}. Goal: {sc.goal}\n"
           + (f"Operator note (redo): {redo}\n" if redo else "")
           +
           f"Brief for the motion: {spec.get('brief', sc.goal)}\n\nBeats with durations (index: text):\n"
           + "\n".join(f"{i}: {line[2:]}" for i, line in enumerate(_beats_with_durations(ws, sc).splitlines()))
           + f"\n\nSlide data:\n```yaml\n{_slide_data(deck, sc.slides, notes=False)}\n```\n\n"
             f"Spec envelope to write unchanged (except objects you want lint to know about):\n```yaml\n"
             f"{pre.read_text() if pre.exists() else ''}```")
    ref = catalogue_slice(["2", "3", "7"]) + "\n\n### helpers.pyi\n```python\n" + HELPERS_PYI.read_text() + "```"
    out = (f"Write `{ws.rel(ws.scene_py(scene_id))}` and `{ws.rel(ws.spec_path(scene_id))}` (relative to {ws.root}).\n"
           f"Validator: `{cmd(ws, f'validate custom --scene {scene_id}')}`")
    return _write(ws, "coder", scene_id, "Write the Manim scene class for this custom scene.", ref, inp, out,
                  _budget(ws, [scene_id]))


CLAIMS_EXAMPLE = '{"schema_version": 1, "items": [{"beat": "velocity_update.b02", "verdict": "ok", "rewrite": null, "note": "", "escalate": false}]}'
VISUAL_EXAMPLE = '{"schema_version": 1, "items": [{"scene": "swarm_demo", "beat": "swarm_demo.b02", "kind": "ok", "note": ""}]}'


def brief_reviewer_claims(ws, only: list[str] | None = None, escalate: bool = False) -> Path:
    from .review import added_beats
    plan = ws.plan()
    deck = ws.deck_data()
    blocks = []
    for sc, b in added_beats(plan):
        if only is not None and b.id not in only:
            continue
        i = [x.id for x in sc.beats].index(b.id)
        ctx = [x for x in sc.beats[max(0, i - 2): i + 3] if x.source == "slide"]
        slides = []
        for n in b.slides or sc.slides:
            s = deck.slide(n)
            slides.append(f"slide {n} {s.title}: " + " / ".join(t.text for t in s.text)
                          + (" | equations: " + "; ".join(e.latex for e in s.equations) if s.equations else "")
                          + (f" | notes: {s.notes}" if s.notes else ""))
        blocks.append(f"### {b.id} (why: {b.why})\nBeat: {b.text}\nNeighbouring slide beats:\n"
                      + "\n".join(f"- {x.text}" for x in ctx) + "\nSlides:\n" + "\n".join(slides))
    path = ws.review_dir / "claims.json"
    out = (f"Write `{ws.rel(path)}` (relative to {ws.root}); keep existing items for other beats"
           + (" and replace the items for these beats" if escalate else "") + f". Format:\n```json\n{CLAIMS_EXAMPLE}\n```\n"
           f"Validator: `{cmd(ws, f'validate review --which claims')}`")
    unit = "escalate" if escalate else "claims"
    return _write(ws, "reviewer_escalate" if escalate else "reviewer_claims", unit,
                  "Give a verdict for each added beat below.", "", "\n\n".join(blocks) or "none", out, _budget(ws))


def brief_reviewer_visual(ws, scene_ids: list[str]) -> Path:
    plan = ws.plan()
    blocks = []
    for sid in scene_ids:
        sc = plan.scene(sid)
        blocks.append(f"### {sid}\nGoal: {sc.goal}\nContact sheet: {ws.contact_dir / (sid + '.png')}\nBeats:\n"
                      + "\n".join(f"- {b.id}: {b.text}" for b in sc.beats))
    path = ws.review_dir / "visual.json"
    out = (f"Write `{ws.rel(path)}` (relative to {ws.root}). Format:\n```json\n{VISUAL_EXAMPLE}\n```\n"
           f"Validator: `{cmd(ws, f'validate review --which visual')}`")
    return _write(ws, "reviewer_visual", "visual", "Review these contact sheets (open each image).", "",
                  "\n\n".join(blocks), out, _budget(ws, scene_ids))


VISION_EXAMPLE = ('{"schema_version": 1, "slide": 12, "text": ["missing line"], "equations": [{"latex": "x_{t+1} = x_t + v_t"}],'
                  ' "tables": [], "figures": [{"description": "Swarm of dots converging on a minimum."}], "illegible": []}')


def brief_reader(ws, batch: str, slides: list[int]) -> Path:
    deck = ws.deck_data()
    blocks = []
    for n in slides:
        s = deck.slide(n)
        blocks.append(f"### Slide {n}\nImage: {ws.p(s.thumb) if s.thumb else '(no image rendered)'}\n"
                      f"Already extracted:\n```yaml\n{_slide_data(deck, [n], notes=False)}\n```")
    out = (f"For each slide write `ingest/vision/<NNN>.json` (3-digit slide number, relative to {ws.root}). Format:\n"
           f"```json\n{VISION_EXAMPLE}\n```\n"
           "Open the images several at a time (parallel Read calls), write all the files, then validate them in one "
           f"command.\nValidator: `{cmd(ws, 'validate vision --slide ' + ','.join(map(str, slides)))}`")
    return _write(ws, "reader", batch, "Read what extraction missed on these slides (open each image).", "",
                  "\n\n".join(blocks), out, _budget(ws))


def brief_tokens(path: Path) -> int:
    return estimate_tokens(path.read_text())
