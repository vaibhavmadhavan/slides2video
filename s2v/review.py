"""S8 review: code checks (maths, lint), claim lists for the reviewer, review.md, check/apply."""
from __future__ import annotations

import json
import math

from . import config
from .cache import Manifest
from .contracts import Claims, LintReport, Visual
from .script import notes_to_operator
from .specs import load_specs
from .util import atomic_write_json, atomic_write_text, hash_obj, read_json, read_yaml


# ---------------------------------------------------------------- maths (F32)

def _parse(expr: str):
    import sympy
    from sympy.parsing.sympy_parser import (convert_xor, implicit_multiplication_application, parse_expr,
                                            standard_transformations)
    tr = standard_transformations + (implicit_multiplication_application, convert_xor)
    if "=" in expr and "==" not in expr:
        l, r = expr.split("=", 1)
        return sympy.Eq(parse_expr(l, transformations=tr), parse_expr(r, transformations=tr))
    return parse_expr(expr, transformations=tr)


def sympy_equivalent(a: str, b: str) -> str:
    """pass | fail | not_expressible for two consecutive derivation lines."""
    import sympy
    try:
        ea, eb = _parse(a), _parse(b)
    except Exception:
        return "not_expressible"
    try:
        da = ea.lhs - ea.rhs if isinstance(ea, sympy.Equality) else ea
        db = eb.lhs - eb.rhs if isinstance(eb, sympy.Equality) else eb
        if sympy.simplify(da - db) == 0:
            return "pass"
        if db != 0:
            q = sympy.simplify(da / db)
            if q.is_number and q != 0:
                return "pass"
        # numeric spot check catches cases simplify cannot close
        syms = sorted(da.free_symbols | db.free_symbols, key=str)
        if syms:
            import random
            rng = random.Random(0)
            ok = True
            for _ in range(5):
                vals = {s: rng.uniform(0.5, 2.0) for s in syms}
                va, vb = complex(da.subs(vals)), complex(db.subs(vals))
                if abs(va - vb) > 1e-6 * max(1, abs(va)):
                    ok = False
                    break
            if ok:
                return "pass"
        return "fail"
    except Exception:
        return "not_expressible"


def stepper_check(spec: dict) -> list[dict]:
    """Re-simulates `check.update` across consecutive steps (NumPy/SymPy)."""
    chk = spec.get("check")
    steps = spec.get("steps") or []
    if not chk or not chk.get("update"):
        return []
    import sympy
    tol = float(chk.get("tol", 1e-6))
    upd = chk["update"]
    if isinstance(upd, str):
        if "=" in upd:
            var, expr = [x.strip() for x in upd.split("=", 1)]
            upd = {var: expr}
        else:
            changing = [k for k in (steps[0].get("state") or {}) if len(steps) > 1 and
                        (steps[1].get("state") or {}).get(k) != steps[0]["state"].get(k)]
            if len(changing) != 1:
                return [{"check": "stepper update", "result": "not_expressible",
                         "note": "update has no target variable; write it as 'x = x + v'"}]
            upd = {changing[0]: upd}
    results = []
    for var, expr in upd.items():
        try:
            e = sympy.sympify(expr)
            f = sympy.lambdify(sorted(e.free_symbols, key=str), e, "numpy")
            names = [str(s) for s in sorted(e.free_symbols, key=str)]
        except Exception:
            results.append({"check": f"{var} = {expr}", "result": "not_expressible", "note": "cannot parse"})
            continue
        fails, checked = [], 0
        for a, b in zip(steps, steps[1:]):
            sa, sb = a.get("state") or {}, b.get("state") or {}
            if var not in sb or any(n not in sa for n in names):
                continue
            try:
                got = float(f(*[float(sa[n]) for n in names]))
            except Exception:
                continue
            checked += 1
            if not math.isclose(got, float(sb[var]), rel_tol=tol, abs_tol=tol):
                fails.append(f"step {b['n']}: expected {got:.6g}, slide says {sb[var]}")
        if checked == 0:
            results.append({"check": f"{var} = {expr}", "result": "not_expressible", "note": "no numeric steps"})
        else:
            results.append({"check": f"{var} = {expr}", "result": "fail" if fails else "pass",
                            "note": "; ".join(fails[:3])})
    return results


def maths_checks(ws) -> list[dict]:
    out = []
    for sid, spec in load_specs(ws).items():
        if spec.get("type") == "equation_derivation":
            lines = [o for o in spec.get("objects", []) if o.get("kind") == "tex"]
            for a, b in zip(lines, lines[1:]):
                if a.get("sympy") and b.get("sympy"):
                    out.append({"scene": sid, "check": f"{a['id']} -> {b['id']}",
                                "result": sympy_equivalent(a["sympy"], b["sympy"]), "note": ""})
                elif len(lines) > 1:
                    out.append({"scene": sid, "check": f"{a['id']} -> {b['id']}", "result": "not_expressible",
                                "note": "no sympy field"})
        elif spec.get("type") == "stepper":
            for r in stepper_check(spec):
                out.append({"scene": sid, **r})
    return out


# ---------------------------------------------------------------- reviewer inputs

def added_beats(plan) -> list:
    return [(sc, b) for sc in plan.ordered_scenes() for b in sc.beats if b.source == "added"]


def claims_key(ws) -> str:
    plan = ws.plan()
    deck = ws.deck_data()
    items = []
    for sc, b in added_beats(plan):
        items.append({"beat": b.id, "text": b.text,
                      "slides": [(n, deck.slide(n).title, [t.text for t in deck.slide(n).text], deck.slide(n).notes)
                                 for n in b.slides]})
    return Manifest.key(config.BRIEF_VERSIONS["reviewer_claims"], items)


def claims_status(ws) -> tuple[list[str], list[str]]:
    """(beat ids still needing a verdict, beat ids flagged escalate)."""
    plan = ws.plan()
    need = [b.id for _, b in added_beats(plan)]
    path = ws.review_dir / "claims.json"
    if not path.exists():
        return need, []
    claims = Claims.model_validate(read_json(path))
    have = {c.beat: c for c in claims.items}
    missing = [b for b in need if b not in have]
    esc = [c.beat for c in claims.items if c.escalate and c.beat in need]
    return missing, esc


def visual_targets(ws) -> list[str]:
    """Custom scenes and scenes whose lint had warnings or errors (F33)."""
    plan = ws.plan()
    out = []
    for sc in plan.ordered_scenes():
        lp = ws.lint_path(sc.id)
        rep = LintReport.model_validate(read_json(lp)) if lp.exists() else None
        if sc.type == "custom" and not sc.fallback:
            out.append(sc.id)
        elif rep and any(i.severity in ("warning", "error") and i.rule not in ("T1",) for i in rep.issues):
            out.append(sc.id)
    return [s for s in out if (ws.contact_dir / f"{s}.png").exists()]


def visual_status(ws) -> list[str]:
    targets = visual_targets(ws)
    path = ws.review_dir / "visual.json"
    done = set()
    if path.exists():
        done = {i.scene for i in Visual.model_validate(read_json(path)).items}
    # scenes a local vision model passed (review/visual_local.json) skip the Claude review
    lp = ws.review_dir / "visual_local.json"
    if lp.exists():
        done |= {i["scene"] for i in read_json(lp).get("items", []) if i.get("kind") == "ok"}
    return [t for t in targets if t not in done]


def validate_review(ws, which: str) -> list[str]:
    path = ws.review_dir / f"{which}.json"
    if not path.exists():
        return [f"{ws.rel(path)} does not exist"]
    try:
        data = read_json(path)
        model = Claims if which == "claims" else Visual
        obj = model.model_validate(data)
    except Exception as e:
        return [str(e)[:400]]
    errs = []
    if which == "claims":
        plan = ws.plan()
        known = {b.id: b for _, b in added_beats(plan)}
        for c in obj.items:
            if c.beat not in known:
                errs.append(f"{c.beat}: not an added beat")
            if c.verdict == "soften" and not c.rewrite:
                errs.append(f"{c.beat}: soften needs a rewrite")
            if c.rewrite:
                from .script import beat_issues
                e, _ = beat_issues(c.rewrite)
                errs += [f"{c.beat} rewrite: {x}" for x in e]
    else:
        plan = ws.plan()
        ids = {s.id for s in plan.scenes}
        for i in obj.items:
            if i.scene not in ids:
                errs.append(f"{i.scene}: unknown scene")
    return errs


# ---------------------------------------------------------------- review.md

def write_review(ws) -> str:
    plan = ws.plan()
    deck = ws.deck_data()
    claims = Claims.model_validate(read_json(ws.review_dir / "claims.json")) if (ws.review_dir / "claims.json").exists() else Claims()
    visual = Visual.model_validate(read_json(ws.review_dir / "visual.json")) if (ws.review_dir / "visual.json").exists() else Visual()
    verdict = {c.beat: c for c in claims.items}
    maths = maths_checks(ws)
    atomic_write_json(ws.review_dir / "maths.json", {"schema_version": 1, "items": maths})
    added = added_beats(plan)
    lint_errors = 0
    for sc in plan.scenes:
        lp = ws.lint_path(sc.id)
        if lp.exists():
            lint_errors += sum(1 for i in read_json(lp).get("issues", []) if i["severity"] == "error")
    # scenes shown as the slide because LaTeX is missing count as fallbacks too
    env_fb = {sc.id for sc in plan.scenes if not sc.fallback and ws.spec_path(sc.id).exists()
              and (read_yaml(ws.spec_path(sc.id)) or {}).get("type") == "fallback_slide"}
    fallbacks = [sc for sc in plan.scenes if sc.fallback or sc.id in env_fb]
    st = ws.state()
    decisions = []
    for sc, b in added:
        c = verdict.get(b.id)
        if c is None:
            decisions.append(f"- {b.id}: no verdict yet")
        elif c.verdict in ("wrong", "unsupported") or c.escalate:
            decisions.append(f"- {b.id} ({c.verdict}{', escalated' if c.escalate else ''}): \"{b.text}\" — {c.note}")
        elif c.verdict == "soften":
            decisions.append(f"- {b.id} (soften): \"{b.text}\" → \"{c.rewrite}\"")
    for m in maths:
        if m["result"] == "fail":
            decisions.append(f"- maths {m['scene']} {m['check']}: fail {m.get('note', '')}")
    for v in visual.items:
        if v.kind != "ok":
            decisions.append(f"- visual {v.scene} {v.beat or ''} ({v.kind}): {v.note}")
    notes = notes_to_operator(ws)
    for n in notes:
        decisions.append(f"- scriptwriter note: {n}")
    n_dec = sum(1 for _, b in added if (verdict.get(b.id) is None or verdict[b.id].verdict != "ok"
                                       or verdict[b.id].escalate))
    bad_maths = sum(1 for m in maths if m["result"] != "pass")
    lines = [f"# Review: {plan.deck}",
             f"Summary: {len(added)} added beats ({n_dec} need a decision), {bad_maths} maths checks failed or not "
             f"expressible, {len(fallbacks)} fallback{'s' if len(fallbacks) != 1 else ''}, {lint_errors} lint errors.",
             "", "## Decisions needed", *(decisions or ["none"]), "",
             "## Added claims", "| beat | text | slides | verdict | note |", "|---|---|---|---|---|"]
    for sc, b in added:
        c = verdict.get(b.id)
        lines.append(f"| {b.id} | {b.text} | {','.join(map(str, b.slides))} | "
                     f"{c.verdict if c else 'pending'} | {(c.note if c else '').replace('|', '/')} |")
    lines += ["", "## Maths checks", "| scene | check | result | note |", "|---|---|---|---|"]
    lines += [f"| {m['scene']} | {m['check']} | {m['result']} | {m.get('note', '')} |" for m in maths] or ["none"]
    lines += ["", "## Vision-read equations", "| slide | equation | compiles | slide image |", "|---|---|---|---|"]
    vrows = []
    for s in deck.slides:
        for e in s.equations:
            if e.source == "vision":
                vrows.append(f"| {s.idx} | `{e.latex}` | {e.compiles} | {s.thumb or ''} |")
    lines += vrows or ["none"]
    lines += ["", "## Illustrative visuals"]
    ill = [sid for sid, sp in load_specs(ws).items() if sp.get("illustrative")]
    lines += [f"- {s}" for s in ill] or ["none"]
    lines += ["", "## Fallbacks", "| scene | reason | attempts |", "|---|---|---|"]
    for sc in fallbacks:
        if sc.id in env_fb:
            lines.append(f"| {sc.id} | LaTeX not installed (shown as the slide; install BasicTeX to animate it) | 0 |")
            continue
        u = st.units.get(f"repair/{sc.id}") or st.units.get(f"render/{sc.id}")
        lines.append(f"| {sc.id} | {(u.last_error if u else '') or 'retry ladder exhausted'} | {u.attempt if u else ''} |")
    if not fallbacks:
        lines.append("none")
    lines += ["", "## Visual review"]
    claude_seen = {v.scene for v in visual.items}
    local = [i for i in read_json(ws.review_dir / "visual_local.json").get("items", [])
             if i["scene"] not in claude_seen] if (ws.review_dir / "visual_local.json").exists() else []
    lines += ([f"- {v.scene} {v.beat or ''}: {v.kind} {v.note}" for v in visual.items]
              + [f"- {i['scene']}: {i['kind']} (local {i.get('model', '')}) {i.get('note', '')}" for i in local]) or ["none"]
    text = "\n".join(lines) + "\n"
    atomic_write_text(ws.review_md, text)
    return text


def check_review(ws) -> list[str]:
    """N7 / AC5: every added beat in plan.yaml appears in review.md with a verdict."""
    plan = ws.plan()
    if not ws.review_md.exists():
        return ["review.md does not exist"]
    text = ws.review_md.read_text()
    missing = []
    claims = Claims.model_validate(read_json(ws.review_dir / "claims.json")) if (ws.review_dir / "claims.json").exists() else Claims()
    have = {c.beat for c in claims.items}
    for _, b in added_beats(plan):
        if b.id not in have:
            missing.append(f"{b.id}: no verdict")
        elif f"| {b.id} |" not in text:
            missing.append(f"{b.id}: not in review.md")
    return missing


def review_hash(ws) -> str:
    """What Gate 2 approves: every spec, every beat's audio and the claims."""
    plan = ws.plan()
    d = ws.durations()
    return hash_obj({"specs": load_specs(ws), "beats": [(b.id, b.text) for sc in plan.scenes for b in sc.beats],
                     "audio": {k: v.audio for k, v in d.beats.items()} if d else {},
                     "fallbacks": [sc.id for sc in plan.scenes if sc.fallback]})


def apply_review(ws, accept_softens: bool) -> list[str]:
    if not accept_softens:
        return []
    plan = ws.plan()
    claims = Claims.model_validate(read_json(ws.review_dir / "claims.json"))
    changed = []
    by = {c.beat: c for c in claims.items}
    for sc in plan.scenes:
        for b in sc.beats:
            c = by.get(b.id)
            if c and c.verdict == "soften" and c.rewrite and c.rewrite != b.text:
                b.text = c.rewrite
                changed.append(b.id)
    if changed:
        ws.save_plan(plan)
        for c in claims.items:
            if c.beat in changed:
                c.verdict, c.note = "ok", f"softened: {c.note}".strip()
                c.rewrite = None
        atomic_write_json(ws.review_dir / "claims.json", claims.model_dump(mode="json"))
    return changed
