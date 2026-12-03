"""`s2v validate spec`: JSON Schema + semantic checks (refs, verbs, limits, timing)."""
from __future__ import annotations

import re
from typing import Any

import jsonschema

from .. import config
from ..contracts.spec import spec_schema
from ..ingest.latex import braces_balanced
from ..timing import action_verb, fit_scene
from ..util import words

_VALIDATOR = None


def schema_validator():
    global _VALIDATOR
    if _VALIDATOR is None:
        _VALIDATOR = jsonschema.Draft202012Validator(spec_schema())
    return _VALIDATOR


def verb_args(action: dict) -> tuple[str, dict]:
    verb = action_verb(action)
    a = action[verb]
    if a is None:
        return verb, {}
    if isinstance(a, (str, list)):
        return verb, {"target": a}
    if isinstance(a, dict):
        return verb, a
    return verb, {"target": a}


# verb: (required args, allowed args)   (scene_catalogue.md §4 verb table)
VERB_ARGS = {
    "write": ({"target"}, {"target"}),
    "fade_in": ({"target"}, {"target", "shift"}),
    "fade_out": ({"target"}, {"target"}),
    "highlight": ({"target"}, {"target", "style", "color", "label"}),
    "unhighlight": ({"target"}, {"target"}),
    "indicate": ({"target"}, {"target", "style"}),
    "transform": ({"from", "to"}, {"from", "to", "mode"}),
    "move": ({"target"}, {"target", "to", "scale"}),
    "zoom_image": ({"target", "region"}, {"target", "region"}),
    "reveal": ({"target", "part"}, {"target", "part"}),
    "step": ({"target", "to"}, {"target", "to"}),
    "plot": ({"target"}, {"target"}),
    "connect": ({"target"}, {"target"}),
    "set_value": ({"target", "value"}, {"target", "value"}),
    "clear": (set(), {"keep"}),
    "hold": (set(), set()),
}


def verb_arg_errors(verb: str, args: dict) -> list[str]:
    if verb not in VERB_ARGS:
        return []
    req, allowed = VERB_ARGS[verb]
    errs = []
    missing = sorted(req - set(args))
    unknown = sorted(set(args) - allowed)
    if missing:
        errs.append(f"{verb} needs {', '.join(missing)}")
    if unknown:
        errs.append(f"{verb} does not take {', '.join(unknown)} (allowed: {', '.join(sorted(allowed)) or 'none'})")
    if verb == "move" and not ({"to", "scale"} & set(args)):
        errs.append("move needs to or scale")
    return errs


def objects_by_id(spec: dict) -> dict[str, dict]:
    return {o["id"]: o for o in spec.get("objects", []) if isinstance(o, dict) and "id" in o}


def namespace(spec: dict) -> dict[str, str]:
    """Every id an action may refer to -> what it is."""
    ns: dict[str, str] = {}
    for o in spec.get("objects", []):
        ns[o["id"]] = o.get("kind", "?")
        for p in o.get("parts", []) or []:
            ns[p["id"]] = "part"
        for it in o.get("items", []) or []:
            if isinstance(it, dict) and "id" in it:
                ns[it["id"]] = "item"
        for r in o.get("regions", []) or []:
            ns[r["id"]] = "region"
    for u in (spec.get("continuity") or {}).get("uses", []):
        ns[u.get("as") or u["object"]] = "imported"
    return ns


def tex_concat_ok(obj: dict) -> bool:
    parts = obj.get("parts") or []
    if not parts:
        return True
    strip = lambda s: re.sub(r"\s+", "", s)
    return strip("".join(p["tex"] for p in parts)) == strip(obj["latex"])


def _safe_fn(expr: str) -> str | None:
    """Parses a plot function with SymPy (never eval). Returns an error message or None."""
    import sympy
    from sympy.parsing.sympy_parser import parse_expr, standard_transformations, implicit_multiplication_application
    if re.search(r"__|import|lambda|exec|eval|open|\bos\b|sys", expr):
        return f"fn {expr!r} contains forbidden tokens"
    try:
        e = parse_expr(expr, transformations=standard_transformations + (implicit_multiplication_application,),
                       local_dict={"x": sympy.Symbol("x"), "e": sympy.E, "pi": sympy.pi}, evaluate=True)
    except Exception as ex:
        return f"fn {expr!r} does not parse: {str(ex)[:80]}"
    free = {str(s) for s in e.free_symbols}
    if free - {"x"}:
        return f"fn {expr!r} has unknown symbols {sorted(free - {'x'})} (only x)"
    return None


def validate_spec_data(spec: Any, plan=None, deck=None, durations: dict[str, float] | None = None,
                       style=None, other_specs: dict[str, dict] | None = None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(spec, dict):
        return ["spec is not a mapping"], []
    for e in sorted(schema_validator().iter_errors(spec), key=lambda e: list(e.path)):
        loc = "/".join(str(p) for p in e.path) or "(root)"
        msg = e.message if len(e.message) < 160 else e.message[:160] + "…"
        errors.append(f"schema {loc}: {msg}")
    if errors:
        return errors, warnings

    typ = spec["type"]
    sid = spec["scene"]
    objs = objects_by_id(spec)
    ns = namespace(spec)
    beats = spec["beats"]

    # --- plan agreement
    scene = None
    if plan is not None:
        try:
            scene = plan.scene(sid)
        except KeyError:
            errors.append(f"scene {sid} is not in plan.yaml")
        if scene:
            expected_type = "fallback_slide" if scene.fallback else scene.type
            from ..ingest.latex import latex_available
            latex_fb = scene.type == "equation_derivation" and typ == "fallback_slide" and not latex_available()
            if typ != expected_type and not latex_fb:
                errors.append(f"type {typ} does not match plan type {expected_type}")
            extra = set(spec["slides"]) - set(scene.slides)
            if extra:
                errors.append(f"slides {sorted(extra)} are not in the plan scene {scene.slides}")
            ids = [b.id for b in scene.beats]
            got = [b["id"] for b in beats]
            if got != ids:
                errors.append(f"beat ids {got} must equal the plan's beats {ids} (same order)")

    # --- duplicate ids
    seen: dict[str, int] = {}
    for o in spec["objects"]:
        seen[o["id"]] = seen.get(o["id"], 0) + 1
        for p in (o.get("parts") or []) + (o.get("items") or []) + (o.get("regions") or []):
            seen[p["id"]] = seen.get(p["id"], 0) + 1
    for k, n in seen.items():
        if n > 1:
            errors.append(f"id {k} is used {n} times")

    # --- objects
    for o in spec["objects"]:
        k, oid = o["kind"], o["id"]
        if k == "tex":
            if not braces_balanced(o["latex"]):
                errors.append(f"{oid}: latex braces are not balanced")
            for p in o.get("parts") or []:
                if not braces_balanced(p["tex"]):
                    errors.append(f"{oid}.{p['id']}: part is not brace-balanced")
            if not tex_concat_ok(o):
                errors.append(f"{oid}: parts do not concatenate to latex (whitespace-insensitive)")
        pos = o.get("position")
        if isinstance(pos, dict) and "next_to" in pos and pos["next_to"] not in ns:
            errors.append(f"L6 {oid}: position next_to unknown id {pos['next_to']}")
        for ref_key in ("axes", "on", "from", "to"):
            if k in ("graph", "points", "tracker", "edge") and isinstance(o.get(ref_key), str) and o[ref_key] not in objs:
                errors.append(f"L6 {oid}: {ref_key} refers to unknown object {o[ref_key]}")
        if k == "group":
            for m in o["members"]:
                if m not in ns:
                    errors.append(f"L6 {oid}: member {m} unknown")
        if k == "bullets":
            n_items = len(o["items"])
            n_words = sum(len(words(i["text"])) for i in o["items"])
            pages = max(-(-n_items // config.LIMITS["bullets_per_page"]),
                        -(-n_words // config.LIMITS["words_visible"]))
            if pages > config.LIMITS["bullet_pages_warn"]:
                warnings.append(f"L4 {oid}: {n_items} items / {n_words} words need {pages} pages; consider re-planning")
        if k == "image":
            src = o["source"]
            if deck is not None and src.startswith("slide:"):
                n = int(src.split(":")[1])
                try:
                    if deck.slide(n).hidden:
                        errors.append(f"{oid}: slide {n} is hidden")
                except KeyError:
                    errors.append(f"{oid}: slide {n} does not exist")
            for r in o.get("regions") or []:
                b = r["box"]
                if isinstance(b, list):
                    if not (0 <= b[0] < b[2] <= 1 and 0 <= b[1] < b[3] <= 1):
                        errors.append(f"{oid}.{r['id']}: region box must be fractions x0<x1, y0<y1 in [0,1]")
                    elif b[2] - b[0] < config.LIMITS["region_min_width"]:
                        errors.append(f"{oid}.{r['id']}: region narrower than 5% of the image")
        if k == "table":
            rows = o.get("rows") or []
            cols = max([len(o.get("header") or [])] + [len(r) for r in rows])
            if len(rows) > config.LIMITS["table_rows"] or cols > config.LIMITS["table_cols"]:
                errors.append(f"{oid}: table {len(rows)}x{cols} exceeds 6x5 (use image_reveal)")
            for r in rows:
                for c in r:
                    if len(words(str(c))) > config.LIMITS["table_cell_words"]:
                        warnings.append(f"{oid}: cell '{str(c)[:30]}' has more than 6 words")
        if k == "graph":
            msg = _safe_fn(o["fn"])
            if msg:
                errors.append(f"{oid}: {msg}")
        if k == "points" and len(o["data"]) > config.LIMITS["plot_points"]:
            errors.append(f"{oid}: more than 200 points")
        if k == "node" and len(words(o["label"])) > config.LIMITS["diagram_label_words"]:
            errors.append(f"{oid}: node label over 4 words")
        if k == "code" and typ == "stepper" and len(o["lines"]) > config.LIMITS["stepper_code_lines"]:
            errors.append(f"{oid}: more than 14 code lines")

    # --- type limits
    kinds = [o["kind"] for o in spec["objects"]]
    if typ == "plot" and kinds.count("graph") > config.LIMITS["plot_graphs"]:
        errors.append("plot: more than 4 graphs")
    if typ == "diagram":
        if kinds.count("node") > config.LIMITS["diagram_nodes"]:
            errors.append("diagram: more than 12 nodes")
        if kinds.count("edge") > config.LIMITS["diagram_edges"]:
            errors.append("diagram: more than 20 edges")
    if typ == "equation_derivation" and kinds.count("tex") > config.LIMITS["eq_lines"]:
        errors.append("equation_derivation: more than 6 equation lines")
    if typ == "stepper":
        steps = spec.get("steps") or []
        if len(steps) > config.LIMITS["stepper_steps"]:
            errors.append("stepper: more than 12 steps (split the scene)")
        vars_ = {k for s in steps for k in (s.get("state") or {})}
        if len(vars_) > config.LIMITS["stepper_vars"]:
            errors.append("stepper: more than 8 state variables")
        ns_steps = [s["n"] for s in steps]
        if ns_steps != sorted(ns_steps) or len(set(ns_steps)) != len(ns_steps):
            errors.append("stepper: step numbers must be unique and increasing")
    if typ == "comparison":
        for o in spec["objects"]:
            if o["id"] in ("left", "right") and len(o.get("items") or []) > config.LIMITS["comparison_items"]:
                errors.append(f"comparison: {o['id']} has more than 5 items")
    if typ == "custom":
        if not spec.get("class"):
            errors.append("custom: class is required")
        if len(words(spec.get("brief", ""))) > config.LIMITS["custom_brief_words"]:
            errors.append("custom: brief over 80 words")
    if typ == "plot" and spec.get("illustrative") is None and any(k == "graph" for k in kinds):
        warnings.append("plot: set illustrative: true if the curve is a sketch, false if it is slide data")

    # --- actions
    allowed = config.TYPE_VERBS.get(typ, set(config.VERBS))
    zooms = 0
    step_ns = {s["n"] for s in spec.get("steps") or []}
    for bi, b in enumerate(beats):
        for ai, a in enumerate(b["do"]):
            where = f"beat {b['id']} action {ai}"
            vk = [k for k in a if k in config.VERBS]
            if len(vk) != 1:
                errors.append(f"{where}: needs exactly one verb, found {vk or 'none'}")
                continue
            verb, args = verb_args(a)
            if verb not in allowed:
                errors.append(f"{where}: verb {verb} is not allowed in {typ}")
            errors += [f"{where}: {e}" for e in verb_arg_errors(verb, args)]
            if ai == 0 and (a.get("at") is not None or a.get("with_prev")):
                errors.append(f"T2 {where}: the first action of a beat must start with the beat (no at / with_prev)")
            targets = args.get("target")
            targets = targets if isinstance(targets, list) else ([targets] if targets else [])
            for key in ("from", "to") if verb == "transform" else ():
                if args.get(key):
                    targets.append(args[key])
            if verb == "clear":
                targets = list(args.get("keep") or [])
            needs_target = verb not in ("hold", "clear")
            if needs_target and not targets:
                errors.append(f"{where}: {verb} needs a target")
            for t in targets:
                if not isinstance(t, str) or t not in ns:
                    errors.append(f"L6 {where}: unknown id {t!r}")
            if verb == "zoom_image":
                zooms += 1
                reg = args.get("region")
                if isinstance(reg, str) and ns.get(reg) != "region":
                    errors.append(f"L6 {where}: unknown region {reg!r}")
                elif isinstance(reg, list) and len(reg) == 4 and reg[2] - reg[0] < config.LIMITS["region_min_width"]:
                    errors.append(f"{where}: zoom region narrower than 5%")
            if verb == "reveal":
                part = str(args.get("part", ""))
                if not re.fullmatch(r"item:\d+|row:\d+|col:\d+|cell:\[\d+,\s*\d+\]|line:\d+|side:(left|right)", part):
                    errors.append(f"{where}: reveal part {part!r} must be item:N, row:N, col:N, cell:[r,c], line:N or side:left|right")
            if verb == "step" and step_ns and args.get("to") not in step_ns:
                errors.append(f"{where}: step to {args.get('to')} is not a defined step")
            if verb == "highlight" and args.get("style") not in (None, "box", "underline", "color"):
                errors.append(f"{where}: highlight style must be box, underline or color")
            if verb == "highlight" and args.get("color") and args["color"] not in config.PALETTE_ROLES:
                errors.append(f"{where}: color must be a palette role")
            if verb == "highlight" and args.get("label") and len(words(args["label"])) > 6:
                warnings.append(f"{where}: highlight label over 6 words")
            if verb == "move":
                to = args.get("to")
                if isinstance(to, str) and to not in config.ANCHORS and to not in ns:
                    errors.append(f"L6 {where}: move to unknown anchor or id {to!r}")
    if typ == "image_reveal" and zooms > config.LIMITS["image_zooms"]:
        errors.append(f"image_reveal: {zooms} zooms (max 4)")

    # --- camera
    per_beat: dict[int, int] = {}
    for c in spec.get("camera") or []:
        bi = c["beat"]
        per_beat[bi] = per_beat.get(bi, 0) + 1
        if bi >= len(beats):
            errors.append(f"camera beat {bi} is beyond the last beat {len(beats) - 1}")
        req = config.CAMERA_MOVES[c["move"]][1]
        tgt = c.get("target")
        if req == "required" and not tgt:
            errors.append(f"camera {c['move']} on beat {bi} needs a target")
        if req == "none" and tgt:
            errors.append(f"camera {c['move']} on beat {bi} takes no target")
        if tgt and tgt not in ns and tgt not in config.ANCHORS:
            errors.append(f"L6 camera target {tgt!r} on beat {bi} is unknown")
    for bi, n in per_beat.items():
        if n > 1:
            errors.append(f"beat {bi} has {n} camera moves (max 1)")

    # --- continuity
    for u in (spec.get("continuity") or {}).get("uses", []):
        if other_specs is not None:
            src = other_specs.get(u["scene"])
            if src is None:
                errors.append(f"L6 continuity: scene {u['scene']} has no spec")
            elif u["object"] not in (src.get("continuity") or {}).get("keep", []):
                errors.append(f"L6 continuity: {u['scene']}:{u['object']} is not in that scene's keep list")
    for k in (spec.get("continuity") or {}).get("keep", []):
        if k not in ns:
            errors.append(f"L6 continuity keep: unknown id {k}")

    # --- provenance (warning): equations should come from the slides
    if deck is not None and typ == "equation_derivation":
        known = set()
        for n in spec["slides"]:
            try:
                known |= {re.sub(r"\s+", "", e.latex) for e in deck.slide(n).equations}
            except KeyError:
                pass
        for o in spec["objects"]:
            if o["kind"] == "tex" and known and re.sub(r"\s+", "", o["latex"]) not in known:
                warnings.append(f"{o['id']}: latex is not verbatim from the slides; check it is faithful")

    # --- timing (T1) when durations are known
    if durations is not None and style is not None and not errors:
        ds = [durations.get(b["id"]) for b in beats]
        if all(d is not None for d in ds):
            fit = fit_scene(beats, ds, objs, spec.get("camera") or [], style.timing)
            for b, f in zip(beats, fit.beats):
                if f.overrun:
                    errors.append(f"T1 beat {b['id']}: actions need {f.needed:.2f} s at minimum run times, "
                                  f"beat has {f.duration:.2f} s; do less in this beat")
    return errors, warnings
