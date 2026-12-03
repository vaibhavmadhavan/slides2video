"""S3 plan: validation, Gate 1 hash and summary."""
from __future__ import annotations

from collections import Counter

from pydantic import ValidationError

from . import config
from .contracts.plan import Plan
from .util import hash_obj, now_iso, read_yaml, words


def plan_hash(plan: Plan) -> str:
    """Covers everything except approved, beats, lexicon_suggestions and pipeline-set fallbacks."""
    d = plan.model_dump(mode="json", by_alias=True)
    d.pop("approved", None)
    d.pop("lexicon_suggestions", None)
    for sc in d["scenes"]:
        sc.pop("beats", None)
        sc.pop("fallback", None)
    return hash_obj(d)


def validate_plan_data(data, deck, style) -> tuple[Plan | None, list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    try:
        plan = Plan.model_validate(data)
    except ValidationError as e:
        for err in e.errors():
            loc = ".".join(str(x) for x in err["loc"])
            errors.append(f"{loc}: {err['msg']}")
        return None, errors, warnings

    ids = [s.id for s in plan.scenes]
    for sid, n in Counter(ids).items():
        if n > 1:
            errors.append(f"scene id {sid} is used {n} times")
    sec_ids = [s.id for s in plan.sections]
    for sid, n in Counter(sec_ids).items():
        if n > 1:
            errors.append(f"section id {sid} is used {n} times")
    in_sections = Counter(x for sec in plan.sections for x in sec.scenes)
    for sid in ids:
        if in_sections[sid] != 1:
            errors.append(f"scene {sid} must be listed in exactly one section (found {in_sections[sid]})")
    for x in in_sections:
        if x not in ids:
            errors.append(f"section lists unknown scene {x}")
    for sc in plan.scenes:
        if sc.section not in sec_ids:
            errors.append(f"scene {sc.id}: section {sc.section} not defined")
        elif sc.id not in plan.sections[sec_ids.index(sc.section)].scenes:
            errors.append(f"scene {sc.id}: says section {sc.section} but is listed elsewhere")
        if sc.type == "custom" and not sc.custom:
            errors.append(f"scene {sc.id}: type custom needs custom: true")
        if sc.custom and sc.type != "custom":
            errors.append(f"scene {sc.id}: custom: true needs type: custom")
        if sc.diagram == "redraw" and sc.type not in config.REDRAW_TYPES:
            errors.append(f"scene {sc.id}: diagram: redraw needs type plot, diagram or custom")
        if sc.notes_for_writer and len(words(sc.notes_for_writer)) > 30:
            errors.append(f"scene {sc.id}: notes_for_writer is over 30 words")
        if sc.fallback:
            warnings.append(f"scene {sc.id}: fallback is set by the pipeline, not the planner")
        if not sc.slides and sc.type != "section_card":
            errors.append(f"scene {sc.id}: needs at least one slide")
        if sc.type in ("title", "image_reveal", "table_build", "diagram") and len(sc.slides) > 1:
            warnings.append(f"scene {sc.id}: {sc.type} usually covers one slide")
        for c in sc.continuity.uses:
            if c.scene not in ids:
                errors.append(f"scene {sc.id}: continuity uses unknown scene {c.scene}")
            elif ids.index(c.scene) > ids.index(sc.id):
                errors.append(f"scene {sc.id}: continuity uses later scene {c.scene}")

    if deck is not None:
        visible = {s.idx for s in deck.slides if not s.hidden}
        hidden = {s.idx for s in deck.slides if s.hidden}
        placed = Counter(i for sc in plan.scenes for i in sc.slides)
        placed.update(sk.slide for sk in plan.skipped)
        for i in sorted(visible):
            if placed[i] == 0:
                errors.append(f"slide {i} is in no scene and not in skipped")
            elif placed[i] > 1:
                errors.append(f"slide {i} is placed {placed[i]} times (scenes or skipped)")
        for i in placed:
            if i in hidden:
                errors.append(f"slide {i} is hidden and must not be planned")
            elif i not in visible:
                errors.append(f"slide {i} does not exist")
        # step groups should stay in one scene
        groups: dict[str, set[str]] = {}
        where = {i: sc.id for sc in plan.scenes for i in sc.slides}
        for s in deck.slides:
            if s.step_group and s.idx in where:
                groups.setdefault(s.step_group, set()).add(where[s.idx])
        for g, scs in groups.items():
            if len(scs) > 1:
                warnings.append(f"step group {g} is split across scenes {sorted(scs)}")
        if plan.scenes and plan.ordered_scenes()[0].type != "title":
            warnings.append("first scene is not a title scene")

    if deck is not None:
        for sc in plan.scenes:
            if sc.type != "table_build":
                continue
            for n_ in sc.slides:
                for t in deck.slide(n_).tables:
                    rows, cols = len(t.rows), max((len(r) for r in t.rows), default=0)
                    if rows > config.LIMITS["table_rows"] + 1 or cols > config.LIMITS["table_cols"]:
                        errors.append(f"scene {sc.id}: table {t.id} is {rows}x{cols}, over the table_build limit "
                                      f"({config.LIMITS['table_rows']} rows + header x {config.LIMITS['table_cols']} "
                                      "cols); use image_reveal with zoom")

    n = len(plan.scenes)
    n_custom = sum(1 for s in plan.scenes if s.custom)
    limit = style.planner.custom_max_fraction if style else 0.10
    if n and n_custom / n > limit + 1e-9 and n_custom > 1:
        errors.append(f"custom scenes {n_custom}/{n} = {n_custom / n:.0%} exceed the limit {limit:.0%}")
    for sec in plan.sections:
        if not 1 <= len(sec.scenes) <= 10:
            warnings.append(f"section {sec.id} has {len(sec.scenes)} scenes (3-10 is usual)")
    return plan, errors, warnings


def validate_plan(ws, path=None) -> tuple[Plan | None, list[str], list[str]]:
    path = path or ws.plan_path
    data = read_yaml(path)
    deck = ws.deck_data() if ws.deck_json.exists() else None
    return validate_plan_data(data, deck, ws.style())


def gate1_status(ws) -> tuple[bool, str]:
    """(approved and current, reason)."""
    plan = ws.plan()
    st = ws.state()
    g = st.gates.get("gate1")
    h = plan_hash(plan)
    if not plan.approved or not g or not g.approved:
        return False, "plan not approved"
    if plan.approved.plan_hash != h or g.plan_hash != h:
        return False, "plan changed since approval (scenes, slides, types or order)"
    return True, "approved"


def approve_gate1(ws, keep: bool = False) -> str:
    plan = ws.plan()
    h = plan_hash(plan)
    at = now_iso()
    from .contracts.plan import Approval
    plan.approved = Approval(at=at, plan_hash=h)
    ws.save_plan(plan)
    st = ws.state()
    st.gates["gate1"].approved = True
    st.gates["gate1"].plan_hash = h
    st.gates["gate1"].at = at
    if keep:
        from .cache import Manifest
        man = Manifest(ws)
        dg = man.get("S2/digest")
        st.gates["gate1"].kept_stale = True
        st.extra["plan_digest_hash"] = dg.get("digest_hash") if dg else None
    ws.save_state(st)
    return h


def gate1_summary(ws) -> str:
    plan = ws.plan()
    deck = ws.deck_data()
    _, errors, warnings = validate_plan(ws)
    n = len(plan.scenes)
    types = Counter(s.type for s in plan.scenes)
    n_custom = sum(1 for s in plan.scenes if s.custom)
    n_slides = len(deck.visible())
    est_sec = n_slides * config.SECONDS_PER_SLIDE_ESTIMATE
    est_tok = n_slides * config.TOKENS_PER_SLIDE_ESTIMATE
    lines = [f"GATE 1: plan for {plan.deck} ({n} scenes, {len(plan.sections)} sections, {n_slides} slides)",
             f"types: " + ", ".join(f"{t} {c}" for t, c in types.most_common()),
             f"custom: {n_custom}/{n} ({n_custom / max(1, n):.0%}, limit {ws.style().planner.custom_max_fraction:.0%})",
             f"skipped: " + (", ".join(f"{s.slide} ({s.reason})" for s in plan.skipped) or "none"),
             f"estimated length: ~{est_sec // 60} min {est_sec % 60:02d} s; estimated tokens: ~{est_tok // 1000}k",
             ""]
    for sec in plan.sections:
        lines.append(f"{sec.id} {sec.title}")
        for sid in sec.scenes:
            try:
                sc = plan.scene(sid)
            except KeyError:
                continue
            sl = ",".join(map(str, sc.slides)) or "-"
            lines.append(f"  {sc.id:<26} {sc.type:<20} [{sl}] {sc.goal[:60]}")
    if errors:
        lines.append(f"ERRORS ({len(errors)}): " + "; ".join(errors[:5]))
    if warnings:
        lines.append(f"warnings ({len(warnings)}): " + "; ".join(warnings[:3]))
    lines.append("approve: s2v approve gate1 | edit plan.yaml | ask for a planner revision")
    if len(lines) > 30:
        lines = lines[:28] + [f"… ({len(lines) - 29} more lines in plan.yaml)", lines[-1]]
    return "\n".join(lines)
