"""`s2v next` / `s2v record` / `s2v run --until`: Python decides, Claude does (roles.md §4).

`next_step` inspects the workspace and returns exactly one instruction:
  RUN <command>                         run it (or let `s2v run` do it)
  SPAWN <agent> <brief> unit=<u> [model=<tier>] [parallel]   one line per subagent
  GATE <1|2> <summary path>             stop for the operator
  STOP <reason>                         report and stop
  DONE <paths>
"""
from __future__ import annotations

import json
import math
import shlex
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config, metrics
from .cache import Manifest
from .contracts.runtime import Unit
from .util import S2VError, atomic_write_json, atomic_write_text, now_iso, read_json, sha256_file, sha256_text


@dataclass
class Step:
    kind: str
    lines: list[str] = field(default_factory=list)
    command: list[str] | None = None        # RUN: argv after `s2v`

    def render(self) -> str:
        if self.kind == "RUN":
            return "RUN s2v " + shlex.join(self.command)
        return "\n".join(self.lines) if self.lines else self.kind


def _run(ws, *args) -> Step:
    return Step("RUN", command=["--deck", ws.deck, *args])


def _spawn_lines(ws, items: list[tuple[str, Path, str, str | None]]) -> Step:
    """items: (agent, brief path, unit, model)."""
    st = ws.state()
    max_par = ws.style().budgets.max_parallel_agents
    items = items[:max_par]
    lines = []
    for agent, brief, unit, model in items:
        u = st.units.get(unit) or Unit()
        u.status, u.brief = "spawned", str(brief)
        u.brief_hash = replay_hash(ws, brief)
        u.spawned_at = time.time()
        if model:
            u.tier = model
        st.units[unit] = u
        line = f"SPAWN {agent} {brief} unit={unit}" + (f" model={model}" if model else "")
        if len(items) > 1:
            line += " parallel"
        lines.append(line)
    ws.save_state(st)
    return Step("SPAWN", lines)


def replay_hash(ws, brief: Path) -> str:
    text = Path(brief).read_text().replace(str(ws.root), "<WS>").replace(str(ws.root.resolve()), "<WS>")
    return sha256_text(text)[:16]


def _unit(st, name) -> Unit:
    return st.units.get(name) or Unit()


def chunk_by_cost(names: list[str], cost: dict[str, int], cap: int) -> list[list[str]]:
    """Splits names, in order, into as few groups as fit under `cap` (whole deck, else halves, thirds, …),
    balanced so the last group is not a stub. A single name over the cap gets a group of its own."""
    if not names:
        return []
    total = sum(cost[n] for n in names)
    k = max(1, math.ceil(total / cap))
    target = total / k
    out, cur, acc = [], [], 0
    for n in names:
        c = cost[n]
        if cur and (acc + c > cap or (acc + c / 2 > target and len(out) < k - 1)):
            out.append(cur)
            cur, acc = [], 0
        cur.append(n)
        acc += c
    out.append(cur)
    return out


def _batched(items: list[tuple[str, str | None]], cost: dict[str, int], cap: int) -> list[tuple[list[str], str | None]]:
    """items: (name, model) in order. Groups names with the same model, then chunks each group by cost."""
    out = []
    for model in dict.fromkeys(m for _, m in items):
        names = [n for n, m in items if m == model]
        out += [(chunk, model) for chunk in chunk_by_cost(names, cost, cap)]
    return out


# ---------------------------------------------------------------- next

def next_step(ws) -> Step:
    from .brief import (batch_unit, brief_coder, brief_planner, brief_reader, brief_reviewer_claims,
                        brief_reviewer_visual, brief_scriptwriter, brief_specwriter, script_section_input,
                        spec_scene_input)
    from .util import estimate_tokens
    from .digest import digest_key
    from .ingest import ingest_key, pending_vision
    from .plan import gate1_status, gate1_summary, plan_hash, validate_plan
    from .review import claims_status, review_hash, visual_status
    from .script import section_key

    st = ws.state()
    style = ws.style()
    man = Manifest(ws)

    if st.budget.deck_tokens_used > style.budgets.deck_tokens:
        return Step("STOP", [f"STOP budget: deck used {st.budget.deck_tokens_used} tokens of "
                             f"{style.budgets.deck_tokens} (raise budgets.deck_tokens in style.yaml to continue)"])

    # S1 ingest
    if not man.fresh("S1/deck", ingest_key(ws)):
        return _run(ws, "ingest")
    deck = ws.deck_data()
    pend = pending_vision(deck)
    if pend:
        have = [n for n in pend if (ws.vision_dir / f"{n:03d}.json").exists()]
        if have:
            return _run(ws, "ingest", "--merge-vision")
        items, gave_up = [], []
        for k, i in enumerate(range(0, len(pend), config.READER_BATCH)):
            batch = pend[i:i + config.READER_BATCH]
            unit = f"vision/b{batch[0]:03d}"
            u = _unit(st, unit)
            if u.status == "failed":
                if u.tier == "opus":
                    gave_up += batch
                    continue
                items.append(("s2v-reader", brief_reader(ws, unit.split("/")[1], batch), unit, "opus"))
            else:
                items.append(("s2v-reader", brief_reader(ws, unit.split("/")[1], batch), unit, None))
        if gave_up and not items:
            return _run(ws, "ingest", "--give-up-vision", ",".join(map(str, gave_up)))
        if items:
            return _spawn_lines(ws, items)

    # S2 digest
    if not man.fresh("S2/digest", digest_key(deck)):
        return _run(ws, "digest")

    # S3 plan + Gate 1
    if not ws.plan_path.exists():
        u = _unit(st, "plan")
        if u.status == "failed":
            if u.tier == "opus":
                return Step("STOP", ["STOP planner failed: " + (u.note or "see plan validator output")])
            return _spawn_lines(ws, [("s2v-planner", brief_planner(ws), "plan", "opus")])
        if u.status == "needs_operator":
            return Step("STOP", ["STOP needs_operator: plan: " + (u.note or "")])
        return _spawn_lines(ws, [("s2v-planner", brief_planner(ws), "plan", None)])
    ok, why = gate1_status(ws)
    dg = (man.get("S2/digest") or {}).get("digest_hash")
    stale = st.extra.get("plan_digest_hash") not in (None, dg) and not st.gates["gate1"].kept_stale
    if not ok or stale:
        p = ws.p("gate1.md")
        text = gate1_summary(ws)
        if stale and ok:
            text = ("NOTE: the digest changed since this plan was approved. Re-plan (planner revision) or keep it "
                    "with `s2v approve gate1 --keep`.\n" + text)
        atomic_write_text(p, text + "\n")
        return Step("GATE", [f"GATE 1 {p}"])

    plan = ws.plan()

    # S4 script
    items = []
    for sec in plan.sections:
        key = section_key(ws, plan, sec.id)
        e = man.get(f"S4/{sec.id}")
        if e and e.get("key") == key:
            continue
        scenes = [plan.scene(s) for s in sec.scenes]
        if not e and all(sc.beats for sc in scenes) and not ws.script_path(sec.id).exists():
            man.put(f"S4/{sec.id}", key, [])       # beats written by hand: keep them
            man.save()
            continue
        u = _unit(st, f"script/{sec.id}")
        if u.status == "failed":
            if u.tier == "opus":
                return Step("STOP", [f"STOP needs_operator: scriptwriter failed twice for {sec.id} "
                                     f"(check-script errors); edit {ws.rel(ws.script_path(sec.id))} or plan.yaml"])
            items.append((sec.id, "opus"))
        elif u.status == "needs_operator":
            return Step("STOP", [f"STOP needs_operator: {sec.id}: {u.note}"])
        else:
            items.append((sec.id, None))
    if items:
        deck_ = ws.deck_data()
        cost = {sid: estimate_tokens(script_section_input(ws, plan, deck_, sid)) for sid, _ in items}
        return _spawn_lines(ws, [("s2v-scriptwriter", brief_scriptwriter(ws, secs), "script/" + batch_unit(secs), m)
                                 for secs, m in _batched(items, cost, config.SCRIPT_BATCH_TOKENS)])
    for sec in plan.sections:
        p = ws.script_path(sec.id)
        e = man.get(f"S4/merge/{sec.id}")
        if p.exists() and (not e or e.get("file_hash") != sha256_file(p)):
            return _run(ws, "merge-script")
    missing = [sc.id for sc in plan.scenes if not sc.beats]
    if missing:
        return Step("STOP", [f"STOP scenes without beats: {', '.join(missing[:5])}"])

    # S5 voice
    if voice_stale(ws):
        return _run(ws, "voice")

    # S6 specs
    from .specs import spec_key
    from .specs.prefill import prefill
    stale_specs = []
    for sc in plan.scenes:
        spec, who = prefill(sc, deck, plan)
        key = spec_key(ws, sc, deck, style, who)
        e = man.get(f"S6/{sc.id}") or {}
        if e.get("key") != key:
            stale_specs.append(sc.id)
    if stale_specs:
        return _run(ws, "specs")
    items = []
    spec_need: dict[str, list[str]] = {}
    for sec in plan.sections:
        need = [s for s in sec.scenes if (man.get(f"S6/{s}") or {}).get("who") == "model"
                and not (man.get(f"S6/{s}") or {}).get("accepted") and not plan.scene(s).fallback]
        if need and _unit(st, f"specs/{sec.id}").status not in ("failed", "ok"):
            spec_need[sec.id] = need
    if spec_need:
        cost = {sec: sum(estimate_tokens(spec_scene_input(ws, plan, deck, s)) for s in need)
                for sec, need in spec_need.items()}
        for secs, _ in _batched([(sec, None) for sec in spec_need], cost, config.SPEC_BATCH_TOKENS):
            items.append(("s2v-specwriter", brief_specwriter(ws, batch_unit(secs), [s for sec in secs for s in spec_need[sec]]),
                          "specs/" + batch_unit(secs), None))
    for sc in plan.scenes:
        e = man.get(f"S6/{sc.id}") or {}
        if e.get("who") == "coder" and not e.get("accepted") and not sc.fallback:
            unit = f"custom/{sc.id}"
            if _unit(st, unit).status not in ("failed", "ok"):
                items.append(("s2v-coder", brief_coder(ws, sc.id), unit, None))
    if items:
        return _spawn_lines(ws, items)
    # scenes whose first attempt failed validation: repair ladder (one tier up from the writer)
    rep_items = []
    for sc in plan.scenes:
        e = man.get(f"S6/{sc.id}") or {}
        if e.get("who") in ("model", "coder") and not e.get("accepted") and not sc.fallback:
            step = _ladder_step(ws, st, sc.id, "mechanical" if e.get("who") == "model" else "judgement",
                                start_after="sonnet" if e.get("who") == "model" else "opus",
                                error=_spec_error(ws, sc.id))
            if isinstance(step, Step):
                return step
            if step:
                rep_items.append(step)
    if rep_items:
        return _spawn_lines(ws, rep_items)

    # S7 lint + draft
    failed_render = []
    for sc in plan.ordered_scenes():
        from .render import render_key
        if not ws.spec_path(sc.id).exists():
            return Step("STOP", [f"STOP no spec for {sc.id}"])
        u = _unit(st, f"render/{sc.id}")
        if u.status == "failed":
            failed_render.append(sc.id)
            continue
        if not man.fresh(f"S7/{sc.id}", render_key(ws, sc.id, "draft")):
            return _run(ws, "render")
        # the scene renders: an in-flight or failed repair for it is resolved (e.g. fixed by hand)
        r = st.units.get(f"repair/{sc.id}")
        if r is not None and r.status in ("spawned", "failed", "pending", "retrying"):
            r.status, r.attempt, r.note = "ok", 0, "resolved: scene renders"
            ws.save_state(st)
    rep_items = []
    for sid in failed_render:
        u = _unit(st, f"render/{sid}")
        if plan.scene(sid).fallback:
            return Step("STOP", [f"STOP fallback scene {sid} failed to render: {u.last_error}"])
        err = _render_error(ws, sid)
        if _latex_missing_error(err):
            # an environment problem no spec edit can fix: skip the repair ladder
            return _run(ws, "fallback", "--scene", sid, "--reason", "LaTeX not installed")
        step = _ladder_step(ws, st, sid, u.ladder or "mechanical", start_after=None, error=err)
        if isinstance(step, Step):
            return step
        if step:
            rep_items.append(step)
    if rep_items:
        return _spawn_lines(ws, rep_items)

    # S8 review
    missing, esc = claims_status(ws)
    if missing:
        if _unit(st, "review/claims").status == "failed":
            return Step("STOP", ["STOP reviewer failed; see review/claims.json validator errors"])
        return _spawn_lines(ws, [("s2v-reviewer", brief_reviewer_claims(ws), "review/claims", None)])
    if esc and _unit(st, "review/escalate").status not in ("ok", "failed"):
        return _spawn_lines(ws, [("s2v-reviewer", brief_reviewer_claims(ws, only=esc, escalate=True),
                                  "review/escalate", "opus")])
    vis = visual_status(ws)
    if vis and _unit(st, "review/visual").status not in ("ok", "failed"):
        from .local import enabled_model, local_visual_targets
        if enabled_model(ws, "vision") and local_visual_targets(ws):
            return _run(ws, "local-visual")
        vis = visual_status(ws)
    if vis and _unit(st, "review/visual").status not in ("ok", "failed"):
        return _spawn_lines(ws, [("s2v-reviewer", brief_reviewer_visual(ws, vis), "review/visual", None)])
    rh = review_hash(ws)
    if (man.get("S8/report") or {}).get("key") != rh or not ws.review_md.exists():
        return _run(ws, "review")

    # Gate 2
    g2 = st.gates["gate2"]
    if not g2.approved or g2.review_hash != rh:
        text = gate2_summary(ws)
        p = ws.p("gate2.md")
        atomic_write_text(p, text)
        return Step("GATE", [f"GATE 2 {p}"])

    # S9 final
    from .render import render_key
    for sc in plan.ordered_scenes():
        if not man.fresh(f"S9/{sc.id}", render_key(ws, sc.id, "final")):
            return _run(ws, "final")
    if not man.fresh("S9/assemble", assemble_key(ws)):
        return _run(ws, "final")
    return Step("DONE", [f"DONE {ws.final_dir / 'video.mp4'} {ws.final_dir / 'chapters.txt'} {ws.review_md}"])


def assemble_key(ws) -> str:
    man = Manifest(ws)
    plan = ws.plan()
    d = ws.durations()
    clips = [(man.get(f"S9/{sc.id}") or {}).get("key") for sc in plan.ordered_scenes()]
    style = ws.style()
    return Manifest.key(config.ASSEMBLY_VERSION, {"clips": clips, "audio": {k: v.audio for k, v in d.beats.items()},
                                                  "timing": style.timing.model_dump(), "audio_style": style.audio.model_dump()})


def gate2_summary(ws) -> str:
    text = ws.review_md.read_text() if ws.review_md.exists() else ""
    head = text.split("## Added claims")[0].strip()
    contact = ws.contact_dir / "contact_all.png"
    return (f"GATE 2: {ws.deck}\nContact sheet: {contact}\n\n{head}\n\n"
            "approve: s2v approve gate2 | s2v apply-review --accept-softens | edit beats in plan.yaml | "
            "s2v redo <scene> --note \"…\"\n")


def voice_stale(ws) -> bool:
    from .voice import apply_lexicon, audio_hash, kokoro_version, voice_block
    d = ws.durations()
    if d is None:
        return True
    plan = ws.plan()
    style = ws.style()
    lex = ws.lexicon()
    vb = voice_block(style)
    model = kokoro_version() if style.voice.engine == "kokoro" else "say"
    # a different engine, voice, speed or model re-voices everything
    v = d.voice
    if (v.engine, v.voice, float(v.speed), v.model) != (style.voice.engine, style.voice.voice,
                                                         float(style.voice.speed), model):
        return True
    for sc in plan.scenes:
        for b in sc.beats:
            e = d.beats.get(b.id)
            if e is None:
                return True
            want = audio_hash(apply_lexicon(b.text, lex, style.voice.engine), vb, model)
            # beats voiced by the fallback engine (Kokoro failed) are kept until the voice settings change
            if e.engine == style.voice.engine and not e.audio.endswith(f"{want}.wav"):
                return True
            if not ws.p(e.audio).exists():
                return True
    return False


def _spec_error(ws, scene_id: str) -> str:
    from .specs import validate_scene_spec
    errs, _ = validate_scene_spec(ws, scene_id)
    return "\n".join(errs[:15]) or "the spec writer could not produce a valid spec"


def _latex_missing_error(err: str) -> bool:
    from .ingest.latex import latex_available
    return not latex_available() and ("'latex'" in err or "'dvisvgm'" in err or "latex:" in err.lower())


def _render_error(ws, scene_id: str) -> str:
    lp = ws.lint_path(scene_id)
    if lp.exists():
        rep = read_json(lp)
        errs = [f"{i['rule']} {i.get('beat') or ''} {','.join(i.get('objects', []))}: {i['detail']}"
                for i in rep["issues"] if i["severity"] == "error"]
        return "\n".join(errs[:15])
    return _unit(ws.state(), f"render/{scene_id}").last_error or "render failed"


def _ladder_step(ws, st, scene_id: str, ladder: str, start_after: str | None, error: str):
    """Next repair spawn for a scene, a RUN fallback Step, or None when a repair is in flight."""
    from .brief import brief_repair
    unit = f"repair/{scene_id}"
    u = _unit(st, unit)
    tiers = list(config.LADDERS[ladder])
    if start_after in tiers:
        tiers = tiers[tiers.index(start_after) + 1:]
    elif start_after == "sonnet" and ladder == "mechanical":
        tiers = ["opus"]
    if u.status == "spawned":
        return None
    # a local model makes the first attempt when one passed its evaluation (agentic_plan.md §10)
    if ladder == "mechanical" and ws.plan().scene(scene_id).type != "custom" and \
            scene_id not in st.extra.get("local_repair", {}):
        from .local import enabled_model
        if enabled_model(ws, "repair"):
            return _run(ws, "local-repair", "--scene", scene_id)
    over_budget = st.budget.scene_tokens.get(scene_id, 0) >= ws.style().budgets.scene_tokens
    if u.attempt >= len(tiers) or over_budget:
        return _run(ws, "fallback", "--scene", scene_id,
                    "--reason", "scene budget exceeded" if over_budget else f"{ladder} ladder exhausted")
    tier = tiers[u.attempt]
    agent = "s2v-coder" if (ws.plan().scene(scene_id).type == "custom") else "s2v-repair"
    return (agent, brief_repair(ws, scene_id, error, tier), unit, tier)


# ---------------------------------------------------------------- record

STAGE_OF = {"vision": "S1", "plan": "S3", "script": "S4", "specs": "S6", "custom": "S6", "repair": "S6",
            "review": "S8"}
ROLE_OF = {"vision": "reader", "plan": "planner", "script": "scriptwriter", "specs": "specwriter",
           "custom": "coder", "repair": "repair", "review": "reviewer"}
DEFAULT_TIER = {"vision": "sonnet", "plan": "sonnet", "script": "sonnet", "specs": "sonnet", "custom": "opus",
                "review": "sonnet"}


BATCH_KINDS = ("script", "specs")          # units named `<kind>/<sec>+<sec>…` cover several sections
PROMOTABLE = ("plan", "script", "specs", "custom", "repair", "review")


def part_units(unit: str) -> list[str]:
    """`script/sec01+sec02` -> [script/sec01, script/sec02]; any other unit -> [unit]."""
    from .brief import unit_parts
    kind, _, name = unit.partition("/")
    if kind in BATCH_KINDS:
        return [f"{kind}/{p}" for p in unit_parts(name)]
    return [unit]


def _scenes_of_unit(ws, unit: str) -> list[str]:
    from .brief import unit_parts
    kind, _, name = unit.partition("/")
    if kind in ("custom", "repair"):
        return [name]
    if kind == "specs":
        plan = ws.plan()
        man = Manifest(ws)
        secs = unit_parts(name)
        return [s for sec in plan.sections if sec.id in secs for s in sec.scenes
                if (man.get(f"S6/{s}") or {}).get("who") == "model"]
    return []


def _fresh_outputs(ws, unit: str, since: float | None) -> bool:
    """True when the subagent wrote at least one of the unit's outputs during this attempt."""
    if since is None:
        return False
    return any(p.exists() and p.stat().st_mtime >= since - 1 for p in unit_outputs(ws, unit))


def post_check(ws, unit: str) -> list[str]:
    """Validates a unit's outputs after the subagent says ok. Returns errors."""
    from .ingest import pending_vision
    kind, _, name = unit.partition("/")
    if kind == "plan":
        from .plan import validate_plan
        _, errs, _ = validate_plan(ws)
        return errs
    if kind == "script":
        from .script import check_script
        errs, _ = check_script(ws, name)
        if not errs:
            from .script import section_key
            man = Manifest(ws)
            man.put(f"S4/{name}", section_key(ws, ws.plan(), name), [ws.rel(ws.script_path(name))])
            man.save()
        return errs
    if kind == "specs":
        from .specs import accept_spec
        errs = []
        for sid in _scenes_of_unit(ws, unit):
            ok, e = accept_spec(ws, sid)
            errs += [f"{sid}: {x}" for x in e]
        return errs
    if kind in ("custom", "repair"):
        sc = ws.plan().scene(name)
        if sc.type == "custom":
            from .render import validate_custom
            errs, _ = validate_custom(ws, name)
            if not errs:
                from .specs import accept_spec
                accept_spec(ws, name)
            return errs
        from .specs import accept_spec, validate_scene_spec
        errs, _ = validate_scene_spec(ws, name)
        if not errs:
            accept_spec(ws, name)
        return errs
    if kind == "review":
        from .review import validate_review
        return validate_review(ws, "visual" if name == "visual" else "claims")
    if kind == "vision":
        from .contracts import VisionSlide
        deck = ws.deck_data()
        errs = []
        for n in pending_vision(deck):
            p = ws.vision_dir / f"{n:03d}.json"
            if p.exists():
                try:
                    VisionSlide.model_validate(read_json(p))
                except Exception as e:
                    errs.append(f"slide {n}: {str(e)[:200]}")
        return errs
    return []


def record(ws, unit: str, status: str, retries: int, tokens: int, model: str | None = None,
           tokens_in: int | None = None, tokens_out: int | None = None, note: str | None = None,
           save_replay: Path | None = None, usage_pct_delta: float | None = None) -> str:
    """Records a subagent's result. The validators decide, not the subagent's claim:
    - a claimed `ok` whose outputs fail validation becomes `failed`;
    - a claimed `failed` / `needs_operator` whose outputs were written in this attempt and pass validation
      becomes `ok` (for instance a validator command was refused, but the file is right).
    A batch unit (`script/sec01+sec02`) is recorded per section, so retries and escalation stay per section."""
    st = ws.state()
    u = st.units.get(unit) or Unit()
    kind = unit.split("/")[0]
    tier = model or u.tier or DEFAULT_TIER.get(kind, "sonnet")
    parts = part_units(unit)
    batch = len(parts) > 1 or parts[0] != unit
    part_errs: dict[str, list[str]] = {}
    claimed = status
    if status == "ok" or (kind in PROMOTABLE and _fresh_outputs(ws, unit, u.spawned_at)):
        part_errs = {p: post_check(ws, p) for p in parts}
    errs = [e if len(parts) == 1 else f"{p.split('/', 1)[1]}: {e}" for p, es in part_errs.items() for e in es]
    if part_errs:
        if errs:
            status = "failed"           # the validators ran and found errors: the retry ladder handles it
            note = (note + "; " if note else "") + errs[0][:160]
        elif status != "ok":
            status = "ok"
            note = (note + "; " if note else "") + f"returned {claimed}, but its outputs pass validation"
    st = ws.state()  # post_check may have written state-affecting files
    u = st.units.get(unit) or u
    u.tokens += tokens
    u.tier = tier

    def _set(x: Unit, ok: bool, err: str | None):
        x.tier = tier
        if ok:
            x.status, x.last_error = "ok", None
        elif status == "needs_operator":
            x.status = "needs_operator"
        else:
            x.status = "failed"
            x.last_error = (err or note or "failed")[:300]
        x.note = note

    _set(u, status == "ok", errs[0] if errs else None)
    if kind == "repair":
        u.attempt += 1
        if status == "ok":
            # the repaired scene goes back to S7; the ladder position (attempt) is kept
            r = st.units.get(f"render/{unit.split('/')[1]}")
            if r:
                r.status = "pending"
            u.status = "pending"
    if batch:
        for p in parts:
            pu = st.units.get(p) or Unit()
            pe = part_errs.get(p)
            # a section whose own check passed is ok even if another section in the batch failed
            _set(pu, status == "ok" or (pe is not None and not pe), pe[0] if pe else None)
            st.units[p] = pu
        st.units.pop(unit, None)
    else:
        st.units[unit] = u
    st.budget.deck_tokens_used += tokens
    # scene budgets bound what one scene can spend on its own (repairs, custom code); the shared spec-writer
    # pass over many scenes counts against the deck budget only, or one batch would use up every scene's share
    scenes = [] if kind == "specs" else _scenes_of_unit(ws, unit)
    for s in scenes:
        st.budget.scene_tokens[s] = st.budget.scene_tokens.get(s, 0) + tokens // max(1, len(scenes))
    ws.save_state(st)
    metrics.append(ws, stage=STAGE_OF.get(kind, "S?"), unit=unit, role=ROLE_OF.get(kind, kind), model=tier,
                   tokens_in=tokens_in, tokens_out=tokens_out, tokens_total=tokens, retries=retries, tier=tier,
                   outcome={"ok": "ok", "failed": "failed", "needs_operator": "failed"}[status] if kind != "repair"
                   else ("ok" if status == "ok" else "escalated"), notes=note or "",
                   usage_pct_delta=usage_pct_delta)
    if save_replay and u.brief:
        save_recording(ws, unit, Path(u.brief), save_replay, tokens, status)
    if status == "failed":
        import os
        fail_dir = os.environ.get("S2V_FAILURES_DIR")
        if fail_dir and kind in ("specs", "repair", "custom"):
            _save_failure(ws, unit, Path(fail_dir), errs or [note or ""])
    return status + (f": {errs[0]}" if errs else "")


def _save_failure(ws, unit: str, out: Path, errs: list[str]) -> None:
    """evaluation.md §2: every spec that failed validation becomes a regression fixture."""
    for sid in _scenes_of_unit(ws, unit):
        p = ws.spec_path(sid)
        if p.exists():
            d = out / f"{ws.deck}__{sid}__{now_iso().replace(':', '')}"
            d.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, d / "spec.yaml")
            (d / "error.txt").write_text("\n".join(errs))


# ---------------------------------------------------------------- replay (evaluation.md §2)

def unit_outputs(ws, unit: str) -> list[Path]:
    kind, _, name = unit.partition("/")
    if kind == "plan":
        return [ws.plan_path]
    if kind == "script":
        from .brief import unit_parts
        return [ws.script_path(x) for x in unit_parts(name)]
    if kind == "specs":
        return [ws.spec_path(s) for s in _scenes_of_unit(ws, unit)]
    if kind in ("custom", "repair"):
        return [ws.spec_path(name)] + ([ws.scene_py(name)] if ws.scene_py(name).exists() else [])
    if kind == "review":
        return [ws.review_dir / ("visual.json" if name == "visual" else "claims.json")]
    if kind == "vision":
        return sorted(ws.vision_dir.glob("*.json"))
    return []


def save_recording(ws, unit: str, brief: Path, out_dir: Path, tokens: int, status: str) -> Path:
    h = replay_hash(ws, brief)
    d = Path(out_dir) / h
    d.mkdir(parents=True, exist_ok=True)
    files = []
    for p in unit_outputs(ws, unit):
        if p.exists():
            rel = ws.rel(p)
            (d / "files" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, d / "files" / rel)
            files.append(rel)
    atomic_write_json(d / "meta.json", {"unit": unit, "tokens": tokens, "status": status, "files": files})
    return d


def replay_spawn(ws, line: str, recordings: Path) -> str:
    parts = line.split()
    brief = Path(parts[2])
    unit = next(p.split("=", 1)[1] for p in parts if p.startswith("unit="))
    h = replay_hash(ws, brief)
    d = Path(recordings) / h
    if not (d / "meta.json").exists():
        raise S2VError(f"no recording for {unit} (brief hash {h}) in {recordings}")
    meta = read_json(d / "meta.json")
    for rel in meta["files"]:
        dst = ws.p(rel)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(d / "files" / rel, dst)
    return record(ws, unit, meta.get("status", "ok"), 0, int(meta.get("tokens", 0)))


def retry_unit(ws, unit: str) -> str:
    """Operator action: put a unit that stopped for the operator (or failed) back to pending, so the next
    `s2v next` spawns it again from its first tier."""
    st = ws.state()
    u = st.units.get(unit)
    if u is None:
        raise S2VError(f"no unit {unit}; see `s2v status`")
    if u.status not in ("needs_operator", "failed", "spawned"):
        raise S2VError(f"{unit} is {u.status}; only needs_operator, failed or spawned units can be retried")
    u.status, u.attempt, u.tier, u.note, u.last_error = "pending", 0, None, None, None
    ws.save_state(st)
    return f"{unit}: reset to pending; run `s2v next` to spawn it again"
