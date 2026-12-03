"""Timing fit (scene_catalogue.md §4 "Timing fit"). Pure Python; templates and lint share it.

Each beat lasts exactly its audio duration `d` plus `beat_pause`. Actions are laid out at their
default run times; if they do not fit, run times shrink (never below each verb's minimum) until
they do. Audio is never stretched. A scene is: scene_head, beats, scene_tail.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from . import config

VERB_KEYS = set(config.VERBS)


def action_verb(action: dict) -> str:
    for k in action:
        if k in VERB_KEYS:
            return k
    raise KeyError(f"action has no verb: {action}")


def _target_chars(action: dict, objects: dict[str, dict]) -> int:
    args = action.get("write")
    tid = args.get("target") if isinstance(args, dict) else args
    obj = objects.get(tid or "", {})
    for key in ("text", "latex"):
        if obj.get(key):
            return len(obj[key])
    if obj.get("kind") == "bullets":
        return sum(len(i.get("text", "")) for i in obj.get("items", [])) + len(obj.get("title") or "")
    if obj.get("kind") == "code":
        return sum(len(x) for x in obj.get("lines", []))
    if obj.get("label"):
        return len(obj["label"])
    return 20


def run_times(action: dict, objects: dict[str, dict]) -> tuple[float, float]:
    """(default, minimum) run time for one action."""
    verb = action_verb(action)
    default, minimum = config.VERBS[verb]
    if verb == "write":
        default = min(2.5, 0.6 + 0.03 * _target_chars(action, objects))
    if "run_time" in action and action["run_time"] is not None:
        default = max(float(action["run_time"]), minimum)
    return float(default), float(minimum)


def camera_run_time(entry: dict | None, beat_index: int) -> tuple[float, float]:
    if not entry:
        return 0.0, 0.0
    move = entry["move"]
    default = config.CAMERA_MOVES[move][0]
    if move == "WIDE" and beat_index == 0:
        default = 0.0
    if entry.get("run_time") is not None:
        default = float(entry["run_time"])
    minimum = 0.0 if default == 0 else min(default, config.LINT_FAST_CAMERA)
    return default, minimum


@dataclass
class Slot:
    index: int          # -1 = camera move
    verb: str
    start: float
    run_time: float


@dataclass
class BeatFit:
    duration: float
    slots: list[Slot]
    length: float               # end of the last action
    scale: float
    overrun: bool = False
    needed: float = 0.0         # timeline length at minimum run times
    notes: list[str] = field(default_factory=list)

    @property
    def first_start(self) -> float | None:
        acts = [s for s in self.slots if s.index >= 0]
        return min((s.start for s in acts), default=None)


def _layout(actions, rts, d) -> list[tuple[float, float]]:
    out = []
    end = 0.0
    for i, (a, rt) in enumerate(zip(actions, rts)):
        if a.get("at") is not None and i > 0:
            start = float(a["at"]) * d
        elif a.get("with_prev") and i > 0:
            start = out[i - 1][0]
        else:
            start = end if i > 0 else 0.0
        out.append((start, rt))
        end = max(end, start + rt)
    return out


def _length(lay, cam_rt) -> float:
    return max([s + r for s, r in lay] + [cam_rt, 0.0])


def fit_beat(actions: list[dict], d: float, objects: dict[str, dict], camera: dict | None = None,
             beat_index: int = 0) -> BeatFit:
    defaults, mins = zip(*[run_times(a, objects) for a in actions]) if actions else ((), ())
    cam_def, cam_min = camera_run_time(camera, beat_index)

    def at_scale(s: float):
        rts = [max(m, s * x) if x > 0 else 0.0 for x, m in zip(defaults, mins)]
        cam = max(cam_min, s * cam_def) if cam_def > 0 else 0.0
        lay = _layout(actions, rts, d)
        return lay, cam, _length(lay, cam)

    lay, cam, length = at_scale(1.0)
    scale = 1.0
    if length > d + 1e-9:
        lay0, cam0, needed = at_scale(0.0)
        if needed > d + 1e-9:
            slots = [Slot(i, action_verb(a), s, r) for i, (a, (s, r)) in enumerate(zip(actions, lay0))]
            if cam_def or camera:
                slots.insert(0, Slot(-1, "camera", 0.0, cam0))
            return BeatFit(d, slots, needed, 0.0, overrun=True, needed=round(needed, 3))
        lo, hi = 0.0, 1.0
        for _ in range(40):
            mid = (lo + hi) / 2
            if at_scale(mid)[2] <= d:
                lo = mid
            else:
                hi = mid
        scale = lo
        lay, cam, length = at_scale(scale)
    slots = [Slot(i, action_verb(a), round(s, 4), round(r, 4)) for i, (a, (s, r)) in enumerate(zip(actions, lay))]
    if camera:
        slots.insert(0, Slot(-1, "camera", 0.0, round(cam, 4)))
    fit = BeatFit(d, slots, round(length, 4), round(scale, 4), needed=round(at_scale(0.0)[2], 3))
    if camera and camera["move"] not in ("CUT", "CLOSE-UP") and 0 < cam < config.LINT_FAST_CAMERA:
        fit.notes.append("T3")
    return fit


@dataclass
class SceneFit:
    beats: list[BeatFit]
    beat_actions: list[list[dict]]      # possibly changed by auto-fix
    starts: list[float]                 # beat start times within the scene
    total: float
    autofix: list[str]


def fit_scene(beats: list[dict], durations: list[float], objects: dict[str, dict], camera: list[dict],
              timing) -> SceneFit:
    """Fits every beat. T1 auto-fix: move trailing actions of an overrunning beat to the next beat
    when the next beat then still fits."""
    acts = [copy.deepcopy(b.get("do", [])) for b in beats]
    cam_by_beat = {c["beat"]: c for c in camera or []}
    autofix = []
    fits: list[BeatFit] = []
    i = 0
    while i < len(acts):
        f = fit_beat(acts[i], durations[i], objects, cam_by_beat.get(i), i)
        moved = 0
        while f.overrun and i + 1 < len(acts) and len(acts[i]) - moved > 1:
            trial_here = acts[i][: len(acts[i]) - moved - 1]
            tail = acts[i][len(acts[i]) - moved - 1:]
            carried = [{k: v for k, v in a.items() if k not in ("at", "with_prev")} if j == 0
                       else {k: v for k, v in a.items() if k != "at"} for j, a in enumerate(tail)]
            nxt = carried + acts[i + 1]
            f_here = fit_beat(trial_here, durations[i], objects, cam_by_beat.get(i), i)
            f_next = fit_beat(nxt, durations[i + 1], objects, cam_by_beat.get(i + 1), i + 1)
            if not f_here.overrun and not f_next.overrun:
                acts[i], acts[i + 1] = trial_here, nxt
                autofix.append(f"beat {i}: moved {len(tail)} trailing action(s) to beat {i + 1}")
                f = f_here
                break
            moved += 1
        fits.append(f)
        i += 1
    starts, t = [], timing.scene_head
    for d in durations:
        starts.append(round(t, 4))
        t += d + timing.beat_pause
    total = round(t + timing.scene_tail, 4)
    return SceneFit(fits, acts, starts, total, autofix)


def scene_length(durations: list[float], timing) -> float:
    return round(timing.scene_head + sum(d + timing.beat_pause for d in durations) + timing.scene_tail, 4)
