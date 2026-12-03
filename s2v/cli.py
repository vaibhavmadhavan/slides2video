"""`s2v` command line: one subcommand per stage, plus next / record / run for the orchestrator (F38)."""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from . import config, metrics
from .util import S2VError, read_yaml


def _ws(args):
    from .workspace import find_workspace
    return find_workspace(getattr(args, "deck", None))


def _print_list(title: str, items: list[str], limit: int = 40) -> None:
    if items:
        print(title)
        for i in items[:limit]:
            print(f"  - {i}")
        if len(items) > limit:
            print(f"  … {len(items) - limit} more")


# ---------------------------------------------------------------- commands

def cmd_init(args):
    from .workspace import Workspace, deck_id_from_path
    src = Path(args.file)
    deck = args.deck or deck_id_from_path(src)
    ws = Workspace(deck)
    ws.init(src)
    print(f"workspace {ws.root} (deck id: {deck})")
    print(f"next: s2v --deck {deck} next")


def cmd_retry(args):
    from .orchestrator import retry_unit
    print(retry_unit(_ws(args), args.unit))
    return 0


def cmd_web(args):
    from .web import serve
    serve(args.port)


def cmd_doctor(args):
    from .doctor import run_doctor
    ok = run_doctor(fetch=args.fetch, render_test=not args.quick)
    return 0 if ok else 1


def cmd_ingest(args):
    from .ingest import merge_vision, run_ingest
    ws = _ws(args)
    if args.merge_vision:
        with metrics.stage(ws, "S1", "deck") as m:
            merged = merge_vision(ws)
            m["notes"] = f"merged vision for {len(merged)} slides"
        print(f"merged vision output for slides {merged}" if merged else "no vision output to merge")
        return 0
    if args.give_up_vision:
        deck = ws.deck_data()
        for n in [int(x) for x in args.give_up_vision.split(",") if x]:
            s = deck.slide(n)
            s.vision_pending = False
            s.confidence = "low"
        ws.save_deck(deck)
        from .ingest import write_coverage
        write_coverage(ws, deck, [f"vision read failed for slides {args.give_up_vision}; kept native extraction"])
        print(f"vision skipped for slides {args.give_up_vision} (confidence low)")
        return 0
    with metrics.stage(ws, "S1", "deck") as m:
        status, warnings = run_ingest(ws, force=args.force)
        m["outcome"] = "cached" if status == "cached" else "ok"
    for w in warnings:
        print(f"warning: {w}")
    deck = ws.deck_data()
    from .ingest import pending_vision
    pend = pending_vision(deck)
    print(f"ingest {status}: {len(deck.slides)} slides; {len(pend)} routed to vision; see {ws.rel(ws.coverage_md)}")
    return 0


def cmd_digest(args):
    from .digest import run_digest
    ws = _ws(args)
    with metrics.stage(ws, "S2", "deck") as m:
        status, over = run_digest(ws, force=args.force)
        m["outcome"] = "cached" if status == "cached" else "ok"
    print(f"digest {status}: {ws.rel(ws.digest_md)}")
    for idx, tok in over:
        print(f"  slide {idx}: ~{tok} tokens (budget {config.DIGEST_SLIDE_TOKENS})")
    return 0


def cmd_validate(args):
    ws = _ws(args)
    what = args.what
    errs, warns = [], []
    if what == "plan":
        from .plan import validate_plan
        _, errs, warns = validate_plan(ws)
    elif what == "spec":
        from .specs import validate_scene_spec
        if not args.scene:
            raise S2VError("--scene is required")
        for sid in _many(args.scene):
            e, w = validate_scene_spec(ws, sid)
            errs += [f"{sid}: {x}" for x in e] if "," in args.scene else e
            warns += [f"{sid}: {x}" for x in w] if "," in args.scene else w
    elif what == "custom":
        from .render import validate_custom
        errs, warns = validate_custom(ws, args.scene)
    elif what == "review":
        from .review import validate_review
        errs = validate_review(ws, args.which or "claims")
    elif what == "vision":
        from .ingest import pending_vision
        slides = [int(x) for x in _many(args.slide)] if args.slide else pending_vision(ws.deck_data())
        for n in slides:
            e, w = _validate_vision(ws, n)
            errs += e
            warns += [x for x in w if x not in warns]
    for w in warns:
        print(f"warning: {w}")
    if errs:
        for e in errs:
            print(f"error: {e}")
        print(f"FAILED ({len(errs)} errors)")
        return 1
    print("OK")
    return 0


def _many(v: str | None) -> list[str]:
    """`a,b,c` (or `a+b`) -> [a, b, c]: validators take several sections, scenes or slides in one call."""
    return [x for x in (v or "").replace("+", ",").split(",") if x.strip()]


def _validate_vision(ws, n: int) -> tuple[list[str], list[str]]:
    from .contracts import VisionSlide
    from .ingest.latex import check_compiles, normalize
    errs, warns = [], []
    p = ws.vision_dir / f"{n:03d}.json"
    if not p.exists():
        return [f"{ws.rel(p)} does not exist"], []
    try:
        v = VisionSlide.model_validate(json.loads(p.read_text()))
        if v.slide != n:
            errs.append(f"{ws.rel(p)}: slide is {v.slide}, expected {n}")
        res = check_compiles([normalize(e.latex) for e in v.equations])
        for e, ok in zip(v.equations, res):
            if ok is False:
                errs.append(f"slide {n}: equation does not compile: {e.latex}")
            elif ok is None:
                warns.append("LaTeX not installed: equations not compile-checked")
                break
    except Exception as e:
        errs = [f"slide {n}: {str(e)[:500]}"]
    return errs, warns


def cmd_gate(args):
    ws = _ws(args)
    if args.n == "1":
        from .plan import gate1_summary
        print(gate1_summary(ws))
    else:
        from .orchestrator import gate2_summary
        print(gate2_summary(ws))
    return 0


def cmd_approve(args):
    return approve_gate(_ws(args), args.gate, keep=args.keep)


def approve_gate(ws, gate: str, keep: bool = False) -> int:
    """Approve gate1 or gate2 for `ws`; prints the outcome. Shared by `s2v approve` and `s2v drive --auto-approve`."""
    if gate == "gate1":
        from .plan import approve_gate1, validate_plan
        _, errs, _ = validate_plan(ws)
        if errs:
            print("plan.yaml has errors; fix them before approving:")
            for e in errs[:20]:
                print(f"  - {e}")
            return 1
        h = approve_gate1(ws, keep=keep)
        st = ws.state()
        from .cache import Manifest
        st.extra["plan_digest_hash"] = (Manifest(ws).get("S2/digest") or {}).get("digest_hash")
        ws.save_state(st)
        print(f"gate 1 approved (plan {h[:12]})")
    else:
        from .review import check_review, review_hash
        missing = check_review(ws)
        if missing:
            print("review.md is incomplete:")
            for m in missing[:20]:
                print(f"  - {m}")
            return 1
        st = ws.state()
        st.gates["gate2"].approved = True
        st.gates["gate2"].review_hash = review_hash(ws)
        from .util import now_iso
        st.gates["gate2"].at = now_iso()
        ws.save_state(st)
        print("gate 2 approved")
    return 0


def cmd_check_script(args):
    from .script import check_plan_beats, check_script
    ws = _ws(args)
    if args.section:
        errs, warns = [], []
        secs = _many(args.section)
        for sec in secs:
            e, w = check_script(ws, sec)
            errs += [f"{sec}: {x}" for x in e] if len(secs) > 1 else e
            warns += [f"{sec}: {x}" for x in w] if len(secs) > 1 else w
    else:
        errs, warns = check_plan_beats(ws.plan())
    for w in warns:
        print(f"warning: {w}")
    for e in errs:
        print(f"error: {e}")
    print(f"FAILED ({len(errs)} errors)" if errs else "OK")
    return 1 if errs else 0


def cmd_merge_script(args):
    from .script import merge_scripts
    ws = _ws(args)
    with metrics.stage(ws, "S4", "merge"):
        merged = merge_scripts(ws)
    print(f"merged {', '.join(merged)} into plan.yaml" if merged else "nothing to merge")
    return 0


def cmd_voice(args):
    from .voice import run_voice, voice_check
    ws = _ws(args)
    if args.check:
        plan = ws.plan()
        items = voice_check([b.text for sc in plan.scenes for b in sc.beats], ws.lexicon())
        _print_list("review before synthesis (add lexicon entries where needed):", items, 200)
        if not items:
            print("nothing to check")
        return 0
    with metrics.stage(ws, "S5", "deck") as m:
        stats = run_voice(ws, only_scenes={args.scene} if args.scene else None)
        m["notes"] = json.dumps(stats)
    print(f"voice: {stats['synth']} synthesized, {stats['cached']} cached, {stats['fallback']} via fallback voice")
    return 0


def cmd_specs(args):
    from .specs import run_specs
    ws = _ws(args)
    with metrics.stage(ws, "S6", "deck") as m:
        res = run_specs(ws)
        m["notes"] = f"code {len(res['code'])}, model {len(res['model'])}, coder {len(res['coder'])}"
    st = ws.state()
    plan = ws.plan()
    for sid in res["model"]:
        sec = plan.section_of(sid).id
        for u in (f"specs/{sec}", f"repair/{sid}"):
            st.units.pop(u, None)
    for sid in res["coder"]:
        for u in (f"custom/{sid}", f"repair/{sid}"):
            st.units.pop(u, None)
    for sid in res["code"]:
        st.units.pop(f"render/{sid}", None)
    ws.save_state(st)
    print(f"specs: {len(res['code'])} written by code, {len(res['cached'])} cached, "
          f"{len(res['model'])} for the spec writer, {len(res['coder'])} custom")
    for sid, errs in res["invalid_code"]:
        print(f"  warning: code spec {sid} does not validate: {errs[0]}")
    return 0


def cmd_lint(args):
    from .render import lint_scene
    ws = _ws(args)
    rep = lint_scene(ws, args.scene)
    for i in rep.issues:
        print(f"{i.severity}: {i.rule} {i.beat or ''} {','.join(i.objects)} {i.detail}" + (f" [{i.autofix}]" if i.autofix else ""))
    print("OK" if rep.passed else "FAILED")
    return 0 if rep.passed else 1


def cmd_render(args):
    from .cache import Manifest
    from .render import draft_one
    ws = _ws(args)
    plan = ws.plan()
    man = Manifest(ws)
    scenes = [args.scene] if args.scene else [s.id for s in plan.ordered_scenes()]
    st = ws.state()
    failed = 0
    for sid in scenes:
        e = man.get(f"S6/{sid}") or {}
        if not e.get("accepted") and not plan.scene(sid).fallback:
            print(f"{sid}: spec not accepted yet; skipped")
            continue
        u = st.units.get(f"render/{sid}")
        if u and u.status == "failed" and not args.scene:
            continue
        t0 = time.time()
        with metrics.stage(ws, "S7", sid) as m:
            res = draft_one(ws, sid)
            m["outcome"] = {"ok": "ok", "cached": "cached", "failed": "failed"}[res["status"]]
            if res["status"] == "failed":
                m["notes"] = res.get("error", "")
        from .contracts.runtime import Unit
        st = ws.state()
        if res["status"] == "failed":
            failed += 1
            u = st.units.get(f"render/{sid}") or Unit()
            u.status, u.ladder, u.last_error = "failed", res["kind"], res.get("error")
            st.units[f"render/{sid}"] = u
            print(f"{sid}: FAILED ({res['kind']}) see {res.get('error')}")
        else:
            st.units[f"render/{sid}"] = Unit(status="ok")
            print(f"{sid}: {res['status']} ({time.time() - t0:.1f} s)")
        ws.save_state(st)
    return 1 if failed else 0


def cmd_fallback(args):
    from .specs import run_specs
    ws = _ws(args)
    plan = ws.plan()
    sc = plan.scene(args.scene)
    sc.fallback = "slide_image"
    ws.save_plan(plan)
    st = ws.state()
    from .contracts.runtime import Unit
    u = st.units.get(f"repair/{args.scene}") or Unit()
    u.status, u.last_error = "fallback", args.reason
    st.units[f"repair/{args.scene}"] = u
    st.units.pop(f"render/{args.scene}", None)
    ws.save_state(st)
    run_specs(ws)
    metrics.append(ws, stage="S7", unit=args.scene, role="code", outcome="fallback", notes=args.reason)
    print(f"{args.scene}: fallback to slide image + narration ({args.reason})")
    return 0


def cmd_redo(args):
    from .cache import Manifest
    ws = _ws(args)
    plan = ws.plan()
    sc = plan.scene(args.scene)
    sc.fallback = None
    ws.save_plan(plan)
    man = Manifest(ws)
    for u in (f"S6/{args.scene}", f"S7/{args.scene}", f"S9/{args.scene}"):
        man.drop(u)
    man.save()
    st = ws.state()
    for u in list(st.units):
        if u.endswith(f"/{args.scene}"):
            st.units.pop(u)
    sec = plan.section_of(args.scene).id
    st.units.pop(f"specs/{sec}", None)
    if args.note:
        st.extra.setdefault("redo_notes", {})[args.scene] = args.note
    ws.save_state(st)
    if ws.spec_path(args.scene).exists():
        ws.spec_path(args.scene).unlink()
    print(f"{args.scene}: will be re-specified" + (f" with note: {args.note}" if args.note else ""))
    return 0


def cmd_review(args):
    from .cache import Manifest
    from .render import contact_all
    from .review import review_hash, write_review
    ws = _ws(args)
    with metrics.stage(ws, "S8", "deck"):
        text = write_review(ws)
        contact_all(ws, [s.id for s in ws.plan().ordered_scenes()])
    man = Manifest(ws)
    man.put("S8/report", review_hash(ws), [ws.rel(ws.review_md)])
    man.save()
    print(text.splitlines()[1] if len(text.splitlines()) > 1 else text)
    print(f"see {ws.rel(ws.review_md)}")
    return 0


def cmd_check_review(args):
    from .review import check_review
    ws = _ws(args)
    missing = check_review(ws)
    _print_list("added beats without a verdict in review.md:", missing)
    print("OK" if not missing else f"FAILED ({len(missing)})")
    return 1 if missing else 0


def cmd_apply_review(args):
    from .review import apply_review
    ws = _ws(args)
    changed = apply_review(ws, args.accept_softens)
    print(f"rewrote {len(changed)} beats: {', '.join(changed)}" if changed else "nothing applied")
    return 0


def cmd_final(args):
    from .assemble import assemble
    from .cache import Manifest
    from .orchestrator import assemble_key
    from .render import final_one
    ws = _ws(args)
    st = ws.state()
    if not st.gates["gate2"].approved and not args.force:
        print("gate 2 is not approved (s2v approve gate2)")
        return 1
    loc = ws.style().local
    if loc.repair_model or loc.vision_model:
        from .local import unload_all
        freed = unload_all(loc.host)             # never keep a local model loaded during the final render
        if freed:
            print("unloaded local models: " + ", ".join(freed))
    for sc in ws.plan().ordered_scenes():
        t0 = time.time()
        with metrics.stage(ws, "S9", sc.id) as m:
            res = final_one(ws, sc.id)
            m["outcome"] = res["status"] if res["status"] != "failed" else "failed"
        if res["status"] == "failed":
            print(f"{sc.id}: FAILED final render: {res['error']}")
            return 1
        print(f"{sc.id}: {res['status']} ({time.time() - t0:.1f} s)")
    with metrics.stage(ws, "S9", "assemble"):
        out = assemble(ws, "final")
    man = Manifest(ws)
    man.put("S9/assemble", assemble_key(ws), [out["video"], out["chapters"], out["timeline"]])
    man.save()
    print(f"video: {ws.p(out['video'])} ({out['seconds']:.1f} s)")
    print(f"chapters: {ws.p(out['chapters'])}")
    return 0


def cmd_assemble(args):
    from .assemble import assemble
    ws = _ws(args)
    out = assemble(ws, "draft" if args.draft else "final")
    print(json.dumps(out, indent=1))
    return 0


def cmd_measure_sync(args):
    from .assemble import measure_sync
    ws = _ws(args)
    rep = measure_sync(ws, "draft" if args.draft else "final")
    print(f"sync: {rep['passed']}/{rep['beats']} beats within tolerance -> {'PASS' if rep['pass'] else 'FAIL'}")
    for f in rep["failures"][:10]:
        print(f"  {f['beat']}: audio {f['audio_err']}, visual {f['visual_err']}")
    return 0 if rep["pass"] else 1


def cmd_brief(args):
    from . import brief as B
    ws = _ws(args)
    role, unit = args.role, args.unit
    if role in ("planner", "planner_revision"):
        p = B.brief_planner(ws, notes=args.notes if role == "planner_revision" or args.notes else None)
    elif role == "scriptwriter":
        p = B.brief_scriptwriter(ws, unit)
    elif role == "specwriter":
        plan = ws.plan()
        p = B.brief_specwriter(ws, unit, [sid for sec in plan.sections if sec.id in B.unit_parts(unit)
                                          for sid in sec.scenes])
    elif role == "coder":
        p = B.brief_coder(ws, unit)
    elif role == "repair":
        from .orchestrator import _spec_error
        p = B.brief_repair(ws, unit, args.notes or _spec_error(ws, unit), "manual")
    elif role == "reviewer_claims":
        p = B.brief_reviewer_claims(ws)
    elif role == "reviewer_visual":
        from .review import visual_targets
        p = B.brief_reviewer_visual(ws, visual_targets(ws))
    elif role == "reader":
        from .ingest import pending_vision
        p = B.brief_reader(ws, unit, pending_vision(ws.deck_data())[:config.READER_BATCH])
    else:
        raise S2VError(f"unknown role {role}")
    if role in ("planner", "planner_revision") and args.notes:
        st = ws.state()
        from .contracts.runtime import Unit
        st.units["plan"] = Unit(status="spawned", brief=str(p))
        ws.save_state(st)
    print(p)
    print(f"~{B.brief_tokens(p)} tokens")
    return 0


def cmd_next(args):
    from .orchestrator import next_step
    ws = _ws(args)
    print(next_step(ws).render())
    return 0


def cmd_record(args):
    from .orchestrator import record
    ws = _ws(args)
    res = record(ws, args.unit, args.status, args.retries, args.tokens, model=args.model,
                 tokens_in=args.tokens_in, tokens_out=args.tokens_out, note=args.note,
                 save_replay=Path(args.save_replay) if args.save_replay else None,
                 usage_pct_delta=args.usage_pct)
    print(f"recorded {args.unit}: {res}")
    return 0


def _dispatch(argv: list[str]) -> int:
    parser = build_parser()
    a = parser.parse_args(argv)
    return a.func(a) or 0


def cmd_run(args):
    from .orchestrator import next_step, replay_spawn
    ws = _ws(args)
    until = args.until
    replay = Path(args.replay) if args.replay else None
    for _ in range(500):
        step = next_step(ws)
        if step.kind == "RUN":
            print(step.render(), flush=True)
            rc = _dispatch(step.command)
            if rc not in (0, None) and step.command[2] not in ("render",):
                print(f"STOP command failed: s2v {' '.join(step.command)}")
                return 1
            continue
        if step.kind == "SPAWN" and replay:
            for line in step.lines:
                print(line)
                print("  replay: " + replay_spawn(ws, line, replay))
            continue
        if step.kind == "GATE":
            n = step.lines[0].split()[1]
            # replay mode auto-approves gates before the --until gate; live runs always stop at a gate
            if replay and (until == "done" or (until == "gate2" and n == "1")):
                print(step.lines[0] + " (replay: auto-approve)")
                if _dispatch(["--deck", ws.deck, "approve", f"gate{n}"]) != 0:
                    return 1
                continue
            print(step.render())
            print(Path(step.lines[0].split()[2]).read_text())
            return 0
        print(step.render())
        return 0 if step.kind in ("SPAWN", "DONE") else 1
    print("STOP too many steps")
    return 1


def cmd_drive(args):
    from .drive import drive
    return drive(_ws(args), wait_on_limit=False if args.no_wait else None,
                 log=lambda m: print(m, flush=True), auto_approve=args.auto_approve)


def cmd_revise(args):
    from .drive import revise_plan
    return revise_plan(_ws(args), args.notes, log=lambda m: print(m, flush=True))


def cmd_local_repair(args):
    """RUN step: the local model's first repair attempt. Always exits 0; on failure the Claude ladder goes on."""
    from .cache import Manifest
    from .local import local_repair
    from .orchestrator import _render_error, _spec_error
    ws = _ws(args)
    sid = args.scene
    man = Manifest(ws)
    e = man.get(f"S6/{sid}") or {}
    spec_stage = e.get("who") in ("model", "coder") and not e.get("accepted")
    error = _spec_error(ws, sid) if spec_stage else _render_error(ws, sid)
    ok, note = local_repair(ws, sid, error)
    st = ws.state()
    st.extra.setdefault("local_repair", {})[sid] = {"ok": ok, "note": note}
    if ok and not spec_stage and f"render/{sid}" in st.units:
        st.units[f"render/{sid}"].status = "pending"
    ws.save_state(st)
    if ok and spec_stage:
        from .specs import accept_spec
        accept_spec(ws, sid)
    print(f"local repair {sid}: {'ok' if ok else 'failed'} ({note})")
    return 0


def cmd_local_visual(args):
    from .local import local_visual
    items = local_visual(_ws(args))
    print(f"local visual: {len(items)} scenes, {sum(1 for i in items if i['kind'] != 'ok')} flagged for Claude")
    return 0


def cmd_eval_local(args):
    from . import local
    host = args.host or "http://127.0.0.1:11434"
    if args.build_from:
        from .workspace import find_workspace
        n = local.build_visual_tasks(find_workspace(args.build_from))
        print(f"visual set: {n} tasks ({config.LOCAL_EVAL_DIR / 'visual'})")
        return 0
    if not args.model:
        raise S2VError("--model is required")
    role = "repair" if args.set == "local-repair" else "vision"
    n = len(local.repair_tasks() if role == "repair" else local.visual_tasks())
    if n < config.LOCAL_EVAL_TASKS:
        print(f"{args.set}: only {n} tasks (need {config.LOCAL_EVAL_TASKS}); "
              + ("add labelled contact sheets with `s2v eval local-visual --build-from <deck>`" if role == "vision" else ""))
        return 1
    rec = (local.eval_repair if role == "repair" else local.eval_visual)(args.model, host)
    verdict = "PASS: enabled when style.yaml names it" if local.eval_passed(role, args.model) else "FAIL: stays off"
    print(f"{args.set} {args.model}: {rec['passed']}/{rec['tasks']} first-try ({rec['rate']:.0%}) -> {verdict}")
    return 0


def cmd_status(args):
    from .cache import Manifest
    from .orchestrator import next_step
    ws = _ws(args)
    st = ws.state()
    style = ws.style()
    print(f"deck {ws.deck}  ({ws.root})")
    print(f"gate1: {'approved' if st.gates['gate1'].approved else 'open'}   "
          f"gate2: {'approved' if st.gates['gate2'].approved else 'open'}")
    print(f"tokens: {st.budget.deck_tokens_used} / {style.budgets.deck_tokens}")
    over = [f"{k} {v}" for k, v in st.budget.scene_tokens.items() if v > style.budgets.scene_tokens]
    if over:
        print("scenes over budget: " + ", ".join(over))
    bad = [f"{k}: {u.status}" + (f" ({u.last_error[:80]})" if u.last_error else "") for k, u in sorted(st.units.items())
           if u.status in ("failed", "fallback", "needs_operator", "spawned", "retrying")]
    _print_list("units needing attention:", bad)
    if ws.plan_path.exists():
        plan = ws.plan()
        fb = [s.id for s in plan.scenes if s.fallback]
        if fb:
            print("fallback scenes: " + ", ".join(fb))
    print("next: " + next_step(ws).render().splitlines()[0])
    return 0


def cmd_metrics(args):
    ws = _ws(args)
    if args.action == "summary":
        print(metrics.summary(ws, args.run))
    elif args.action == "harvest":
        tot = metrics.harvest(ws, since=args.since)
        print(json.dumps(tot, indent=1))
        if args.record and tot["messages"]:
            total = tot["input"] + tot["cache_read"] + tot["cache_write"] + tot["output"]
            metrics.append(ws, stage="ALL", unit="session", role="harvest", tokens_in=tot["input"] + tot["cache_write"],
                           tokens_out=tot["output"], tokens_total=total, outcome="ok",
                           notes=f"cache_read={tot['cache_read']} files={tot['files']}")
    return 0


def cmd_schema(args):
    from .contracts import export_schemas
    out = Path(args.out) if args.out else config.SCHEMAS_DIR
    for p in export_schemas(out):
        print(p)
    return 0


def cmd_eval(args):
    """Scores a prompt-eval set from metrics.csv (evaluation.md §6): first-try pass rate and tokens per role.
    `local-repair` / `local-visual` run the fixed local-model sets instead."""
    import csv
    from datetime import date
    if args.set.startswith("local-"):
        return cmd_eval_local(args)
    ws = _ws(args)
    role = {"planner": "planner", "scriptwriter": "scriptwriter", "specwriter": "specwriter", "repair": "repair",
            "reviewer": "reviewer", "reader": "reader"}[args.set]
    rows = [r for r in metrics.read_rows(ws) if r["role"] == role]
    first: dict[str, dict] = {}
    for r in rows:
        first.setdefault(r["unit"], r)
    n = len(first)
    passed = sum(1 for r in first.values() if r["outcome"] == "ok")
    tokens = sum(int(float(r["tokens_total"] or 0)) for r in rows)
    out = config.REPO_ROOT / "evals" / f"{date.today().isoformat()}-{args.set}.csv"
    out.parent.mkdir(exist_ok=True)
    new = not out.exists()
    with open(out, "a", newline="") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["deck", "set", "units", "first_try_pass", "pass_rate", "tokens", "tokens_per_unit"])
        w.writerow([ws.deck, args.set, n, passed, f"{passed / max(1, n):.2f}", tokens, tokens // max(1, n)])
    print(f"{args.set}: {passed}/{n} first-try passes, {tokens} tokens -> {out}")
    return 0


# ---------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="s2v", description="slides -> narrated Manim explainer video")
    p.add_argument("--deck", help="deck id (folder under work/); optional when only one deck exists")
    sub = p.add_subparsers(dest="cmd", required=True)

    def add(name, func, help_):
        sp = sub.add_parser(name, help=help_)
        sp.set_defaults(func=func)
        sp.add_argument("--deck", default=argparse.SUPPRESS, help=argparse.SUPPRESS)
        return sp

    sp = add("init", cmd_init, "create work/<deck>/ from a .pptx or .pdf")
    sp.add_argument("file")
    sp = add("doctor", cmd_doctor, "check the environment (M0)")
    sp.add_argument("--fetch", action="store_true", help="download Kokoro weights for offline use")
    sp.add_argument("--quick", action="store_true", help="skip the test renders")
    sp = add("ingest", cmd_ingest, "S1: deck -> deck.json + coverage.md")
    sp.add_argument("--force", action="store_true")
    sp.add_argument("--merge-vision", action="store_true")
    sp.add_argument("--give-up-vision", default=None)
    sp = add("digest", cmd_digest, "S2: deck.json -> digest.md")
    sp.add_argument("--force", action="store_true")
    sp = add("validate", cmd_validate, "validate plan | spec | custom | review | vision")
    sp.add_argument("what", choices=["plan", "spec", "custom", "review", "vision"])
    sp.add_argument("--scene")
    sp.add_argument("--which", choices=["claims", "visual"])
    sp.add_argument("--slide")
    sp = add("gate", cmd_gate, "print a gate summary")
    sp.add_argument("n", choices=["1", "2"])
    sp.add_argument("--summary", action="store_true")
    sp = add("approve", cmd_approve, "approve gate1 | gate2")
    sp.add_argument("gate", choices=["gate1", "gate2"])
    sp.add_argument("--keep", action="store_true", help="keep a stale plan (gate1)")
    sp = add("check-script", cmd_check_script, "check narration (one section, or all merged beats)")
    sp.add_argument("--section")
    add("merge-script", cmd_merge_script, "merge script/<section>.yaml into plan.yaml")
    sp = add("voice", cmd_voice, "S5: synthesize beats -> audio + durations.json")
    sp.add_argument("--check", action="store_true", help="list words to review before synthesis")
    sp.add_argument("--scene")
    add("specs", cmd_specs, "S6: write code specs and pre-fills")
    sp = add("lint", cmd_lint, "S7: lint one scene")
    sp.add_argument("--scene", required=True)
    sp = add("render", cmd_render, "S7: lint + draft render (all stale scenes)")
    sp.add_argument("--scene")
    sp = add("fallback", cmd_fallback, "switch a scene to slide image + narration")
    sp.add_argument("--scene", required=True)
    sp.add_argument("--reason", default="operator")
    sp = add("redo", cmd_redo, "re-specify a scene (Gate 2)")
    sp.add_argument("scene")
    sp.add_argument("--note")
    add("review", cmd_review, "S8: maths checks, review.md, contact_all.png")
    add("check-review", cmd_check_review, "every added beat has a verdict in review.md (N7)")
    sp = add("apply-review", cmd_apply_review, "apply reviewer rewrites")
    sp.add_argument("--accept-softens", action="store_true")
    sp = add("final", cmd_final, "S9: final renders + assemble")
    sp.add_argument("--force", action="store_true")
    sp = add("assemble", cmd_assemble, "assemble clips + audio (final, or --draft)")
    sp.add_argument("--draft", action="store_true")
    sp = add("measure-sync", cmd_measure_sync, "AC2: audio/visual sync per beat")
    sp.add_argument("--draft", action="store_true")
    sp = add("brief", cmd_brief, "build a subagent brief")
    sp.add_argument("role")
    sp.add_argument("unit", nargs="?", default="deck")
    sp.add_argument("--notes")
    add("next", cmd_next, "print the next orchestrator step")
    sp = add("record", cmd_record, "record a subagent result")
    sp.add_argument("--unit", required=True)
    sp.add_argument("--status", required=True, choices=["ok", "failed", "needs_operator"])
    sp.add_argument("--retries", type=int, default=0)
    sp.add_argument("--tokens", type=int, default=0)
    sp.add_argument("--tokens-in", type=int)
    sp.add_argument("--tokens-out", type=int)
    sp.add_argument("--usage-pct", type=float)
    sp.add_argument("--model")
    sp.add_argument("--note")
    sp.add_argument("--save-replay")
    sp = add("run", cmd_run, "run RUN steps until a SPAWN, GATE, STOP or DONE")
    sp.add_argument("--until", default="gate1", choices=["gate1", "gate2", "done"])
    sp.add_argument("--replay", help="recordings dir: satisfy SPAWN steps from recorded outputs")
    sp = add("drive", cmd_drive, "run the whole pipeline to the next gate, launching each Claude role directly")
    sp.add_argument("--no-wait", action="store_true", help="stop at the usage limit instead of waiting for it")
    sp.add_argument("--auto-approve", action="store_true",
                    help="approve Gate 1 and Gate 2 as-is and run straight through to the final video")
    sp = add("revise", cmd_revise, "Gate 1: one planner revision with the operator's notes")
    sp.add_argument("--notes", required=True)
    sp = add("retry", cmd_retry, "operator: re-run a unit that stopped with needs_operator or failed")
    sp.add_argument("--unit", required=True)
    sp = add("web", cmd_web, "local web UI: upload a deck, run, approve gates, watch and download")
    sp.add_argument("--port", type=int, default=8765)
    add("status", cmd_status, "stage, gate, budget and unit status")
    sp = add("metrics", cmd_metrics, "metrics summary | harvest")
    sp.add_argument("action", choices=["summary", "harvest"])
    sp.add_argument("--run", help="run id or 'last'")
    sp.add_argument("--since", help="ISO time; harvest only")
    sp.add_argument("--record", action="store_true", help="harvest: append a metrics row")
    sp = add("schema", cmd_schema, "export JSON Schemas")
    sp.add_argument("action", choices=["export"])
    sp.add_argument("--out")
    sp = add("eval", cmd_eval, "score a prompt-eval set from metrics.csv")
    sp.add_argument("set", choices=["planner", "scriptwriter", "specwriter", "repair", "reviewer", "reader",
                                    "local-repair", "local-visual"])
    sp.add_argument("--model", help="local sets: the Ollama model to test")
    sp.add_argument("--host", help="local sets: Ollama URL (default http://127.0.0.1:11434)")
    sp.add_argument("--build-from", help="local-visual: add a reviewed deck's contact sheets to the set")
    sp = add("local-repair", cmd_local_repair, "S7: first repair attempt with the local model")
    sp.add_argument("--scene", required=True)
    add("local-visual", cmd_local_visual, "S8: local first look at flagged contact sheets")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args) or 0
    except S2VError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
