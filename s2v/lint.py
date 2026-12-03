"""Layout and timing lint rules (scene_catalogue.md §6). Pure Python.

The Manim side (s2v.helpers.S2VScene in lint mode) produces one snapshot per beat end:
the camera frame and every registered visible object with its bounding box, kind, role,
effective font size and attachment. These functions turn snapshots into issues.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import config
from .timing import SceneFit

TEXT_KINDS = {"text", "bullets", "tex", "image", "table", "code", "item", "part", "label", "node"}


@dataclass
class Obj:
    id: str
    kind: str
    box: tuple[float, float, float, float]      # x0, y0, x1, y1 (frame units, y up)
    role: str | None = None
    size: float | None = None                   # effective font size (font_size x zoom)
    parent: str | None = None                   # parts/items: owning object; labels/highlights: target
    attached: bool = False                      # label / highlight / child: never an overlap with its parent
    words: int = 0
    bullet: bool = False


@dataclass
class Snapshot:
    beat: str
    frame: tuple[float, float, float, float]    # centre x, centre y, width, height
    objects: list[Obj] = field(default_factory=list)
    camera_target: str | None = None


def _area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter(a, b):
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def root_of(o: Obj, by_id: dict[str, Obj]) -> str:
    seen = set()
    cur = o
    while cur.parent and cur.parent in by_id and cur.id not in seen:
        seen.add(cur.id)
        cur = by_id[cur.parent]
    return cur.id if not cur.parent else cur.parent


def safe_area(frame, margin_x: float, margin_y: float):
    cx, cy, w, h = frame
    k = w / config.FRAME_W
    mx, my = margin_x * k, margin_y * k
    return (cx - w / 2 + mx, cy - h / 2 + my, cx + w / 2 - mx, cy + h / 2 - my)


def lint_snapshot(s: Snapshot, style) -> list[dict]:
    issues = []
    by_id = {o.id: o for o in s.objects}
    wide = s.frame[2] >= config.FRAME_W - 1e-3
    sa = safe_area(s.frame, style.layout.margin_x, style.layout.margin_y)
    tol = config.LINT_FRAME_TOL
    mins = style.min_sizes.model_dump()
    # L1 off-frame: everything in a wide frame; only the camera target when zoomed in
    for o in s.objects:
        if o.attached and o.kind not in ("label",):
            continue
        if not wide and o.id != s.camera_target:
            continue
        b = o.box
        over = max(sa[0] - b[0], b[2] - sa[2], sa[1] - b[1], b[3] - sa[3])
        if over > tol:
            issues.append({"rule": "L1", "severity": "error", "beat": s.beat, "objects": [o.id],
                           "detail": f"{o.id} leaves the safe area by {over:.2f} units"})
    # L2 overlap between unrelated text/tex/image boxes
    cands = [o for o in s.objects if o.kind in TEXT_KINDS and (not o.attached or o.kind == "label")]
    for i, a in enumerate(cands):
        for b in cands[i + 1:]:
            ra, rb = root_of(a, by_id), root_of(b, by_id)
            if ra == rb or a.parent == b.id or b.parent == a.id or ra == b.id or rb == a.id:
                continue
            small = min(_area(a.box), _area(b.box))
            if small <= 0:
                continue
            frac = _inter(a.box, b.box) / small
            if frac > config.LINT_OVERLAP_FRACTION:
                issues.append({"rule": "L2", "severity": "error", "beat": s.beat, "objects": [a.id, b.id],
                               "detail": f"overlap {frac:.0%} of the smaller box"})
    # L3 text size
    for o in s.objects:
        if o.size is None or not o.role or o.role not in mins:
            continue
        if wide or o.id == s.camera_target or (o.parent and o.parent == s.camera_target):
            if o.size + 1e-6 < mins[o.role]:
                issues.append({"rule": "L3", "severity": "error", "beat": s.beat, "objects": [o.id],
                               "detail": f"effective size {o.size:.1f} below minimum {mins[o.role]} for {o.role}"})
    # L4 density
    words_visible = sum(o.words for o in s.objects)
    bullets_visible = sum(1 for o in s.objects if o.bullet)
    if words_visible > style.layout.max_words_visible or bullets_visible > style.layout.max_bullets:
        issues.append({"rule": "L4", "severity": "warning", "beat": s.beat, "objects": [],
                       "detail": f"{words_visible} words / {bullets_visible} bullets visible"})
    return issues


def lint_timing(fit: SceneFit, beat_ids: list[str], durations: list[float], pause: float) -> tuple[list[dict], list[dict]]:
    """T1 overruns, T3 fast camera, L5 idle stretches. Returns (issues, timing entries)."""
    issues, timing = [], []
    idle_run = 0.0
    for bid, f, d in zip(beat_ids, fit.beats, durations):
        if f.overrun:
            issues.append({"rule": "T1", "severity": "error", "beat": bid, "objects": [],
                           "detail": f"needs {f.needed:.2f} s at minimum run times, has {d:.2f} s"})
            timing.append({"beat": bid, "needed": f.needed, "available": d})
        if "T3" in f.notes:
            issues.append({"rule": "T3", "severity": "warning", "beat": bid, "objects": [],
                           "detail": "camera move shorter than 0.5 s"})
        visible_change = [s for s in f.slots if s.verb not in ("hold",) and (s.run_time > 0 or s.index == -1)]
        if visible_change:
            first = min(s.start for s in visible_change)
            idle_run += first
            if idle_run > config.LINT_IDLE_SECONDS:
                issues.append({"rule": "L5", "severity": "warning", "beat": bid, "objects": [],
                               "detail": f"{idle_run:.1f} s without a visual change"})
            idle_run = max(0.0, d + pause - max(s.start + s.run_time for s in visible_change))
        else:
            idle_run += d + pause
            if idle_run > config.LINT_IDLE_SECONDS:
                issues.append({"rule": "L5", "severity": "warning", "beat": bid, "objects": [],
                               "detail": f"{idle_run:.1f} s without a visual change"})
    return issues, timing
