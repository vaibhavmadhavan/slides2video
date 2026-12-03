"""Local Ollama models for the two roles whose output code can check (agentic_plan.md §10).

- Spec repair (S7): a local coding model makes the first repair attempt. Its spec must pass the validator;
  if it does not, the scene goes up the usual Claude ladder.
- Visual first look (S8): a local vision model looks at the contact sheets lint flagged. Only the scenes it
  flags, plus custom scenes, go to the Claude reviewer.

Each role is used only when `style.yaml` names a model for it (`local.repair_model`, `local.vision_model`)
AND that model passed the fixed evaluation set (`s2v eval local-repair|local-visual --model <m>`) with at
least `config.LOCAL_EVAL_PASS` first-try success on at least `config.LOCAL_EVAL_TASKS` tasks. Only one model is
kept loaded at a time, and every model is unloaded before the final render.
"""
from __future__ import annotations

import base64
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

from . import config, metrics
from .util import S2VError, atomic_write_json, now_iso, read_json

ROLES = {"repair": "repair_model", "vision": "vision_model"}
TIMEOUT = 600


# ---------------------------------------------------------------- Ollama

def _post(host: str, path: str, body: dict, timeout: int = TIMEOUT) -> dict:
    req = urllib.request.Request(host.rstrip("/") + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except (urllib.error.URLError, OSError) as e:
        raise S2VError(f"Ollama at {host} is not reachable ({e}); start it with `ollama serve`") from e


def loaded(host: str) -> list[str]:
    try:
        with urllib.request.urlopen(host.rstrip("/") + "/api/ps", timeout=10) as r:
            return [m.get("name") or m.get("model") for m in json.loads(r.read().decode()).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError):
        return []


def unload(host: str, model: str) -> None:
    try:
        _post(host, "/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except S2VError:
        pass


def unload_all(host: str) -> list[str]:
    """Frees memory before the final render (agentic_plan.md §10)."""
    names = loaded(host)
    for m in names:
        unload(host, m)
    return names


def generate(host: str, model: str, prompt: str, images: list[Path] = (), json_mode: bool = False) -> str:
    """One completion. Unloads any other model first, so only one is in memory."""
    for other in loaded(host):
        if other != model and other.split(":")[0] != model.split(":")[0]:
            unload(host, other)
    body = {"model": model, "prompt": prompt, "stream": False, "options": {"temperature": 0},
            "keep_alive": "5m"}
    if images:
        body["images"] = [base64.b64encode(Path(p).read_bytes()).decode() for p in images]
    if json_mode:
        body["format"] = "json"
    return str(_post(host, "/api/generate", body).get("response") or "")


# ---------------------------------------------------------------- evaluation gate

def eval_results() -> dict:
    p = config.LOCAL_EVAL_RESULTS
    return read_json(p) if p.exists() else {}


def eval_passed(role: str, model: str) -> bool:
    r = eval_results().get(role, {}).get(model)
    return bool(r and r["tasks"] >= config.LOCAL_EVAL_TASKS and r["rate"] >= config.LOCAL_EVAL_PASS)


def save_eval(role: str, model: str, tasks: int, passed: int, details: list[dict]) -> dict:
    data = eval_results()
    rec = {"tasks": tasks, "passed": passed, "rate": round(passed / max(1, tasks), 3), "at": now_iso(),
           "details": details}
    data.setdefault(role, {})[model] = rec
    atomic_write_json(config.LOCAL_EVAL_RESULTS, data)
    return rec


def enabled_model(ws, role: str) -> str | None:
    """The local model for `role` if it is configured and passed its evaluation; else None."""
    model = getattr(ws.style().local, ROLES[role])
    return model if model and eval_passed(role, model) else None


# ---------------------------------------------------------------- repair

REPAIR_PROMPT = """You fix one declarative scene spec (YAML) for an explainer-video renderer so that it passes the validator.
Change only what the errors require. Keep every object id, beat id, beat text and the beat order unchanged.
Use only the verbs, object kinds, anchors, palette roles and camera moves in the reference.
Reply with the complete corrected spec as YAML and nothing else.

## Reference
{reference}

## Spec
```yaml
{spec}```

## Validator errors
{error}
"""


def extract_yaml(text: str):
    m = re.search(r"```(?:ya?ml)?\s*\n(.*?)```", text, re.S)
    body = m.group(1) if m else text
    try:
        return yaml.safe_load(body)
    except yaml.YAMLError:
        return None


def repair_reference(scene_type: str) -> str:
    from .brief import catalogue_slice
    return catalogue_slice(["4"], [scene_type])


def repair_spec(host: str, model: str, spec_text: str, error: str, scene_type: str):
    out = generate(host, model, REPAIR_PROMPT.format(reference=repair_reference(scene_type), spec=spec_text,
                                                      error=error))
    return extract_yaml(out)


def keeps_structure(before: dict, after) -> bool:
    """A repair may not drop objects or beats, or change beat ids (the narration is fixed)."""
    if not isinstance(after, dict):
        return False
    ids = lambda s: {o.get("id") for o in s.get("objects") or [] if isinstance(o, dict)}
    beats = lambda s: [b.get("id") for b in s.get("beats") or [] if isinstance(b, dict)]
    return ids(before) <= ids(after) and beats(before) == beats(after)


def local_repair(ws, scene_id: str, error: str) -> tuple[bool, str]:
    """First repair attempt with the local model. Keeps the fixed spec only if it validates."""
    from .specs import validate_scene_spec
    from .util import atomic_write_yaml
    model = enabled_model(ws, "repair")
    if not model:
        return False, "no local repair model enabled"
    sc = ws.plan().scene(scene_id)
    path = ws.spec_path(scene_id)
    text = path.read_text() if path.exists() else ""
    before = yaml.safe_load(text) or {}
    t0 = time.time()
    try:
        fixed = repair_spec(ws.style().local.host, model, text, error, sc.type)
    except S2VError as e:
        return False, str(e)
    ok, note = False, "the model returned no usable YAML"
    if isinstance(fixed, dict):
        if not keeps_structure(before, fixed):
            note = "the model dropped objects or changed beats"
        else:
            errs, _ = validate_scene_spec(ws, scene_id, spec=fixed)
            ok = not errs
            note = "spec validates" if ok else f"still invalid: {errs[0][:160]}"
            if ok:
                atomic_write_yaml(path, fixed)
    metrics.append(ws, stage="S7", unit=f"repair/{scene_id}", role="repair", model=f"local:{model}",
                   tokens_total=0, tier="local", outcome="ok" if ok else "escalated",
                   seconds=round(time.time() - t0, 2), notes=note)
    return ok, note


# ---------------------------------------------------------------- visual first look

VISUAL_PROMPT = """This image is a grid of frames from one scene of an animated lecture video, in time order.
Scene goal: {goal}
Narration: {beats}

Look for problems a viewer would notice: text that is cut off, too small to read, or overlapping other text or
shapes; elements outside the frame; empty or nearly empty frames; content that clearly does not match the goal.
Reply with JSON only: {{"ok": true}} if there is no such problem, otherwise
{{"ok": false, "kind": "legibility" | "overlap" | "wrong_content" | "confusing", "note": "<at most 20 words>"}}."""

KINDS = ("legibility", "overlap", "wrong_content", "confusing")


def look(host: str, model: str, image: Path, goal: str, beats: list[str]) -> dict:
    out = generate(host, model, VISUAL_PROMPT.format(goal=goal, beats=" / ".join(beats)), images=[image],
                   json_mode=True)
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return {"kind": "confusing", "note": "local model gave no verdict"}      # unsure: Claude looks
    if d.get("ok") is True:
        return {"kind": "ok", "note": ""}
    kind = d.get("kind") if d.get("kind") in KINDS else "confusing"
    return {"kind": kind, "note": str(d.get("note") or "")[:200]}


def local_visual_targets(ws) -> list[str]:
    """Scenes waiting for a visual review that the local model may look at first (never custom scenes)."""
    from .review import visual_status
    plan = ws.plan()
    done = {i["scene"] for i in read_local_visual(ws)}
    return [s for s in visual_status(ws) if plan.scene(s).type != "custom" and s not in done]


def read_local_visual(ws) -> list[dict]:
    p = ws.review_dir / "visual_local.json"
    return read_json(p).get("items", []) if p.exists() else []


def local_visual(ws, log=print) -> list[dict]:
    """Writes review/visual_local.json. Scenes marked ok there skip the Claude visual review."""
    model = enabled_model(ws, "vision")
    if not model:
        return []
    plan = ws.plan()
    items = read_local_visual(ws)
    host = ws.style().local.host
    t0 = time.time()
    down = None
    for sid in local_visual_targets(ws):
        sc = plan.scene(sid)
        if down is None:
            try:
                v = look(host, model, ws.contact_dir / f"{sid}.png", sc.goal, [b.text for b in sc.beats])
            except S2VError as e:
                down = str(e)
                log(f"local visual: {e}")
        if down is not None:
            # no local verdict: the scene goes to the Claude reviewer (and this step is not repeated)
            v = {"kind": "confusing", "note": "local model unavailable"}
        items.append({"scene": sid, "beat": None, "model": model, **v})
        log(f"  {sid}: {v['kind']} {v['note']}")
    ws.review_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(ws.review_dir / "visual_local.json", {"schema_version": 1, "items": items})
    flagged = sum(1 for i in items if i["kind"] != "ok")
    metrics.append(ws, stage="S8", unit="review/visual_local", role="reviewer", model=f"local:{model}",
                   tokens_total=0, tier="local", outcome="ok", seconds=round(time.time() - t0, 2),
                   notes=f"{len(items)} scenes, {flagged} flagged for Claude")
    return items


# ---------------------------------------------------------------- evaluation sets (evaluation.md §6)

def repair_tasks() -> list[dict]:
    p = config.LOCAL_EVAL_DIR / "repair_tasks.yaml"
    return yaml.safe_load(p.read_text())["tasks"] if p.exists() else []


def visual_tasks() -> list[dict]:
    d = config.LOCAL_EVAL_DIR / "visual"
    p = d / "tasks.yaml"
    if not p.exists():
        return []
    return [{**t, "image": d / t["image"]} for t in yaml.safe_load(p.read_text()).get("tasks") or []]


def eval_repair(model: str, host: str, log=print) -> dict:
    from .specs.validate import validate_spec_data
    tasks = repair_tasks()
    details, passed = [], 0
    for t in tasks:
        broken = t["spec"]
        errs, _ = validate_spec_data(broken)
        fixed = repair_spec(host, model, yaml.safe_dump(broken, sort_keys=False), "\n".join(errs), broken["type"])
        ok = isinstance(fixed, dict) and keeps_structure(broken, fixed) and not validate_spec_data(fixed)[0]
        passed += ok
        details.append({"task": t["id"], "pass": bool(ok)})
        log(f"  {t['id']}: {'pass' if ok else 'fail'}")
    return save_eval("repair", model, len(tasks), passed, details)


def eval_visual(model: str, host: str, log=print) -> dict:
    tasks = visual_tasks()
    details, passed = [], 0
    for t in tasks:
        v = look(host, model, t["image"], t.get("goal", ""), t.get("beats", []))
        ok = (v["kind"] == "ok") == (t["expect"] == "ok")
        passed += ok
        details.append({"task": t["id"], "pass": bool(ok), "got": v["kind"], "expect": t["expect"]})
        log(f"  {t['id']}: {'pass' if ok else 'fail'} (got {v['kind']}, expected {t['expect']})")
    return save_eval("vision", model, len(tasks), passed, details)


def build_visual_tasks(ws) -> int:
    """Adds a finished deck's contact sheets to the visual set, labelled by the Claude reviewer's verdicts
    (review/visual.json). Returns how many tasks the set now has."""
    import shutil
    from .contracts.runtime import Visual
    vp = ws.review_dir / "visual.json"
    if not vp.exists():
        raise S2VError(f"{ws.rel(vp)} does not exist: run the deck through S8 first")
    d = config.LOCAL_EVAL_DIR / "visual"
    d.mkdir(parents=True, exist_ok=True)
    p = d / "tasks.yaml"
    tasks = (yaml.safe_load(p.read_text()) or {}).get("tasks", []) if p.exists() else []
    have = {t["id"] for t in tasks}
    plan = ws.plan()
    for item in Visual.model_validate(read_json(vp)).items:
        tid = f"{ws.deck}__{item.scene}"
        img = ws.contact_dir / f"{item.scene}.png"
        if tid in have or not img.exists():
            continue
        shutil.copy2(img, d / f"{tid}.png")
        sc = plan.scene(item.scene)
        tasks.append({"id": tid, "image": f"{tid}.png", "goal": sc.goal, "beats": [b.text for b in sc.beats],
                      "expect": "ok" if item.kind == "ok" else item.kind})
        have.add(tid)
    p.write_text(yaml.safe_dump({"tasks": tasks}, sort_keys=False))
    return len(tasks)
