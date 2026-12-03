"""S7 lint + draft render and S9 final render (per scene), contact sheets, custom-scene validation."""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from . import config
from .cache import Manifest
from .contracts.runtime import LintIssue, LintReport
from .lint import Obj, Snapshot, lint_snapshot, lint_timing
from .specs import load_specs
from .timing import fit_scene
from .util import S2VError, atomic_write_json, hash_obj, read_yaml, sha256_file

QUALITY = {"draft": (854, 480, 15), "lint": (854, 480, 15)}
MECHANICAL = {"latex", "exception", "schema", "unknown_ref"}


def manim_version() -> str:
    try:
        from importlib.metadata import version
        return version("manim")
    except Exception:
        return "missing"


def _resolve_regions(spec: dict, deck) -> dict:
    """Element-id region boxes (x12.3) -> fraction boxes from deck.json."""
    spec = json.loads(json.dumps(spec))
    for o in spec.get("objects", []):
        for r in o.get("regions") or []:
            if isinstance(r["box"], str):
                eid = r["box"]
                n = int(eid[1:].split(".")[0])
                s = deck.slide(n)
                for coll in (s.text, s.equations, s.tables, s.images):
                    for el in coll:
                        if el.id == eid and el.box:
                            r["box"] = list(el.box)
    return spec


def scene_context(ws, scene_id: str, mode: str, autofix: dict | None = None) -> Path:
    plan = ws.plan()
    scene = plan.scene(scene_id)
    deck = ws.deck_data()
    style = ws.style()
    spec = read_yaml(ws.spec_path(scene_id))
    d = ws.durations()
    if d is None:
        raise S2VError("durations.json missing; run `s2v voice`")
    durations = [d.beats[b["id"]].seconds for b in spec["beats"]]
    others = load_specs(ws)
    imports = []
    for u in (spec.get("continuity") or {}).get("uses", []):
        src = others.get(u["scene"]) or {}
        obj = next((o for o in src.get("objects", []) if o["id"] == u["object"]), None)
        if obj:
            imports.append({"scene": u["scene"], "as": u.get("as") or u["object"], "def": obj})
    if mode == "final":
        w, h, fps = style.video.width, style.video.height, style.video.fps
    else:
        w, h, fps = QUALITY[mode]
    out = {"draft": ws.draft_dir / f"{scene_id}.mp4", "final": ws.final_dir / f"{scene_id}.mp4"}.get(mode)
    ctx_dir = ws.cache_dir / "ctx"
    ctx_dir.mkdir(parents=True, exist_ok=True)
    ctx = {
        "scene": scene_id, "mode": mode, "spec": _resolve_regions(spec, deck),
        "beat_ids": [b["id"] for b in spec["beats"]], "durations": durations,
        "style": style.model_dump(mode="json"), "workspace": str(ws.root.resolve()),
        "slide_pngs": {str(s.idx): str(ws.p(s.png).resolve()) for s in deck.slides if s.png},
        "images": {im.id: str(ws.p(im.path).resolve()) for s in deck.slides for im in s.images if im.path},
        "imports": imports, "autofix": autofix,
        "lint_out": str((ctx_dir / f"{scene_id}.snapshots.json").resolve()) if mode == "lint" else None,
        "timing_out": str((ctx_dir / f"{scene_id}.{mode}.timing.json").resolve()),
        "custom_module": str(ws.scene_py(scene_id).resolve()) if spec["type"] == "custom" else None,
        "media_dir": str((ws.cache_dir / "media" / mode).resolve()),
        "pixel_width": w, "pixel_height": h, "fps": fps, "out": str(out.resolve()) if out else None,
    }
    if os.environ.get("S2V_FAULT", "").startswith(f"{scene_id}:") and not scene.fallback:
        ctx["fault"] = os.environ["S2V_FAULT"].split(":", 1)[1]
    p = ctx_dir / f"{scene_id}.{mode}.json"
    p.write_text(json.dumps(ctx))
    return p


def run_scene(ctx_path: Path, timeout: int = 1800) -> tuple[bool, dict | None, str]:
    ctx = json.loads(ctx_path.read_text())
    if ctx.get("fault") == "render":
        return False, {"kind": "exception", "message": "S2V_FAULT injected render failure"}, ""
    env = dict(os.environ, S2V_SCENE_CONTEXT=str(ctx_path))
    env.setdefault("HF_HUB_OFFLINE", "1")
    try:
        p = subprocess.run([sys.executable, "-m", "s2v.templates.runner", str(ctx_path)], capture_output=True,
                           text=True, timeout=timeout, env=env, cwd=str(config.REPO_ROOT))
    except subprocess.TimeoutExpired:
        return False, {"kind": "exception", "message": f"render timed out after {timeout} s"}, ""
    if p.returncode == 0:
        return True, None, p.stderr[-2000:]
    err = None
    for line in reversed(p.stderr.strip().splitlines()):
        if line.startswith('{"s2v_error"'):
            err = json.loads(line)["s2v_error"]
            break
    if err is None:
        err = {"kind": "exception", "message": (p.stderr or p.stdout)[-600:]}
    return False, err, p.stderr[-4000:]


# ---------------------------------------------------------------- lint

def _snapshots(path: Path) -> list[Snapshot]:
    data = json.loads(path.read_text())
    out = []
    for s in data["snapshots"]:
        objs = [Obj(id=o["id"], kind=o["kind"], box=tuple(o["box"]), role=o.get("role"), size=o.get("size"),
                    parent=o.get("parent"), attached=o.get("attached", False), words=o.get("words", 0),
                    bullet=o.get("bullet", False)) for o in s["objects"]]
        out.append(Snapshot(beat=s["beat"], frame=tuple(s["frame"]), objects=objs, camera_target=s.get("camera_target")))
    return out


def _autofix_for(issues: list[dict], spec: dict, current: dict) -> tuple[dict | None, str | None]:
    """Next auto-fix to try (scene_catalogue.md §6), or None when nothing is left to try."""
    fix = dict(current)
    defs = {o["id"]: o for o in spec["objects"]}
    tops = set()
    for i in issues:
        for oid in i["objects"]:
            top = oid.split("__")[0]
            if top in defs:
                tops.add((i["rule"], top))
    l1 = [t for r, t in tops if r == "L1"]
    if l1 and not current.get("scale"):
        fix["scale"] = {t: config.LINT_MIN_GROUP_SCALE for t in l1}
        return fix, f"scaled {', '.join(sorted(l1))} to {config.LINT_MIN_GROUP_SCALE}"
    texy = [t for r, t in tops if r in ("L1", "L2", "L3") and defs[t]["kind"] == "tex"]
    if texy and spec["type"] == "equation_derivation" and (current.get("layout") or spec.get("layout")) != "replace":
        fix["layout"] = "replace"
        return fix, "equation layout stack -> replace"
    bul = [t for r, t in tops if r in ("L1", "L3", "L2") and defs[t]["kind"] == "bullets"]
    per = current.get("bullets_per_page", config.LIMITS["bullets_per_page"])
    if bul and per > 3:
        fix["bullets_per_page"] = per - 2
        return fix, f"reflowed bullets to {per - 2} per page"
    return None, None


def lint_scene(ws, scene_id: str) -> LintReport:
    plan = ws.plan()
    style = ws.style()
    spec = read_yaml(ws.spec_path(scene_id))
    spec_hash = hash_obj(spec)
    d = ws.durations()
    durations = [d.beats[b["id"]].seconds for b in spec["beats"]]
    beat_ids = [b["id"] for b in spec["beats"]]
    objs = {o["id"]: o for o in spec["objects"]}
    issues: list[dict] = []
    timing: list[dict] = []
    if spec["type"] != "custom":
        fit = fit_scene(spec["beats"], durations, objs, spec.get("camera") or [], style.timing)
        ti, timing = lint_timing(fit, beat_ids, durations, style.timing.beat_pause)
        issues += ti
        for note in fit.autofix:
            issues.append({"rule": "T1", "severity": "warning", "beat": None, "objects": [], "detail": "auto-fixed",
                           "autofix": note})
    fixes_tried: list[str] = []
    autofix: dict = {}
    layout_issues: list[dict] = []
    for _ in range(4):
        ctx = scene_context(ws, scene_id, "lint", autofix or None)
        ok, err, tail = run_scene(ctx)
        if not ok:
            issues.append({"rule": "R0", "severity": "error", "beat": None, "objects": [],
                           "detail": f"{err['kind']}: {err['message'][:400]}"})
            layout_issues = []
            break
        ctx_data = json.loads(ctx.read_text())
        layout_issues = []
        for snap in _snapshots(Path(ctx_data["lint_out"])):
            layout_issues += lint_snapshot(snap, style)
        errs = [i for i in layout_issues if i["severity"] == "error"]
        if not errs:
            break
        nxt, note = _autofix_for(errs, spec, autofix)
        if nxt is None:
            break
        autofix = nxt
        fixes_tried.append(note)
    if fixes_tried:
        for i in layout_issues:
            i["autofix"] = "tried " + "; ".join(fixes_tried)
    issues += layout_issues
    # deduplicate identical issues across beats
    seen, uniq = set(), []
    for i in issues:
        k = (i["rule"], i.get("beat"), tuple(i.get("objects", [])), i.get("detail"))
        if k not in seen:
            seen.add(k)
            uniq.append(LintIssue(**{k2: v for k2, v in i.items() if k2 in LintIssue.model_fields}))
    passed = not any(i.severity == "error" for i in uniq)
    rep = LintReport(scene=scene_id, spec_hash=spec_hash, passed=passed, issues=uniq,
                     timing=[t for t in timing])
    atomic_write_json(ws.lint_path(scene_id), rep.model_dump(mode="json"))
    if autofix and passed:
        atomic_write_json(ws.cache_dir / "autofix" / f"{scene_id}.json", autofix)
    elif (ws.cache_dir / "autofix" / f"{scene_id}.json").exists() and not autofix:
        (ws.cache_dir / "autofix" / f"{scene_id}.json").unlink()
    return rep


def error_kind(rep: LintReport) -> str:
    for i in rep.issues:
        if i.severity == "error" and i.rule == "R0":
            return "mechanical" if not i.detail.startswith("timing") else "judgement"
        if i.severity == "error" and i.rule == "L6":
            return "mechanical"
    return "judgement"


# ---------------------------------------------------------------- contact sheets

def _frame_at(video: Path, t: float):
    import av
    from PIL import Image
    with av.open(str(video)) as c:
        stream = c.streams.video[0]
        last = None
        for frame in c.decode(stream):
            ft = float(frame.pts * stream.time_base) if frame.pts is not None else 0.0
            last = frame
            if ft >= t:
                break
        return last.to_image() if last is not None else Image.new("RGB", (854, 480))


def contact_sheet(ws, scene_id: str, video: Path, timing_json: Path, n: int = 6) -> Path:
    from PIL import Image, ImageDraw
    data = json.loads(timing_json.read_text())
    beats = data["beats"]
    d = ws.durations()
    times, labels = [], []
    if beats:
        step = max(1, len(beats) / n)
        picks = sorted({min(len(beats) - 1, int(i * step)) for i in range(min(n, len(beats)))})
        if len(beats) - 1 not in picks:
            picks[-1] = len(beats) - 1
        for i in picks:
            b = beats[i]
            secs = d.beats[b["beat"]].seconds if d and b["beat"] in d.beats else 1.0
            times.append(b["start"] + max(0.0, secs - 0.1))
            labels.append(b["beat"].split(".")[-1])
    frames = [_frame_at(video, t) for t in times] or [_frame_at(video, 0.0)]
    tw, th = 427, 240
    cols = 3
    rows = (len(frames) + cols - 1) // cols
    sheet = Image.new("RGB", (cols * tw, rows * (th + 18)), "#000000")
    draw = ImageDraw.Draw(sheet)
    for i, (im, lab) in enumerate(zip(frames, labels or [""] * len(frames))):
        im = im.convert("RGB").resize((tw, th))
        x, y = (i % cols) * tw, (i // cols) * (th + 18)
        sheet.paste(im, (x, y + 18))
        draw.text((x + 4, y + 2), f"{scene_id} {lab}", fill="#FFFFFF")
    out = ws.contact_dir / f"{scene_id}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out


def contact_all(ws, scene_ids: list[str]) -> Path | None:
    from PIL import Image, ImageDraw
    sheets = [ws.contact_dir / f"{s}.png" for s in scene_ids if (ws.contact_dir / f"{s}.png").exists()]
    if not sheets:
        return None
    ims = [Image.open(p) for p in sheets]
    w = max(i.width for i in ims)
    scale = 0.5
    tw = int(w * scale)
    rows = [i.resize((tw, int(i.height * tw / i.width))) for i in ims]
    total = sum(r.height for r in rows) + 6 * len(rows)
    out_im = Image.new("RGB", (tw, total), "#222222")
    y = 0
    for r in rows:
        out_im.paste(r, (0, y))
        y += r.height + 6
    out = ws.contact_dir / "contact_all.png"
    out_im.save(out)
    return out


# ---------------------------------------------------------------- stage drivers

def render_key(ws, scene_id: str, mode: str) -> str:
    spec = read_yaml(ws.spec_path(scene_id))
    d = ws.durations()
    durs = [d.beats[b["id"]].seconds for b in spec["beats"]] if d else []
    code = sha256_file(ws.scene_py(scene_id)) if spec.get("type") == "custom" and ws.scene_py(scene_id).exists() else None
    autofix_p = ws.cache_dir / "autofix" / f"{scene_id}.json"
    autofix = json.loads(autofix_p.read_text()) if autofix_p.exists() else None
    return Manifest.key(config.TEMPLATE_VERSION,   # any template change re-renders
                        {"spec": spec, "durs": durs, "style": ws.style().model_dump(mode="json"),
                         "manim": manim_version(), "code": code, "mode": mode, "autofix": autofix})


def draft_one(ws, scene_id: str, log=print) -> dict:
    """Lint, then draft render + contact sheet. Returns {"status": ok|cached|failed, "kind", "error"}."""
    man = Manifest(ws)
    key = render_key(ws, scene_id, "draft")
    unit = f"S7/{scene_id}"
    if man.fresh(unit, key):
        return {"status": "cached"}
    rep = lint_scene(ws, scene_id)
    if not rep.passed:
        man.drop(unit)
        man.save()
        return {"status": "failed", "kind": error_kind(rep), "error": ws.rel(ws.lint_path(scene_id))}
    autofix_p = ws.cache_dir / "autofix" / f"{scene_id}.json"
    autofix = json.loads(autofix_p.read_text()) if autofix_p.exists() else None
    ctx = scene_context(ws, scene_id, "draft", autofix)
    ok, err, _ = run_scene(ctx)
    if not ok:
        rep.passed = False
        rep.issues.append(LintIssue(rule="R0", severity="error", detail=f"{err['kind']}: {err['message'][:400]}"))
        atomic_write_json(ws.lint_path(scene_id), rep.model_dump(mode="json"))
        man.drop(unit)
        man.save()
        return {"status": "failed", "kind": "mechanical" if err["kind"] != "timing" else "judgement",
                "error": ws.rel(ws.lint_path(scene_id))}
    tj = Path(json.loads(ctx.read_text())["timing_out"])
    sheet = contact_sheet(ws, scene_id, ws.draft_dir / f"{scene_id}.mp4", tj)
    key = render_key(ws, scene_id, "draft")
    man.put(unit, key, [ws.rel(ws.draft_dir / f"{scene_id}.mp4"), ws.rel(sheet), ws.rel(ws.lint_path(scene_id))],
            timing=json.loads(tj.read_text()))
    man.save()
    return {"status": "ok"}


def final_one(ws, scene_id: str) -> dict:
    man = Manifest(ws)
    key = render_key(ws, scene_id, "final")
    unit = f"S9/{scene_id}"
    if man.fresh(unit, key):
        return {"status": "cached"}
    autofix_p = ws.cache_dir / "autofix" / f"{scene_id}.json"
    autofix = json.loads(autofix_p.read_text()) if autofix_p.exists() else None
    ctx = scene_context(ws, scene_id, "final", autofix)
    ok, err, _ = run_scene(ctx, timeout=7200)
    if not ok:
        return {"status": "failed", "kind": "mechanical", "error": err["message"][:300]}
    tj = Path(json.loads(ctx.read_text())["timing_out"])
    man.put(unit, key, [ws.rel(ws.final_dir / f"{scene_id}.mp4")], timing=json.loads(tj.read_text()))
    man.save()
    return {"status": "ok"}


# ---------------------------------------------------------------- custom scenes

ALLOWED_IMPORTS = {"s2v.helpers", "numpy", "math"}
BANNED_NAMES = {"open", "exec", "eval", "compile", "__import__", "input", "globals", "locals", "getattr", "setattr",
                "delattr", "vars", "breakpoint"}


def _seeded(tree: ast.AST) -> bool:
    """True if the code seeds its randomness: a seed() call, or a generator built with a seed argument."""
    for n in ast.walk(tree):
        if not isinstance(n, ast.Call):
            continue
        name = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        if name == "seed" or (name in ("default_rng", "RandomState", "Random", "Generator") and (n.args or n.keywords)):
            return True
    return False


def check_custom_source(src: str, class_name: str) -> list[str]:
    errs = []
    lines = src.count("\n") + 1
    if lines > config.LIMITS["custom_lines"]:
        errs.append(f"{lines} lines (max 150)")
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        return [f"syntax error line {e.lineno}: {e.msg}"]
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef)]
    if class_name not in {c.name for c in classes}:
        errs.append(f"class {class_name} not found")
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name not in ALLOWED_IMPORTS:
                    errs.append(f"import {a.name} not allowed (s2v.helpers, numpy, math only)")
        elif isinstance(n, ast.ImportFrom):
            if (n.module or "") not in ALLOWED_IMPORTS:
                errs.append(f"from {n.module} import not allowed")
        elif isinstance(n, ast.Name) and n.id in BANNED_NAMES:
            errs.append(f"name {n.id} not allowed")
        elif isinstance(n, ast.Attribute) and n.attr.startswith("__") and n.attr not in ("__init__",):
            errs.append(f"dunder attribute {n.attr} not allowed")
        elif isinstance(n, ast.Attribute) and n.attr in ("system", "popen", "remove", "unlink", "rmtree", "urlopen"):
            errs.append(f"attribute {n.attr} not allowed")
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "wait":
            pass
        elif isinstance(n, (ast.Constant,)) and isinstance(n.value, str) and "#" in n.value and \
                len(n.value) == 7 and n.value.startswith("#"):
            errs.append(f"hex colour {n.value}: use self.palette roles")
    if "random" in src and not _seeded(tree):
        errs.append("randomness must be seeded (np.random.seed(n), default_rng(n) or random.Random(n))")
    # beats entered in order, once each
    beat_calls = []
    for n in ast.walk(tree):
        if isinstance(n, ast.With):
            for item in n.items:
                c = item.context_expr
                if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr == "beat":
                    if c.args and isinstance(c.args[0], ast.Constant):
                        beat_calls.append(c.args[0].value)
    if beat_calls and beat_calls != sorted(beat_calls):
        errs.append(f"beats entered out of order: {beat_calls}")
    if len(beat_calls) != len(set(beat_calls)):
        errs.append("a beat is entered more than once")
    return errs


def validate_custom(ws, scene_id: str) -> tuple[list[str], list[str]]:
    from .specs import validate_scene_spec
    errs, warns = validate_scene_spec(ws, scene_id, with_timing=False)
    if errs:
        return errs, warns
    spec = read_yaml(ws.spec_path(scene_id))
    py = ws.scene_py(scene_id)
    if not py.exists():
        return [f"{ws.rel(py)} does not exist"], warns
    errs = check_custom_source(py.read_text(), spec.get("class", ""))
    if errs:
        return errs, warns
    if ws.durations() is not None:
        rep = lint_scene(ws, scene_id)
        errs += [f"{i.rule} {i.beat or ''} {i.detail}".strip() for i in rep.issues if i.severity == "error"]
        warns += [f"{i.rule} {i.beat or ''} {i.detail}".strip() for i in rep.issues if i.severity == "warning"]
    return errs, warns
