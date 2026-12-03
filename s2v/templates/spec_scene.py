"""SpecScene: renders any declarative scene spec (all catalogue types except custom)."""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from manim import (rush_from, DOWN, LEFT, ORIGIN, RIGHT, UP, AnimationGroup, Arrow, Circle, Circumscribe, Create,
                   Difference, Dot, FadeIn, FadeOut, GrowArrow, Indicate, Line, MathTex, Rectangle,
                   ReplacementTransform, RoundedRectangle, Succession, SurroundingRectangle, Transform,
                   TransformMatchingTex, Underline, ValueTracker, VGroup, Wait, Write, always_redraw)
from manim.animation.animation import prepare_animation

from .. import config as C
from ..helpers import S2VScene, _anchor_box
from ..specs.prefill import paginate
from ..specs.validate import verb_args
from ..timing import fit_scene

DIRS = {"UP": UP, "DOWN": DOWN, "LEFT": LEFT, "RIGHT": RIGHT}


def _center(box):
    return np.array([(box[0] + box[2]) / 2, (box[1] + box[3]) / 2, 0.0])


def _box_exit(mob, u) -> float:
    """Distance from a mobject's centre to its bounding-box edge along unit direction u."""
    hw, hh = mob.width / 2, mob.height / 2
    tx = hw / abs(u[0]) if abs(u[0]) > 1e-9 else float("inf")
    ty = hh / abs(u[1]) if abs(u[1]) > 1e-9 else float("inf")
    return min(tx, ty)


def _nonempty(anim):
    """None for an animation group with nothing in it (Manim refuses to play those)."""
    if anim is None:
        return None
    if isinstance(anim, AnimationGroup):
        subs = [_nonempty(x) for x in anim.animations]
        if not any(x is not None for x in subs):
            return None
    return anim


class SpecScene(S2VScene):
    def construct(self):
        self.spec = self.ctx.spec
        self.typ = self.spec["type"]
        self.defs = {o["id"]: o for o in self.spec["objects"]}
        self.fix = self.ctx.autofix or {}
        self.layout_name = self.fix.get("layout") or self.spec.get("layout")
        self.shown: set[str] = set()
        self.hl: dict[str, dict] = {}
        self.dim = None
        self.pages: dict[str, list[list[int]]] = {}
        self.cursor = None
        self.state_rows = None
        self.trackers: dict[str, ValueTracker] = {}
        self.divider = None
        self.build_all()
        timing = SimpleNamespace(**self.timing)
        fit = fit_scene(self.spec["beats"], self.ctx.durations, self.defs, self.spec.get("camera") or [], timing)
        cams = {c["beat"]: c for c in self.spec.get("camera") or []}
        if self.typ == "fallback_slide" and not self._lint:
            rate = (C.FRAME_W - 13.5) / max(1.0, fit.total)
            self.camera.frame.add_updater(lambda m, dt: m.set(width=max(13.5, m.width - rate * dt)))
        for i, (actions, bf) in enumerate(zip(fit.beat_actions, fit.beats)):
            with self.beat(i):
                self.run_beat(i, actions, bf, cams.get(i))

    # ------------------------------------------------------------ building
    def build_all(self):
        for imp in self.ctx.imports or []:
            d = dict(imp["def"], id=imp.get("as") or imp["def"]["id"])
            self.defs[d["id"]] = d
            self.build(d)
            self.add(self.obj(d["id"]))
            self.shown.add(d["id"])
        for o in self.spec["objects"]:
            if o["kind"] != "group":
                self.build(o)
        for o in self.spec["objects"]:
            if o["kind"] == "group":
                self.register(o["id"], VGroup(*[self.obj(m) for m in o["members"]]), kind="group", role=None)
        self.layout_presets()
        for o in self.spec["objects"]:
            self.position(o)
        for o in self.spec["objects"]:
            if o["kind"] == "image":
                self.build_regions(o)
        for oid, k in (self.fix.get("scale") or {}).items():
            if oid in self.registry:
                self.obj(oid).scale(max(C.LINT_MIN_GROUP_SCALE, float(k)))

    def color(self, o, default="text"):
        return self.palette[o.get("color") or default]

    def build(self, o):
        k, oid = o["kind"], o["id"]
        if k == "text":
            m = self.text(oid, o["text"], role=o.get("size", "body"), color=o.get("color", "text"), mono=o.get("mono", False))
        elif k == "tex":
            m = self.eq(oid, o["latex"], parts=o.get("parts"), role=o.get("size", "equation"), color=o.get("color", "text"))
        elif k == "bullets":
            m = self.build_bullets(o)
        elif k == "image":
            m = self.build_image(o)
        elif k == "table":
            m = self.build_table(o)
        elif k == "code":
            m = self.build_code(o)
        elif k == "axes":
            m = self.axes(oid, o["x_range"], o["y_range"], o.get("x_label"), o.get("y_label"),
                          anchor=o["position"] if isinstance(o.get("position"), str) else "body")
        elif k == "graph":
            m = self.build_graph(o)
        elif k == "points":
            ax = self.obj(o["axes"])._s2v_axes
            m = VGroup(*[Dot(ax.c2p(x, y), color=self.color(o, "accent2"), radius=0.06) for x, y in o["data"]])
            self.register(oid, m, kind="shape", role=None)
        elif k == "tracker":
            m = self.build_tracker(o)
        elif k == "node":
            m = self.build_node(o)
        elif k == "edge":
            m = None   # needs node positions; built in layout_presets
        elif k == "shape":
            m = self.build_shape(o)
        else:
            m = None
        return m

    def build_bullets(self, o):
        oid = o["id"]
        items = o["items"]
        anchor = o["position"] if isinstance(o.get("position"), str) else ("left" if oid == "left" else
                                                                        "right" if oid == "right" else "body")
        per_page = self.fix.get("bullets_per_page", C.LIMITS["bullets_per_page"])
        pages = paginate(items, per_page, C.LIMITS["words_visible"]) if self.typ != "comparison" else [list(range(len(items)))]
        self.pages[oid] = pages
        wrap = self.layout["wrap_chars"] if anchor in ("body", "full") else self.layout["wrap_chars"] // 2
        rows_all = VGroup()
        for page in pages:
            rows = VGroup()
            for i in page:
                it = items[i]
                lvl = it.get("level", 0)
                dot = self.text(f"{it['id']}__dot", "•" if lvl == 0 else "–", role="body", color="accent1", register=False)
                t = self.text(f"{it['id']}__t", it["text"], role="body", register=False, wrap=wrap - 4 * lvl)
                row = VGroup(dot, t).arrange(RIGHT, buff=0.25, aligned_edge=UP)
                row._s2v_size = self.sizes.body
                rows.add(row)
            rows.arrange(DOWN, aligned_edge=LEFT, buff=0.32)
            for row, i in zip(rows, page):
                row.shift(RIGHT * 0.6 * items[i].get("level", 0))
            box = _anchor_box(anchor)
            top = box[3] - (0.9 if anchor in ("left", "right") and o.get("title") else 0)
            self._fit_box(rows, (box[0], box[1], box[2], top), align="top_left")
            for row, i in zip(rows, page):
                self.register(items[i]["id"], row, role="body", kind="item", parent=oid, attached=True,
                              words=len(items[i]["text"].split()), bullet=True)
            rows_all.add(rows)
        group = VGroup(rows_all)
        if o.get("title"):
            t = self.text(f"{oid}__title", o["title"], role="title" if anchor == "body" else "label",
                          color="text" if anchor == "body" else "accent1", register=False)
            if anchor in ("left", "right"):
                b = _anchor_box(anchor)
                self._fit_box(t, (b[0], b[3] - 0.8, b[2], b[3]))
            else:
                self.fit_to(t, "title")
            self.register(f"{oid}__title", t, role=t and ("title" if anchor == "body" else "label"), kind="text",
                          parent=oid, attached=True, words=len(o["title"].split()))
            group.add(t)
        self.register(oid, group, role="body", kind="bullets")
        group._s2v_title = f"{oid}__title" if o.get("title") else None
        return group

    def _fit_box(self, mob, box, align="center"):
        w, h = box[2] - box[0], box[3] - box[1]
        if mob.width > 0 and mob.height > 0:
            k = min(w / mob.width, h / mob.height, 1.0)
            mob.scale(k)
        if align == "top_left":
            mob.move_to([box[0] + mob.width / 2, box[3] - mob.height / 2, 0])
        else:
            mob.move_to(_center(box))

    def build_image(self, o):
        src = o["source"]
        if src.startswith("slide:"):
            path = self.ctx.slide_pngs.get(src.split(":")[1])
        else:
            path = self.ctx.images.get(src.split(":")[1])
        if not path:
            raise FileNotFoundError(f"no image file for {src}")
        anchor = o["position"] if isinstance(o.get("position"), str) else "full"
        return self.slide_image(o["id"], path, anchor if o.get("full", True) or anchor != "full" else "body")

    def build_regions(self, o):
        img = self.obj(o["id"])
        for r in o.get("regions") or []:
            b = r["box"]
            if not isinstance(b, list):
                continue
            x0 = img.get_left()[0] + b[0] * img.width
            x1 = img.get_left()[0] + b[2] * img.width
            y0 = img.get_top()[1] - b[3] * img.height
            y1 = img.get_top()[1] - b[1] * img.height
            rect = Rectangle(width=max(0.01, x1 - x0), height=max(0.01, y1 - y0), stroke_width=0, fill_opacity=0)
            rect.move_to([(x0 + x1) / 2, (y0 + y1) / 2, 0])
            self.register(r["id"], rect, kind="region", role=None, parent=o["id"], attached=True)

    def build_table(self, o):
        oid = o["id"]
        if o.get("columns") and not o.get("rows"):
            return self.build_state_panel(o)
        header = o.get("header") or []
        rows = [[str(c) for c in r] for r in o.get("rows") or []]
        ncols = max([len(header)] + [len(r) for r in rows])
        cells = []
        allrows = ([header] if header else []) + rows
        for ri, r in enumerate(allrows):
            for ci in range(ncols):
                s = r[ci] if ci < len(r) else ""
                is_head = bool(header) and ri == 0
                if o.get("tex_cells") and s:
                    m = MathTex(s, font_size=self.sizes.body, color=self.palette.text)
                else:
                    m = self.text(f"{oid}__c{ri}_{ci}", s or " ", role="body",
                                  color="accent1" if is_head else "text", register=False, wrap=24)
                m._s2v_size = self.sizes.body
                cells.append(m)
        grid = VGroup(*cells).arrange_in_grid(rows=len(allrows), cols=ncols, buff=(0.5, 0.28))
        anchor = o["position"] if isinstance(o.get("position"), str) else "body"
        self._fit_box(grid, _anchor_box(anchor))
        group = VGroup(grid)
        if header:
            line = Line(grid.get_left() + LEFT * 0.1, grid.get_right() + RIGHT * 0.1, color=self.palette.muted,
                        stroke_width=2).next_to(VGroup(*cells[:ncols]), DOWN, buff=0.14)
            group.add(line)
        group._s2v_cells = cells
        group._s2v_shape = (len(allrows), ncols, bool(header))
        self.register(oid, group, role="body", kind="table", words=sum(len(str(c).split()) for r in allrows for c in r))
        for ri in range(len(rows)):
            off = (1 if header else 0) + ri
            row = VGroup(*cells[off * ncols:(off + 1) * ncols])
            row._s2v_size = self.sizes.body
            self.register(f"{oid}__row{ri}", row, role="body", kind="part", parent=oid, attached=True)
        return group

    def build_state_panel(self, o):
        cols = o["columns"]
        rows = VGroup(*[self.text(f"{o['id']}__{c}", f"{c}", role="body", register=False) for c in cols])
        rows.arrange(DOWN, aligned_edge=LEFT, buff=0.3)
        anchor = o["position"] if isinstance(o.get("position"), str) else "right"
        self._fit_box(rows, _anchor_box(anchor))
        frame = SurroundingRectangle(rows, color=self.palette.muted, buff=0.3, stroke_width=2)
        group = VGroup(frame, rows)
        group._s2v_size = self.sizes.body
        self.state_rows = rows
        self.state_cols = cols
        self.register(o["id"], group, role="body", kind="table", words=len(cols) * 2)
        return group

    def build_code(self, o):
        oid = o["id"]
        lines = VGroup(*[self.text(f"{oid}__l{i}", ln if ln.strip() else " ", role="body", mono=True, register=False,
                                   wrap=200) for i, ln in enumerate(o["lines"])])
        for ln, txt in zip(lines, o["lines"]):
            ln._s2v_size = self.sizes.body
        lines.arrange(DOWN, aligned_edge=LEFT, buff=0.18)
        for ln, txt in zip(lines, o["lines"]):
            indent = len(txt) - len(txt.lstrip(" "))
            ln.shift(RIGHT * 0.18 * indent)
        anchor = o["position"] if isinstance(o.get("position"), str) else ("left" if self.typ == "stepper" else "body")
        self._fit_box(lines, _anchor_box(anchor), align="top_left")
        self.register(oid, lines, role="body", kind="code", words=sum(len(l.split()) for l in o["lines"]))
        for i, ln in enumerate(lines):
            self.register(f"{oid}__l{i}", ln, role="body", kind="part", parent=oid, attached=True)
        return lines

    def _fn(self, expr):
        import sympy
        from sympy.parsing.sympy_parser import (implicit_multiplication_application, parse_expr,
                                                standard_transformations)
        x = sympy.Symbol("x")
        e = parse_expr(expr, transformations=standard_transformations + (implicit_multiplication_application,),
                       local_dict={"x": x, "e": sympy.E, "pi": sympy.pi})
        return sympy.lambdify(x, e, "numpy")

    def build_graph(self, o):
        ax = self.obj(o["axes"])._s2v_axes
        f = self._fn(o["fn"])
        dom = o.get("domain") or self.defs[o["axes"]]["x_range"][:2]
        g = ax.plot(lambda t: float(f(t)), x_range=[dom[0], dom[1]], color=self.color(o, "accent1"), stroke_width=4)
        g._s2v_fn = f
        self.register(o["id"], g, kind="shape", role=None)
        return g

    def build_tracker(self, o):
        ax = self.obj(o["axes"])._s2v_axes
        f = self.obj(o["on"])._s2v_fn
        vt = ValueTracker(o["from"])
        self.trackers[o["id"]] = vt
        dot = always_redraw(lambda: Dot(ax.c2p(vt.get_value(), float(f(vt.get_value()))),
                                        color=self.color(o, "accent2"), radius=0.09))
        self.register(o["id"], dot, kind="shape", role=None)
        return dot

    def build_node(self, o):
        label = self.text(f"{o['id']}__label", o["label"], role="label", register=False, wrap=18)
        shape = o.get("shape", "box")
        if shape == "circle":
            border = Circle(radius=max(label.width, label.height) / 2 + 0.25, color=self.color(o, "accent1"))
        else:
            border = RoundedRectangle(width=label.width + 0.5, height=label.height + 0.4,
                                      corner_radius=0.15 if shape == "round" else 0.05, color=self.color(o, "accent1"))
        border.move_to(label)
        g = VGroup(border, label)
        g._s2v_size = self.sizes.label
        self.register(o["id"], g, role="label", kind="node", words=len(o["label"].split()))
        return g

    def build_edge(self, o):
        a, b = self.obj(o["from"]), self.obj(o["to"])
        cls = Arrow if o.get("directed", True) else Line
        e = cls(a.get_center(), b.get_center(), buff=0, color=self.color(o, "muted"), stroke_width=3)
        # trim to node borders
        start, end = a.get_center(), b.get_center()
        d = end - start
        n = np.linalg.norm(d) or 1.0
        u = d / n
        e.put_start_and_end_on(start + u * (_box_exit(a, u) + 0.08), end - u * (_box_exit(b, u) + 0.08))
        grp = VGroup(e)
        if o.get("label"):
            lab = self.text(f"{o['id']}__label", o["label"], role="caption", color="muted", register=False)
            lab.next_to(e, UP, buff=0.08)
            grp.add(lab)
        self.register(o["id"], grp, kind="edge", role=None)
        grp._s2v_arrow = e
        return grp

    def build_shape(self, o):
        s = o["shape"]
        c = self.color(o, "accent1")
        if s == "rectangle":
            m = Rectangle(width=o.get("width", 2), height=o.get("height", 1), color=c)
        elif s == "circle":
            m = Circle(radius=o.get("width", 1) / 2, color=c)
        elif s == "dot":
            m = Dot(color=c)
        else:
            to = o.get("to") or [1, 0]
            cls = Arrow if s == "arrow" else Line
            m = cls(ORIGIN, np.array([to[0], to[1], 0]), color=c, buff=0)
        self.register(o["id"], m, kind="shape", role=None)
        return m

    # ------------------------------------------------------------ layout
    def layout_presets(self):
        objs = self.spec["objects"]
        texs = [o for o in objs if o["kind"] == "tex" and not o.get("position")]
        if texs:
            if self.layout_name == "replace" or self.typ != "equation_derivation" or len(texs) == 1:
                for o in texs:
                    self.fit_to(self.obj(o["id"]), "body")
            else:
                body = _anchor_box("body")
                mobs = [self.obj(o["id"]) for o in texs]
                vis = min(len(mobs), C.LIMITS["eq_visible"])
                slot_h = (body[3] - body[1]) / vis
                for i, (o, m) in enumerate(zip(texs, mobs)):
                    k = min(1.0, (body[2] - body[0]) / max(m.width, 1e-6), slot_h * 0.85 / max(m.height, 1e-6))
                    m.scale(k)
                    m.move_to([0, body[3] - slot_h * (i % vis + 0.5), 0])
                # align on "=": the right edge of each first part that ends with "="
                anchors = []
                for o, m in zip(texs, mobs):
                    parts = o.get("parts") or []
                    if parts and parts[0]["tex"].rstrip().endswith("="):
                        anchors.append((m, m.submobjects[0].get_right()[0]))
                if len(anchors) > 1:
                    target = max(x for _, x in anchors)
                    for m, x in anchors:
                        m.shift(RIGHT * (target - x))
                    for m in mobs:
                        if m.get_right()[0] > body[2]:
                            m.shift(LEFT * (m.get_right()[0] - body[2]))
        nodes = [o for o in objs if o["kind"] == "node"]
        if nodes:
            self.layout_nodes(nodes, [o for o in objs if o["kind"] == "edge"])
        for o in objs:
            if o["kind"] == "edge":
                self.build_edge(o)
        if self.typ == "comparison":
            self.divider = Line([0, 2.55, 0], [0, -2.8, 0], color=self.palette.muted, stroke_width=2)

    def layout_nodes(self, nodes, edges):
        mode = self.spec.get("layout") or "auto"
        box = _anchor_box("body")
        ids = [n["id"] for n in nodes]
        pos: dict[str, tuple[float, float]] = {}
        if mode == "manual":
            pos = {n["id"]: tuple(n.get("pos") or (0, 0)) for n in nodes}
        elif mode in ("rows", "grid"):
            cols = len(ids) if mode == "rows" else int(np.ceil(np.sqrt(len(ids))))
            for i, nid in enumerate(ids):
                pos[nid] = (i % cols, -(i // cols))
        else:
            import networkx as nx
            G = nx.DiGraph()
            G.add_nodes_from(ids)
            G.add_edges_from((e["from"], e["to"]) for e in edges if e["from"] in ids and e["to"] in ids)
            if mode == "tree" or (mode == "auto" and nx.is_directed_acyclic_graph(G) and G.number_of_edges()):
                level = {}
                for nid in nx.topological_sort(G):
                    preds = list(G.predecessors(nid))
                    level[nid] = 0 if not preds else 1 + max(level[p] for p in preds)
                by_level: dict[int, list[str]] = {}
                for nid in ids:
                    by_level.setdefault(level[nid], []).append(nid)
                horizontal = len(by_level) <= 4 and max(len(v) for v in by_level.values()) <= 4
                for lv, members in by_level.items():
                    for j, nid in enumerate(members):
                        off = j - (len(members) - 1) / 2
                        pos[nid] = (lv, -off) if horizontal else (off, -lv)
            else:
                p = nx.kamada_kawai_layout(G.to_undirected()) if len(ids) > 2 else {n: (i, 0) for i, n in enumerate(ids)}
                pos = {k: (float(v[0]), float(v[1])) for k, v in p.items()}
        xs = [p[0] for p in pos.values()] or [0]
        ys = [p[1] for p in pos.values()] or [0]
        w = (box[2] - box[0]) * 0.8
        h = (box[3] - box[1]) * 0.8
        sx = w / (max(xs) - min(xs)) if max(xs) > min(xs) else 0
        sy = h / (max(ys) - min(ys)) if max(ys) > min(ys) else 0
        cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        c = _center(box)
        for nid in ids:
            if mode == "manual":
                self.obj(nid).move_to([pos[nid][0], pos[nid][1], 0])
            else:
                self.obj(nid).move_to(c + np.array([(pos[nid][0] - cx) * sx, (pos[nid][1] - cy) * sy, 0]))

    def position(self, o):
        if o["kind"] in ("edge", "graph", "points", "tracker", "node", "group") and not o.get("position"):
            return
        if o["kind"] in ("bullets", "image", "table", "code", "axes") and isinstance(o.get("position"), str):
            return   # already placed by its builder
        p = o.get("position")
        m = self.obj(o["id"])
        if p is None:
            if o["kind"] in ("text",) and self.typ not in ("title", "section_card"):
                self.fit_to(m, "body")
            return
        if isinstance(p, str):
            self.fit_to(m, p)
        elif "at" in p:
            m.move_to([p["at"][0], p["at"][1], 0])
        elif "next_to" in p:
            m.next_to(self.obj(p["next_to"]), DIRS[p.get("dir", "DOWN")], buff=p.get("buff", 0.3))

    # ------------------------------------------------------------ beats
    def run_beat(self, i, actions, bf, cam):
        d = self.ctx.durations[i]
        scale = 1.0
        if bf.overrun and bf.length > 0:
            scale = d / bf.length * 0.999      # lint reports T1; keep rendering for snapshots
        items = []
        for slot in bf.slots:
            st, rt = slot.start * scale, slot.run_time * scale
            if slot.index == -1:
                anim = self.camera_anim(cam["move"], cam.get("target"), run_time=rt,
                                        img_limit=C.FRAME_W / C.MAX_IMAGE_ZOOM if self._has_image() else None)
                if cam["move"] in ("WIDE", "PULL BACK", "CUT") and self.dim is not None:
                    items.append((st, max(rt, 0.3), FadeOut(self.dim)))
                    self.dim = None
            else:
                anim = self.do(actions[slot.index], rt)
            if anim is None:
                continue
            if rt <= 0:
                rt = 1 / self.fps
            items.append((st, rt, anim))
        if not items:
            return
        length = max(s + r for s, r, _ in items)
        length = min(length, d)
        group = []
        for s, r, a in items:
            a = prepare_animation(a)
            a.run_time = r
            group.append(Succession(Wait(run_time=s), a) if s > 1 / self.fps else a)
        self.play(AnimationGroup(*group, lag_ratio=0), run_time=length)

    def _has_image(self):
        return any(o["kind"] == "image" for o in self.spec["objects"])

    def _top(self, tid):
        """id of the top-level object that owns tid (itself if top-level)."""
        r = self.registry.get(tid)
        while r is not None and r.parent and r.parent in self.registry and r.kind in ("part", "item", "region", "label"):
            tid = r.parent
            r = self.registry.get(tid)
        return tid

    def _show(self, tid, anim_cls=FadeIn, **kw):
        m = self.obj(tid)
        self.shown.add(tid)
        return anim_cls(m, **kw)

    def do(self, action, rt):
        verb, a = verb_args(action)
        h = getattr(self, f"v_{verb}")
        return _nonempty(h(a))

    # ------------------------------------------------------------ verbs
    def v_hold(self, a):
        return None

    def v_write(self, a):
        tid = a["target"]
        o = self.defs.get(tid, {})
        k = o.get("kind")
        m = self.obj(tid)
        if k == "bullets":
            return self._show_list(tid, write=True)
        if k == "image":
            self.shown.add(tid)
            return FadeIn(m)
        if k == "edge":
            self.shown.add(tid)
            return GrowArrow(m._s2v_arrow) if isinstance(m._s2v_arrow, Arrow) else Create(m)
        if k == "table" and self._table_builds(tid):
            return self._table_frame(tid)
        self.shown.add(tid)
        if k in ("axes", "shape", "graph", "node"):
            return Create(m)
        if k == "code":
            return AnimationGroup(*[FadeIn(l, shift=RIGHT * 0.1, rate_func=rush_from) for l in m], lag_ratio=0.15)
        return Write(m)

    def v_fade_in(self, a):
        tids = a["target"] if isinstance(a["target"], list) else [a["target"]]
        shift = DIRS.get(a.get("shift", ""), ORIGIN) * 0.3 if a.get("shift") else ORIGIN
        anims = []
        for tid in tids:
            o = self.defs.get(tid, {})
            if o.get("kind") == "bullets":
                anims.append(self._show_list(tid))
                continue
            if o.get("kind") == "table" and self._table_builds(tid):
                anims.append(self._table_frame(tid))
                continue
            if self.typ == "comparison" and tid in ("left", "right") and self.divider is not None and "__divider" not in self.shown:
                self.shown.add("__divider")
                anims.append(Create(self.divider))
            anims.append(self._show(tid, FadeIn, shift=shift))
        anims = [x for x in anims if x is not None]
        return AnimationGroup(*anims) if anims else None

    def _on_screen(self, mob):
        """The parts of `mob` that are actually in the scene (so unrevealed children never flash)."""
        fam = set(mob.get_family())
        parts = [m for m in self.mobjects if m in fam and m is not self.camera.frame]
        return parts or [mob]

    def v_fade_out(self, a):
        tids = a["target"] if isinstance(a["target"], list) else [a["target"]]
        mobs = []
        for tid in tids:
            mobs += self._on_screen(self.obj(tid))
            self.shown.discard(tid)
            for k in [k for k in self.shown if self._top(k) == tid]:
                self.shown.discard(k)
            mobs += self._drop_highlight(tid)
        return AnimationGroup(*[FadeOut(m) for m in mobs])

    def _drop_highlight(self, tid):
        out = []
        h = self.hl.pop(tid, None)
        if h:
            out += [m for m in (h.get("mark"), h.get("label")) if m is not None]
        return out

    def v_highlight(self, a):
        tid = a["target"]
        style = a.get("style") or ("box" if self.registry[tid].kind in ("region", "part", "item") else "box")
        m = self.obj(tid)
        c = self.palette[a.get("color") or "highlight"]
        anims = []
        old = self._drop_highlight(tid)
        anims += [FadeOut(x) for x in old]
        entry = {}
        if style == "underline":
            mark = Underline(m, color=c, buff=0.06)
            anims.append(Create(mark))
        elif style == "color":
            mark = None
            entry["restore"] = m.get_color()
            anims.append(m.animate.set_color(c))
        else:
            mark = SurroundingRectangle(m, color=c, buff=0.06 if self.registry[tid].kind == "region" else 0.1,
                                        stroke_width=3)
            anims.append(Create(mark))
        entry["mark"] = mark
        if mark is not None:
            self.register(f"hl__{tid}", mark, kind="highlight", role=None, parent=tid, attached=True)
        if a.get("label"):
            lab = self.label(mark if mark is not None else m, a["label"], DOWN, id=f"{tid}__label", parent=tid)
            entry["label"] = lab
            anims.append(FadeIn(lab, shift=UP * 0.1))
        self.hl[tid] = entry
        return AnimationGroup(*anims)

    def v_unhighlight(self, a):
        tid = a["target"]
        h = self.hl.pop(tid, None)
        if not h:
            return None
        anims = [FadeOut(x) for x in (h.get("mark"), h.get("label")) if x is not None]
        if "restore" in h:
            anims.append(self.obj(tid).animate.set_color(h["restore"]))
        return AnimationGroup(*anims) if anims else None

    def v_indicate(self, a):
        m = self.obj(a["target"])
        if a.get("style") == "circle":
            return Circumscribe(m, color=self.palette.highlight)
        return Indicate(m, color=self.palette.highlight, scale_factor=1.08)

    def v_transform(self, a):
        src, dst = self.obj(a["from"]), self.obj(a["to"])
        if self.layout_name == "replace" or not self.defs.get(a["to"], {}).get("position"):
            if self.typ == "equation_derivation" and self.layout_name == "replace":
                dst.move_to(src)
        self.shown.discard(a["from"])
        self.shown.add(a["to"])
        extra = [FadeOut(x) for x in self._drop_highlight(a["from"])]
        if a.get("mode", "match") == "match" and isinstance(src, MathTex) and isinstance(dst, MathTex):
            main = TransformMatchingTex(src, dst)
        else:
            main = ReplacementTransform(src, dst)
        return AnimationGroup(main, *extra) if extra else main

    def v_move(self, a):
        m = self.obj(a["target"])
        to = a.get("to")
        anim = m.animate
        if isinstance(to, str):
            anim = anim.move_to(_center(C.ANCHORS[to]) if to in C.ANCHORS else self.obj(to).get_center())
        elif isinstance(to, list):
            anim = anim.move_to([to[0], to[1], 0])
        if a.get("scale"):
            anim = anim.scale(float(a["scale"]))
        return anim

    def v_zoom_image(self, a):
        img = self.obj(a["target"])
        reg = a["region"]
        if isinstance(reg, str):
            rect = self.obj(reg)
        else:
            x0 = img.get_left()[0] + reg[0] * img.width
            x1 = img.get_left()[0] + reg[2] * img.width
            y0 = img.get_top()[1] - reg[3] * img.height
            y1 = img.get_top()[1] - reg[1] * img.height
            rect = Rectangle(width=x1 - x0, height=y1 - y0).move_to([(x0 + x1) / 2, (y0 + y1) / 2, 0])
        anims = []
        if self.dim is not None:
            anims.append(FadeOut(self.dim))
        big = Rectangle(width=C.FRAME_W * 3, height=C.FRAME_H * 3)
        hole = Rectangle(width=rect.width + 0.1, height=rect.height + 0.1).move_to(rect)
        self.dim = Difference(big, hole, fill_color=self.palette.background, fill_opacity=0.6, stroke_width=0)
        anims.append(FadeIn(self.dim))
        frame = self.camera.frame
        c, w = self._framing(rect, C.FRAME_W / C.MAX_IMAGE_ZOOM)
        self._camera_target = reg if isinstance(reg, str) else None
        anims.append(frame.animate.move_to(c).set(width=w))
        return AnimationGroup(*anims)

    def _later_revealed(self, tid) -> set[int]:
        """Item indices of bullets `tid` that some `reveal` action in the spec shows."""
        out = set()
        for b in self.spec["beats"]:
            for a in b["do"]:
                verb, args = verb_args(a)
                part = str(args.get("part", ""))
                if verb == "reveal" and args.get("target") == tid and part.startswith("item:"):
                    try:
                        out.add(int(part.split(":", 1)[1]))
                    except ValueError:
                        pass
        return out

    def _show_list(self, tid, write=False):
        """write / fade_in of a bullet list: the title plus every item no later `reveal` is for."""
        o = self.defs[tid]
        later = self._later_revealed(tid)
        return self._reveal_items(tid, [i for i in range(len(o["items"])) if i not in later], write=write)

    def _reveal_items(self, tid, idxs, write=False):
        o = self.defs[tid]
        group = self.obj(tid)
        anims = []
        title_id = getattr(group, "_s2v_title", None)
        if title_id and title_id not in self.shown:
            self.shown.add(title_id)
            anims.append(Write(self.obj(title_id)) if write else FadeIn(self.obj(title_id)))
        if self.typ == "comparison" and self.divider is not None and "__divider" not in self.shown:
            self.shown.add("__divider")
            anims.append(Create(self.divider))
        pages = self.pages.get(tid, [list(range(len(o["items"])))])
        page_of = {i: p for p, ids in enumerate(pages) for i in ids}
        for i in idxs:
            iid = o["items"][i]["id"]
            # a page turn without an explicit clear: fade out the visible items of other pages
            for j, it in enumerate(o["items"]):
                if page_of[j] != page_of[i] and it["id"] in self.shown:
                    self.shown.discard(it["id"])
                    anims.append(FadeOut(self.obj(it["id"])))
            if iid not in self.shown:
                self.shown.add(iid)
                anims.append(FadeIn(self.obj(iid), shift=RIGHT * 0.15))
        self.shown.add(tid)
        if not anims:
            return None                    # everything already visible: nothing to animate
        return AnimationGroup(*anims, lag_ratio=0.3 if write else 0)

    def _table_builds(self, tid):
        return any(verb_args(a)[0] == "reveal" and verb_args(a)[1].get("target") == tid
                   for b in self.spec["beats"] for a in b["do"])

    def _table_frame(self, tid):
        g = self.obj(tid)
        nrows, ncols, header = g._s2v_shape
        cells = g._s2v_cells
        shown = list(cells[:ncols]) if header else []
        self.shown.add(tid)
        parts = [FadeIn(c) for c in shown] + [Create(x) for x in g.submobjects[1:]]
        return AnimationGroup(*parts) if parts else None

    def v_reveal(self, a):
        tid, part = a["target"], str(a["part"])
        o = self.defs.get(tid, {})
        kind, _, arg = part.partition(":")
        if kind == "item":
            if o.get("kind") == "bullets":
                return self._reveal_items(tid, [int(arg)])
        if kind == "side":
            return self.v_fade_in({"target": arg})
        if kind == "line" and o.get("kind") == "code":
            ln = self.obj(f"{tid}__l{int(arg)}")
            self.shown.add(tid)
            return FadeIn(ln, shift=RIGHT * 0.1)
        if o.get("kind") == "table":
            g = self.obj(tid)
            nrows, ncols, header = g._s2v_shape
            cells = g._s2v_cells
            off = 1 if header else 0
            if kind == "row":
                sel = cells[(off + int(arg)) * ncols:(off + int(arg) + 1) * ncols]
            elif kind == "col":
                sel = [cells[r * ncols + int(arg)] for r in range(off, nrows)]
            else:
                r, c = [int(x) for x in arg.strip("[]").split(",")]
                sel = [cells[(off + r) * ncols + c]]
            self.shown.add(tid)
            return AnimationGroup(*[FadeIn(c) for c in sel])
        return None

    def v_step(self, a):
        n = a["to"]
        step = next((s for s in self.spec.get("steps") or [] if s["n"] == n), None)
        if step is None:
            return None
        anims = []
        code = self.obj(a["target"])
        if step.get("line") is not None and 0 <= step["line"] < len(code):
            ln = code[step["line"]]
            bar = Rectangle(width=code.width + 0.3, height=ln.height + 0.16, stroke_width=0,
                            fill_color=self.palette.accent1, fill_opacity=0.25).move_to([code.get_center()[0], ln.get_center()[1], 0])
            bar.set_z_index(-1)
            if self.cursor is None:
                self.cursor = bar
                self.register("__cursor", bar, kind="highlight", role=None, parent=a["target"], attached=True)
                anims.append(FadeIn(bar))
            else:
                anims.append(self.cursor.animate.move_to(bar))
            # the active line changes colour at once, so the step reads from the first frames (AC2)
            prev = getattr(self, "_active_line", None)
            if prev is not None and prev is not ln:
                anims.append(prev.animate(rate_func=rush_from).set_color(self.palette.text))
            if prev is not ln:
                anims.append(ln.animate(rate_func=rush_from).set_color(self.palette.highlight))
            self._active_line = ln
        if self.state_rows is not None and step.get("state") is not None:
            new = []
            for c, row in zip(self.state_cols, self.state_rows):
                v = step["state"].get(c)
                txt = f"{c} = {_fmt(v)}" if v is not None else c
                t = self.text(f"__state_{c}", txt, role="body", register=False)
                t.move_to(row, aligned_edge=LEFT)
                new.append(Transform(row, t))
            anims += new
        return AnimationGroup(*anims) if anims else None

    def v_plot(self, a):
        self.shown.add(a["target"])
        return Create(self.obj(a["target"]))

    def v_connect(self, a):
        tid = a["target"]
        m = self.obj(tid)
        self.shown.add(tid)
        arrow = getattr(m, "_s2v_arrow", None)
        if isinstance(arrow, Arrow):
            rest = [FadeIn(x) for x in m.submobjects[1:]]
            return AnimationGroup(GrowArrow(arrow), *rest)
        return Create(m)

    def v_set_value(self, a):
        tid = a["target"]
        if tid in self.trackers:
            if tid not in self.shown:
                self.shown.add(tid)
                self.add(self.obj(tid))
            return self.trackers[tid].animate.set_value(float(a["value"]))
        m = self.obj(tid)
        t = self.text(f"__val_{tid}", _fmt(a["value"]), role=self.registry[tid].role or "body", register=False)
        t.move_to(m)
        return Transform(m, t)

    def v_clear(self, a):
        keep = set(a.get("keep") or [])
        kf = set()
        for k in keep:
            kf.update(self.obj(k).get_family())
        targets = [m for m in self.mobjects if m not in kf and m is not self.camera.frame]
        self.shown = {k for k in self.shown if k in keep or self._top(k) in keep}
        for tid in list(self.hl):
            if tid not in keep:
                self._drop_highlight(tid)
        if self.dim is not None and self.dim not in targets:
            targets.append(self.dim)
        self.dim = None
        return AnimationGroup(*[FadeOut(m) for m in targets]) if targets else None


def _fmt(v):
    if isinstance(v, float):
        return f"{v:.4g}"
    return str(v)
