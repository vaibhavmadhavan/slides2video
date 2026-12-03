"""S6 specs: code writes what it can; the rest is queued for the spec writer / custom coder."""
from __future__ import annotations

from .. import config
from ..cache import Manifest
from ..util import atomic_write_yaml, read_yaml
from .prefill import prefill
from .validate import validate_spec_data


def spec_key(ws, scene, deck, style, who: str) -> str:
    sc = scene.model_dump(mode="json", by_alias=True)
    beats = sc.pop("beats", [])
    sc["beat_ids"] = [b["id"] for b in beats]
    if who in ("code", "fallback"):
        sc["beat_text"] = [b["text"] for b in beats]   # code specs are free to rebuild
        from ..ingest.latex import latex_available
        sc["latex"] = latex_available()                 # installing LaTeX rebuilds them with real maths
    slides = [deck.slide(i).model_dump(mode="json") for i in scene.slides]
    cont = [f"{u.scene}:{u.object}" for u in scene.continuity.uses]
    # pre-fill code changes rebuild code specs only; an accepted model-written spec stays valid
    version = config.major_minor(config.TEMPLATE_VERSION)
    if who in ("code", "fallback"):
        version += "/" + config.SPEC_PREFILL_VERSION
    return Manifest.key(version,
                        {"scene": sc, "slides": slides, "catalogue": config.CATALOGUE_VERSION,
                         "layout": style.layout.model_dump(), "sizes": style.sizes.model_dump(),
                         "continuity": cont, "who": who})


def load_specs(ws) -> dict[str, dict]:
    out = {}
    if ws.specs_dir.exists():
        for p in ws.specs_dir.glob("*.yaml"):
            try:
                out[p.stem] = read_yaml(p)
            except Exception:
                pass
    return out


def validate_scene_spec(ws, scene_id: str, spec: dict | None = None, with_timing: bool = True):
    plan = ws.plan()
    deck = ws.deck_data()
    style = ws.style()
    if spec is None:
        path = ws.spec_path(scene_id)
        if not path.exists():
            return [f"{ws.rel(path)} does not exist"], []
        try:
            spec = read_yaml(path)
        except Exception as e:
            return [f"YAML parse error: {e}"], []
    durs = None
    d = ws.durations()
    if with_timing and d is not None:
        durs = {k: v.seconds for k, v in d.beats.items()}
    return validate_spec_data(spec, plan, deck, durs, style, load_specs(ws))


def run_specs(ws, log=print) -> dict:
    """Writes code specs; writes pre-fills for model scenes. Returns what still needs Claude."""
    plan = ws.plan()
    deck = ws.deck_data()
    style = ws.style()
    man = Manifest(ws)
    res = {"code": [], "cached": [], "model": [], "coder": [], "invalid_code": []}
    for scene in plan.ordered_scenes():
        spec, who = prefill(scene, deck, plan)
        key = spec_key(ws, scene, deck, style, who)
        unit = f"S6/{scene.id}"
        entry = man.get(unit) or {}
        spec_path = ws.spec_path(scene.id)
        if who in ("code", "fallback"):
            if man.fresh(unit, key):
                res["cached"].append(scene.id)
                continue
            atomic_write_yaml(spec_path, spec)
            errs, _ = validate_spec_data(spec, plan, deck, None, style)
            if errs:
                res["invalid_code"].append((scene.id, errs[:3]))
            man.put(unit, key, [ws.rel(spec_path)], who=who, accepted=not errs)
            res["code"].append(scene.id)
            continue
        # model-written: keep an accepted spec while its key is unchanged
        if entry.get("key") == key and entry.get("accepted") and spec_path.exists():
            res["cached"].append(scene.id)
            continue
        atomic_write_yaml(ws.prefill_path(scene.id), spec)
        man.put(unit, key, [ws.rel(ws.prefill_path(scene.id))], who=who, accepted=False)
        res["coder" if who == "coder" else "model"].append(scene.id)
    man.save()
    return res


def accept_spec(ws, scene_id: str) -> tuple[bool, list[str]]:
    """Marks a model-written spec as accepted for the current key if it validates (no timing: S7 checks it)."""
    errs, _ = validate_scene_spec(ws, scene_id, with_timing=False)
    man = Manifest(ws)
    e = man.get(f"S6/{scene_id}")
    if e is not None and not errs:
        e["accepted"] = True
        outs = set(e.get("outputs", []))
        outs.add(ws.rel(ws.spec_path(scene_id)))
        e["outputs"] = sorted(outs)
        man.save()
    return not errs, errs
