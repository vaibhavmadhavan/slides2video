"""Manim helpers API for templates and custom scenes (scene_catalogue.md §7).

    from s2v.helpers import *          # re-exports manim
    class VelocityIntuition(S2VScene):
        def construct(self):
            eq = self.eq("eq", r"v = \\alpha v + \\dots", parts=["lhs", "term_inertia", "rest"])
            with self.beat(0):
                self.play(Write(eq))

`s2v render` passes a SceneContext through the S2V_SCENE_CONTEXT environment variable. Every beat is
entered once, in order; `play` compresses run times to fit the beat; the beat is padded with `wait`
to exactly its audio duration plus the pause. In lint mode nothing is rendered: a snapshot of every
registered object is taken at the end of each beat and checked by s2v.lint.
"""
from __future__ import annotations

import json
import math
import os
import textwrap
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from manim import *  # noqa: F401,F403  (re-export for custom scenes)
from manim import (DOWN, LEFT, ORIGIN, RIGHT, UP, AnimationGroup, Circumscribe, Create, FadeIn, FadeOut,
                   ImageMobject, Indicate, MathTex, Mobject, MovingCameraScene, Rectangle, Succession,
                   SurroundingRectangle, Tex, Text, Underline, VGroup, Wait, Write, config)

from . import config as s2vconfig

__all__ = [n for n in dir() if not n.startswith("_")] + ["S2VScene", "TimingError", "SceneContext"]


class TimingError(Exception):
    """Raised when a beat's animations cannot fit its audio, or beats are entered out of order."""


# ---------------------------------------------------------------- context

@dataclass
class SceneContext:
    scene: str
    mode: str                     # lint | draft | final
    spec: dict
    beat_ids: list[str]
    durations: list[float]
    style: dict
    workspace: str
    slide_pngs: dict
    images: dict
    imports: list                 # continuity: [{"as": id, "def": object dict}]
    lint_out: str | None = None
    timing_out: str | None = None
    autofix: dict | None = None

    @classmethod
    def load(cls) -> "SceneContext":
        p = os.environ.get("S2V_SCENE_CONTEXT")
        if not p:
            raise RuntimeError("S2V_SCENE_CONTEXT is not set; render scenes with `s2v render`")
        d = json.loads(Path(p).read_text())
        return cls(**{k: d.get(k) for k in cls.__dataclass_fields__})


class _Roles:
    def __init__(self, d: dict, colors: bool):
        self._d = d
        self._colors = colors

    def __getattr__(self, k):
        if k.startswith("_"):
            raise AttributeError(k)
        v = self._d[k]
        if self._colors:
            seen = set()
            while not str(v).startswith("#") and v in self._d and v not in seen:
                seen.add(v)
                v = self._d[v]
            return ManimColor(v)
        return v

    def __getitem__(self, k):
        return getattr(self, k)


@dataclass
class Reg:
    id: str
    mob: Mobject
    kind: str
    role: str | None = None
    parent: str | None = None
    attached: bool = False
    words: int = 0
    bullet: bool = False


def _anchor_box(name: str):
    return s2vconfig.ANCHORS[name]


# ---------------------------------------------------------------- base scene

class S2VScene(MovingCameraScene):
    """Base class for templates and custom scenes."""

    def setup(self):
        super().setup()
        self.ctx = SceneContext.load()
        st = self.ctx.style
        self.palette = _Roles(st["palette"], colors=True)
        self.sizes = _Roles(st["sizes"], colors=False)
        self.fonts = st["fonts"]
        self.timing = st["timing"]
        self.layout = st["layout"]
        self.camera.background_color = self.palette.background
        self.fps = config.frame_rate
        self.registry: dict[str, Reg] = {}
        self._beat = -1
        self._in_beat = False
        self._frames = 0
        self._beat_used = 0.0
        self._beat_first: float | None = None
        self._snapshots: list[dict] = []
        self._beat_log: list[dict] = []
        self._camera_target: str | None = None
        self._lint = self.ctx.mode == "lint"

    # ------------------------------------------------------------ clock (frame-exact)
    def _frames_for(self, run_time: float) -> int:
        if run_time <= 0:
            return 0
        return len(np.arange(0, run_time, 1 / self.fps))

    @property
    def clock(self) -> float:
        return self._frames / self.fps

    def _raw_play(self, *anims, run_time: float):
        # Scene.play never calls back into self.play/self.wait, so this bypasses the beat checks.
        if run_time <= 0 or not anims:
            return
        MovingCameraScene.play(self, *anims, run_time=run_time)
        self._frames += self._frames_for(run_time)

    def _pad_to(self, t: float):
        n = round(t * self.fps) - self._frames
        if n > 0:
            rt = (n - 0.5) / self.fps          # renders exactly n frames
            self._raw_play(Wait(run_time=rt, frozen_frame=False), run_time=rt)

    # ------------------------------------------------------------ beats
    @contextmanager
    def beat(self, i: int):
        if self._in_beat:
            raise TimingError(f"beat {i} entered inside beat {self._beat}")
        if i != self._beat + 1:
            raise TimingError(f"beats must be entered once each, in order: got {i} after {self._beat}")
        if i >= len(self.ctx.durations):
            raise TimingError(f"beat {i} does not exist (scene has {len(self.ctx.durations)} beats)")
        start = self.timing["scene_head"] + sum(d + self.timing["beat_pause"] for d in self.ctx.durations[:i])
        self._pad_to(start)
        self._beat, self._in_beat = i, True
        self._beat_start = self.clock
        self._beat_used = 0.0
        self._beat_first = None
        d = self.ctx.durations[i]
        try:
            yield
        finally:
            self._in_beat = False
        if self._beat_used > d + 1e-3:
            raise TimingError(f"beat {i} uses {self._beat_used:.2f} s but its audio lasts {d:.2f} s")
        self._beat_log.append({"beat": self.ctx.beat_ids[i], "start": round(self._beat_start, 4),
                               "first_action": None if self._beat_first is None else round(self._beat_first, 4)})
        self._pad_to(start + d + self.timing["beat_pause"])
        if self._lint:
            self._snapshot(self.ctx.beat_ids[i])
        if i == len(self.ctx.durations) - 1:
            self._pad_to(start + d + self.timing["beat_pause"] + self.timing["scene_tail"])

    def remaining(self) -> float:
        return max(0.0, self.ctx.durations[self._beat] - self._beat_used)

    def play(self, *anims, run_time: float | None = None, **kwargs):
        """Inside a beat: default run times are compressed to fit what is left of the beat."""
        if not self._in_beat:
            raise TimingError("play() outside a beat; wrap animations in `with self.beat(i):`")
        if not anims:
            return
        want = run_time if run_time is not None else max(getattr(a, "run_time", 1.0) for a in anims)
        rt = min(want, self.remaining())
        if rt < 0.2:
            raise TimingError(f"beat {self._beat}: no time left for another animation "
                              f"({self.remaining():.2f} s left); do less in this beat")
        if self._beat_first is None:
            self._beat_first = self.clock
        self._raw_play(*anims, run_time=rt)
        self._beat_used += rt

    def fit(self, *anims, share: float = 0.5):
        self.play(*anims, run_time=max(0.2, self.remaining() * share))

    def wait(self, duration: float = 1.0, **kwargs):
        if not self._in_beat:
            raise TimingError("wait() outside a beat")
        rt = min(duration, self.remaining())
        if rt >= 1 / self.fps:
            self._raw_play(Wait(run_time=rt, frozen_frame=False), run_time=rt)
            self._beat_used += rt

    # ------------------------------------------------------------ registry
    def register(self, id: str, mob: Mobject, role: str | None = "body", kind: str = "shape",
                 parent: str | None = None, attached: bool = False, words: int = 0, bullet: bool = False):
        self.registry[id] = Reg(id, mob, kind, role, parent, attached, words, bullet)
        if getattr(mob, "_s2v_size", None) and mob.height > 0:
            mob._s2v_h0 = mob.height     # effective size later = size x height / h0 x zoom
        return mob

    def obj(self, id: str) -> Mobject:
        if id not in self.registry:
            raise KeyError(f"unknown object id {id!r}")
        return self.registry[id].mob

    # ------------------------------------------------------------ builders
    def _wrap(self, s: str, width: int | None = None) -> str:
        width = width or self.layout["wrap_chars"]
        return "\n".join(textwrap.fill(line, width=width) if len(line) > width else line for line in s.split("\n"))

    def text(self, id: str, s: str, role: str = "body", color: str = "text", mono: bool = False,
             wrap: int | None = None, register: bool = True) -> Mobject:
        size = self.sizes[role]
        if "$" in s:
            mob = Tex(self._wrap(s, wrap).replace("\n", r"\\"), font_size=size, color=self.palette[color])
        else:
            mob = Text(self._wrap(s, wrap), font=self.fonts["mono" if mono else "text"], font_size=size,
                       color=self.palette[color], line_spacing=0.8)
        mob._s2v_size = size
        if register:
            self.register(id, mob, role=role, kind="text", words=len(s.split()))
        return mob

    def eq(self, id: str, latex: str, parts=None, role: str = "equation", color: str = "text") -> Mobject:
        """parts: [{"id", "tex"}], [(id, tex)], or a list of ids (latex is split at top-level =, +, -
        into that many contiguous groups). Parts are addressable as eq["part_id"]."""
        size = self.sizes[role]
        parts = _normalize_parts(latex, parts)
        if parts:
            mob = S2VTex(*[p["tex"] for p in parts], font_size=size, color=self.palette[color])
            mob._s2v_parts = {}
            for p, sub in zip(parts, mob.submobjects):
                sub._s2v_size = size
                mob._s2v_parts[p["id"]] = sub
                self.register(p["id"], sub, role=role, kind="part", parent=id, attached=True)
        else:
            mob = S2VTex(latex, font_size=size, color=self.palette[color])
            mob._s2v_parts = {}
        mob._s2v_size = size
        self.register(id, mob, role=role, kind="tex", words=max(1, len(latex) // 8))
        return mob

    def slide_image(self, id: str, path: str, anchor: str = "full") -> Mobject:
        img = ImageMobject(path)
        self.fit_to(img, anchor, grow=True)
        self.register(id, img, role=None, kind="image")
        return img

    def axes(self, id: str, x_range, y_range, x_label=None, y_label=None, anchor: str = "body") -> Mobject:
        box = _anchor_box(anchor)
        w, h = (box[2] - box[0]) * 0.85, (box[3] - box[1]) * 0.85
        ax = Axes(x_range=list(x_range), y_range=list(y_range), x_length=w, y_length=h, tips=False,
                  axis_config={"color": self.palette.muted, "include_numbers": False, "stroke_width": 2})
        labels = VGroup()
        size = self.sizes.caption
        for v in np.arange(x_range[0], x_range[1] + 1e-9, x_range[2] if len(x_range) > 2 else 1):
            t = Text(_num(v), font=self.fonts["text"], font_size=size, color=self.palette.muted)
            t.next_to(ax.c2p(v, y_range[0]), DOWN, buff=0.15)
            labels.add(t)
        for v in np.arange(y_range[0], y_range[1] + 1e-9, y_range[2] if len(y_range) > 2 else 1):
            t = Text(_num(v), font=self.fonts["text"], font_size=size, color=self.palette.muted)
            t.next_to(ax.c2p(x_range[0], v), LEFT, buff=0.15)
            labels.add(t)
        group = VGroup(ax, labels)
        for lab, where, d in ((x_label, ax.x_axis.get_end(), DOWN + RIGHT), (y_label, ax.y_axis.get_end(), UP + RIGHT)):
            if lab:
                m = MathTex(lab, font_size=self.sizes.label, color=self.palette.text) if any(c in lab for c in "\\^_") \
                    else Text(lab, font=self.fonts["text"], font_size=self.sizes.label, color=self.palette.text)
                m.next_to(where, d, buff=0.1)
                group.add(m)
        group._s2v_axes = ax
        self.place(group, anchor)
        self.register(id, group, role="caption", kind="axes")
        return group

    def bullets(self, id: str, items: list[dict], title: str | None = None, anchor: str = "body") -> Mobject:
        rows = VGroup()
        for it in items:
            dot = Text("•" if it.get("level", 0) == 0 else "–", font=self.fonts["text"],
                       font_size=self.sizes.body, color=self.palette.accent1)
            t = self.text(it["id"], it["text"], role="body", register=False,
                          wrap=self.layout["wrap_chars"] - 4 * it.get("level", 0))
            row = VGroup(dot, t).arrange(RIGHT, buff=0.25, aligned_edge=UP)
            row._s2v_size = self.sizes.body
            self.register(it["id"], row, role="body", kind="item", parent=id, attached=True,
                          words=len(it["text"].split()), bullet=True)
            rows.add(row)
        rows.arrange(DOWN, aligned_edge=LEFT, buff=0.32)
        for row, it in zip(rows, items):
            row.shift(RIGHT * 0.6 * it.get("level", 0))
        group = VGroup(rows)
        self.fit_to(rows, anchor, align="top_left")
        if title:
            t = self.text(f"{id}__title", title, role="title", register=False)
            self.register(f"{id}__title", t, role="title", kind="text", parent=id, attached=True,
                          words=len(title.split()))
            self.fit_to(t, "title")
            group.add(t)
        self.register(id, group, role="body", kind="bullets")
        return group

    def label(self, target: Mobject, s: str, dir=DOWN, id: str | None = None, parent: str | None = None) -> Mobject:
        t = Text(s, font=self.fonts["text"], font_size=self.sizes.label, color=self.palette.highlight)
        t._s2v_size = self.sizes.label
        t.next_to(target, dir, buff=0.2)
        if id:
            self.register(id, t, role="label", kind="label", parent=parent, attached=True, words=len(s.split()))
        return t

    def highlight(self, target: Mobject, style: str = "box", color: str = "highlight", label: str | None = None,
                  id: str | None = None):
        """Returns an animation (and registers the highlight + label when id is given)."""
        c = self.palette[color]
        if style == "underline":
            mark = Underline(target, color=c, buff=0.06)
            anims = [Create(mark)]
        elif style == "color":
            mark = None
            anims = [target.animate.set_color(c)]
        else:
            mark = SurroundingRectangle(target, color=c, buff=0.08, stroke_width=3)
            anims = [Create(mark)]
        lab = None
        if label:
            lab = self.label(mark if mark is not None else target, label, DOWN,
                             id=f"{id}__label" if id else None, parent=id)
            anims.append(FadeIn(lab))
        if id and mark is not None:
            self.register(f"hl:{id}", mark, role=None, kind="highlight", parent=id, attached=True)
        return AnimationGroup(*anims)

    # ------------------------------------------------------------ layout
    def place(self, mob: Mobject, anchor: str):
        box = _anchor_box(anchor)
        mob.move_to([(box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 0])
        return mob

    def fit_to(self, mob: Mobject, anchor: str, grow: bool = False, align: str = "center"):
        box = _anchor_box(anchor)
        w, h = box[2] - box[0], box[3] - box[1]
        if mob.width > 0 and mob.height > 0:
            k = min(w / mob.width, h / mob.height)
            if k < 1 or grow:
                mob.scale(k * (0.98 if grow else 1))
        if align == "top_left":
            mob.move_to([box[0] + mob.width / 2, box[3] - mob.height / 2, 0])
        else:
            mob.move_to([(box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 0])
        return mob

    # ------------------------------------------------------------ camera
    def _framing(self, target: Mobject | None, img_limit: float | None = None):
        if target is None:
            return np.array(ORIGIN), s2vconfig.FRAME_W
        w = max(target.width, target.height * s2vconfig.FRAME_W / s2vconfig.FRAME_H) * s2vconfig.CLOSEUP_PADDING
        w = max(w, s2vconfig.MIN_FRAME_WIDTH, img_limit or 0)
        return target.get_center(), min(w, s2vconfig.FRAME_W)

    def camera_to(self, move: str, target=None, run_time: float | None = None):
        """§3 vocabulary. Instant moves apply now; animated moves are played (inside a beat)."""
        anim = self.camera_anim(move, target, run_time)
        if anim is not None:
            self.play(anim, run_time=run_time or s2vconfig.CAMERA_MOVES[move][0])

    def camera_anim(self, move: str, target=None, run_time: float | None = None, img_limit: float | None = None):
        frame = self.camera.frame
        tid = target if isinstance(target, str) else None
        if isinstance(target, str):
            target = self._resolve_target(target)
        self._camera_target = tid if move not in ("WIDE",) and target is not None else None
        if move == "WIDE" or (move in ("PULL BACK", "CUT") and target is None):
            c, w = np.array(ORIGIN), s2vconfig.FRAME_W
            self._camera_target = None
        elif move == "PAN":
            c, w = target.get_center(), frame.width
        else:
            c, w = self._framing(target, img_limit)
        instant = move in ("CLOSE-UP", "CUT") or (run_time is not None and run_time <= 0)
        if instant:
            frame.move_to(c).set(width=w)
            return None
        return frame.animate.move_to(c).set(width=w)

    def _resolve_target(self, tid: str) -> Mobject:
        if tid in s2vconfig.ANCHORS:
            b = _anchor_box(tid)
            r = Rectangle(width=b[2] - b[0], height=b[3] - b[1])
            r.move_to([(b[0] + b[2]) / 2, (b[1] + b[3]) / 2, 0])
            return r
        return self.obj(tid)

    # ------------------------------------------------------------ continuity
    def import_object(self, scene: str, id: str) -> Mobject:
        for imp in self.ctx.imports or []:
            if imp.get("scene") == scene and imp["def"]["id"] == id:
                return self.obj(imp.get("as") or id)
        raise KeyError(f"{scene}:{id} is not imported by this scene's spec")

    # ------------------------------------------------------------ lint snapshot
    def _visible_set(self):
        fam = set()
        for m in self.mobjects:
            fam.update(m.get_family())
        return fam

    def _snapshot(self, beat_id: str):
        fam = self._visible_set()
        frame = self.camera.frame
        zoom = s2vconfig.FRAME_W / frame.width
        objs = []
        for r in self.registry.values():
            if r.mob not in fam or r.kind == "region":
                continue
            if r.mob.width <= 1e-6 and r.mob.height <= 1e-6:
                continue
            size = None
            base = getattr(r.mob, "_s2v_size", None)
            h0 = getattr(r.mob, "_s2v_h0", None)
            if base and h0:
                size = float(base) * (r.mob.height / h0) * zoom
            elif base:
                size = float(base) * zoom
            objs.append({"id": r.id, "kind": r.kind, "role": r.role, "parent": r.parent, "attached": r.attached,
                         "words": r.words, "bullet": r.bullet, "size": size,
                         "box": [float(r.mob.get_left()[0]), float(r.mob.get_bottom()[1]),
                                 float(r.mob.get_right()[0]), float(r.mob.get_top()[1])]})
        self._snapshots.append({"beat": beat_id, "frame": [float(frame.get_center()[0]), float(frame.get_center()[1]),
                                                           float(frame.width), float(frame.height)],
                                "camera_target": self._camera_target, "objects": objs})

    def tear_down(self):
        super().tear_down()
        if self._beat != len(self.ctx.durations) - 1:
            raise TimingError(f"scene ended after beat {self._beat}; every beat must be entered "
                              f"({len(self.ctx.durations)} beats)")
        if self.ctx.lint_out:
            Path(self.ctx.lint_out).write_text(json.dumps({"snapshots": self._snapshots}, indent=1))
        if self.ctx.timing_out:
            Path(self.ctx.timing_out).write_text(json.dumps({"beats": self._beat_log, "frames": self._frames,
                                                             "fps": self.fps}, indent=1))


def _num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


class S2VTex(MathTex):
    """MathTex whose parts can be looked up by id: eq["term_inertia"]."""

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._s2v_parts[key]
        return super().__getitem__(key)


def _normalize_parts(latex: str, parts) -> list[dict]:
    if not parts:
        return []
    if isinstance(parts[0], dict):
        return list(parts)
    if isinstance(parts[0], (tuple, list)):
        return [{"id": a, "tex": b} for a, b in parts]
    from .specs.prefill import split_top_level
    chunks = split_top_level(latex)
    n = len(parts)
    if len(chunks) < n:
        raise ValueError(f"cannot split {latex!r} into {n} parts")
    base, extra = divmod(len(chunks), n)
    out, i = [], 0
    for k, pid in enumerate(parts):
        take = base + (1 if k < extra else 0)
        out.append({"id": pid, "tex": "".join(chunks[i:i + take])})
        i += take
    return out
