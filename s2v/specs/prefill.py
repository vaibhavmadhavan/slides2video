"""S6 code-written specs and pre-fills (scene_catalogue.md §5).

title, section_card, bullet_build and image_reveal are complete specs written by code.
equation_derivation, stepper and table_build get a valid pre-fill that the spec writer refines.
plot, diagram and comparison get an envelope only; custom gets the envelope with class and brief.
"""
from __future__ import annotations

import re

from .. import config
from ..ingest.latex import latex_available, to_plain
from ..contracts.deck import Deck, Slide
from ..contracts.plan import Plan, Scene
from ..util import words


def class_name(scene_id: str) -> str:
    return "".join(p.capitalize() for p in scene_id.split("_")) or "CustomScene"


def _beat_list(scene: Scene) -> list[dict]:
    return [{"id": b.id, "text": b.text, "do": []} for b in scene.beats]


def _envelope(scene: Scene, typ: str | None = None) -> dict:
    spec = {"schema_version": 1, "scene": scene.id, "type": typ or scene.type, "slides": list(scene.slides),
            "camera": [], "objects": [], "beats": _beat_list(scene)}
    if scene.continuity.uses:
        spec["continuity"] = {"uses": [{"scene": u.scene, "object": u.object, **({"as": u.as_} if u.as_ else {})}
                                       for u in scene.continuity.uses]}
    return spec


def _hold_empty(spec: dict) -> dict:
    for b in spec["beats"]:
        if not b["do"]:
            b["do"] = [{"hold": None}]
    return spec


def _tok(text: str) -> set[str]:
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "its", "on", "for", "we", "this",
            "that", "with", "by", "as", "at", "be", "are", "each", "from", "here", "now", "then", "so"}
    out = set()
    for w in words(text):
        w = w.lower()
        if w in stop or len(w) < 2:
            continue
        for suf in ("ing", "es", "ed", "s"):
            if len(w) > len(suf) + 3 and w.endswith(suf):
                w = w[: -len(suf)]
                break
        out.add(w)
    return out


def _overlap(a: str, b: str) -> float:
    ta, tb = _tok(a), _tok(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def monotone_match(beat_texts: list[str], item_texts: list[str]) -> list[int]:
    """Assigns each item a beat index, non-decreasing, maximising word overlap (DP)."""
    nb, ni = len(beat_texts), len(item_texts)
    if nb == 0:
        return []
    if ni == nb:
        return list(range(ni))
    score = [[_overlap(beat_texts[b], item_texts[i]) for b in range(nb)] for i in range(ni)]
    NEG = -1e9
    best = [[NEG] * nb for _ in range(ni)]
    back = [[0] * nb for _ in range(ni)]
    for b in range(nb):
        best[0][b] = score[0][b] - 0.01 * b
    for i in range(1, ni):
        run_max, arg = NEG, 0
        for b in range(nb):
            if best[i - 1][b] > run_max:
                run_max, arg = best[i - 1][b], b
            best[i][b] = run_max + score[i][b]
            back[i][b] = arg
    b = max(range(nb), key=lambda x: best[ni - 1][x])
    out = [0] * ni
    for i in range(ni - 1, -1, -1):
        out[i] = b
        b = back[i][b]
    return out


# ---------------------------------------------------------------- types

def spec_title(scene: Scene, deck: Deck, plan: Plan) -> dict:
    spec = _envelope(scene)
    s = deck.slide(scene.slides[0]) if scene.slides else None
    title = (s.title if s and s.title else deck.title)[: config.LIMITS["title_chars"]]
    spec["objects"].append({"id": "title", "kind": "text", "text": title, "size": "title", "position": {"at": [0, 0.6]}})
    sub = next((t.text for t in (s.text if s else []) if t.text.strip() and t.text != title), None)
    if sub:
        spec["objects"].append({"id": "subtitle", "kind": "text", "text": sub[:90], "size": "body", "color": "muted",
                                "position": {"next_to": "title", "dir": "DOWN", "buff": 0.5}})
    if spec["beats"]:
        spec["beats"][0]["do"] = [{"write": "title"}]
        if sub:
            if len(spec["beats"]) > 1:
                spec["beats"][1]["do"] = [{"fade_in": "subtitle"}]
            else:
                spec["beats"][0]["do"].append({"fade_in": "subtitle", "with_prev": True})
    return _hold_empty(spec)


def spec_section_card(scene: Scene, deck: Deck, plan: Plan) -> dict:
    spec = _envelope(scene)
    sec_i = next((i for i, s in enumerate(plan.sections) if s.id == scene.section), 0)
    sec = plan.sections[sec_i]
    spec["layout"] = "centred"
    spec["objects"].append({"id": "heading", "kind": "text", "text": sec.title, "size": "title", "position": {"at": [0, 0.3]}})
    spec["objects"].append({"id": "index", "kind": "text", "text": f"Part {sec_i + 1} of {len(plan.sections)}",
                            "size": "caption", "color": "muted", "position": {"next_to": "heading", "dir": "UP", "buff": 0.4}})
    if spec["beats"]:
        spec["beats"][0]["do"] = [{"write": "heading"}, {"fade_in": "index", "with_prev": True}]
    return _hold_empty(spec)


def _bullet_items(scene: Scene, deck: Deck, math: bool = True) -> tuple[str, list[dict]]:
    items, title = [], ""
    for n in scene.slides:
        s = deck.slide(n)
        title = title or s.title
        for t in s.text:
            if t.text.strip():
                items.append({"id": f"b{len(items) + 1}", "text": t.text.strip(), "level": min(t.level, 1)})
        for e in s.equations:
            text = f"${e.latex}$" if math else to_plain(e.latex)
            items.append({"id": f"b{len(items) + 1}", "text": text, "level": 0})
    return title, items


def paginate(items: list[dict], per_page: int, max_words: int) -> list[list[int]]:
    pages, cur, cw = [], [], 0
    for i, it in enumerate(items):
        w = len(words(it["text"]))
        if cur and (len(cur) >= per_page or cw + w > max_words):
            pages.append(cur)
            cur, cw = [], 0
        cur.append(i)
        cw += w
    if cur:
        pages.append(cur)
    return pages


def spec_bullet_build(scene: Scene, deck: Deck, plan: Plan) -> dict:
    spec = _envelope(scene)
    title, items = _bullet_items(scene, deck, math=latex_available())
    if not items:
        items = [{"id": "b1", "text": title or scene.goal, "level": 0}]
    if title:
        spec["objects"].append({"id": "heading", "kind": "text", "text": title, "size": "title", "position": "title"})
    spec["objects"].append({"id": "list", "kind": "bullets", "title": None, "items": items, "position": "body"})
    pages = paginate(items, config.LIMITS["bullets_per_page"], config.LIMITS["words_visible"])
    page_of = {i: p for p, idxs in enumerate(pages) for i in idxs}
    beats = spec["beats"]
    if not beats:
        return spec
    assign = monotone_match([b["text"] for b in beats], [i["text"] for i in items])
    if len(items) == len(beats):
        assign = list(range(len(items)))
    page = -1
    for i, bi in enumerate(assign):
        acts = beats[bi]["do"]
        if page_of[i] != page:
            if page >= 0:
                acts.append({"clear": {"keep": []}})   # page turn; the next reveal brings the title back
            page = page_of[i]
        acts.append({"reveal": {"target": "list", "part": f"item:{i}"}})
    if title:
        beats[0]["do"].insert(0, {"write": "heading"})
    # beats that reveal nothing: indicate the most related visible item, else hold
    last_revealed = -1
    for bi, b in enumerate(beats):
        mine = [i for i, x in enumerate(assign) if x == bi]
        if mine:
            last_revealed = max(mine)
        elif last_revealed >= 0 and not b["do"]:
            b["do"] = [{"indicate": items[last_revealed]["id"]}]
    return _hold_empty(spec)


def _regions(s: Slide) -> list[dict]:
    regs = []
    for t in s.text:
        if t.box and (t.box[2] - t.box[0]) >= config.LIMITS["region_min_width"]:
            regs.append({"id": f"r_{t.id.replace('.', '_')}", "box": [round(v, 4) for v in t.box], "text": t.text})
    for e in s.equations:
        if e.box and (e.box[2] - e.box[0]) >= config.LIMITS["region_min_width"]:
            regs.append({"id": f"r_{e.id.replace('.', '_')}", "box": [round(v, 4) for v in e.box], "text": e.latex})
    for t in s.tables:
        if t.box and (t.box[2] - t.box[0]) >= config.LIMITS["region_min_width"]:
            regs.append({"id": f"r_{t.id.replace('.', '_')}", "box": [round(v, 4) for v in t.box],
                         "text": " ".join(" ".join(r) for r in t.rows)})
    for im in s.images:
        if im.box and (im.box[2] - im.box[0]) >= config.LIMITS["region_min_width"]:
            regs.append({"id": f"r_{im.id.replace('.', '_')}", "box": [round(v, 4) for v in im.box],
                         "text": im.description or ""})
    return regs


def _image_source(s: Slide) -> tuple[str | None, list[dict]]:
    """The slide render when there is one; else the slide's largest picture, with regions mapped
    into that picture's own coordinates (catalogue §2: `source: slide:<n> | image:<id>`)."""
    if s.png:
        return f"slide:{s.idx}", _regions(s)
    pics = [im for im in s.images if im.path and im.box]
    if not pics:
        return None, []
    im = max(pics, key=lambda i: (i.box[2] - i.box[0]) * (i.box[3] - i.box[1]))
    ix0, iy0, ix1, iy1 = im.box
    iw, ih = ix1 - ix0, iy1 - iy0
    regions = []
    for r in _regions(s):
        if r["id"] == f"r_{im.id.replace('.', '_')}":
            continue
        x0, y0, x1, y1 = max(r["box"][0], ix0), max(r["box"][1], iy0), min(r["box"][2], ix1), min(r["box"][3], iy1)
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            continue
        box = [round((x0 - ix0) / iw, 4), round((y0 - iy0) / ih, 4), round((x1 - ix0) / iw, 4), round((y1 - iy0) / ih, 4)]
        if box[2] - box[0] >= config.LIMITS["region_min_width"]:
            regions.append({**r, "box": box})
    return f"image:{im.id}", regions


def match_regions(beat_texts: list[str], regions: list[dict]) -> tuple[list[int | None], bool]:
    """Best region per beat by text overlap; ambiguous when the top two are within 10%."""
    out, ambiguous = [], False
    for bt in beat_texts:
        scores = sorted(((_overlap(bt, r.get("text", "")), i) for i, r in enumerate(regions)), reverse=True)
        if not scores or scores[0][0] < 0.2:
            out.append(None)
            continue
        if len(scores) > 1 and scores[1][0] > 0 and scores[0][0] - scores[1][0] < 0.1 * scores[0][0]:
            ambiguous = True
        out.append(scores[0][1])
    return out, ambiguous


def spec_image_reveal(scene: Scene, deck: Deck, plan: Plan, typ: str = "image_reveal") -> tuple[dict, bool]:
    spec = _envelope(scene, typ)
    n = scene.slides[0]
    s = deck.slide(n)
    source, regions = _image_source(s)
    if source is None:
        # no slide render and no picture (e.g. LibreOffice missing on a text slide): a text card
        title, items = _bullet_items(scene, deck, math=False)
        if title:
            spec["objects"].append({"id": "heading", "kind": "text", "text": title, "size": "title",
                                    "position": "title"})
        spec["objects"].append({"id": "list", "kind": "bullets", "title": None,
                                "items": items or [{"id": "b1", "text": scene.goal, "level": 0}], "position": "body"})
        if spec["beats"]:
            spec["beats"][0]["do"] = ([{"write": "heading"}] if title else []) + \
                [{"fade_in": "list", "with_prev": bool(title)}]
        return _hold_empty(spec), False
    spec["objects"].append({"id": "img", "kind": "image", "source": source, "full": True,
                            "position": "full", "regions": regions})
    beats = spec["beats"]
    if not beats:
        return spec, False
    match, ambiguous = match_regions([b["text"] for b in beats], regions)
    beats[0]["do"].append({"fade_in": "img"})
    prev = None
    zooms = 0
    for bi, (b, r) in enumerate(zip(beats, match)):
        acts = b["do"]
        if r is None or r == prev:
            continue
        reg = regions[r]
        w = reg["box"][2] - reg["box"][0]
        if prev is not None:
            acts.append({"unhighlight": regions[prev]["id"]})
        if typ == "image_reveal" and w < 0.45 and zooms < config.LIMITS["image_zooms"]:
            acts.append({"zoom_image": {"target": "img", "region": reg["id"]}})
            zooms += 1
            acts.append({"highlight": {"target": reg["id"], "style": "box"}, "with_prev": True})
        else:
            acts.append({"highlight": {"target": reg["id"], "style": "box"}})
        prev = r
    # after a zoom, come back to the wide frame on the next beat without a region
    if zooms:
        last_zoom_beat = None
        for bi, b in enumerate(beats):
            if any("zoom_image" in a for a in b["do"]):
                last_zoom_beat = bi
            elif last_zoom_beat is not None and match[bi] is None:
                spec["camera"].append({"beat": bi, "move": "PULL BACK"})
                last_zoom_beat = None
    for b in beats:
        if b["do"] and ("with_prev" in b["do"][0] or "at" in b["do"][0]):
            b["do"][0] = {k: v for k, v in b["do"][0].items() if k not in ("with_prev", "at")}
    return _hold_empty(spec), ambiguous


TOP_SPLIT = re.compile(r"[=+\-]")


def split_top_level(latex: str) -> list[str]:
    """Splits at top-level =, +, - (outside braces/brackets), keeping operators as their own parts."""
    parts, depth, cur = [], 0, ""
    i = 0
    while i < len(latex):
        c = latex[i]
        if c == "\\":
            m = re.match(r"\\[A-Za-z]+|\\.", latex[i:])
            tok = m.group(0)
            if tok in (r"\left",):
                depth += 1
            elif tok in (r"\right",):
                depth -= 1
            cur += tok
            i += len(tok)
            continue
        if c in "{([":
            depth += 1
        elif c in "})]":
            depth -= 1
        if depth == 0 and c in "=+-" and cur.strip():
            parts.append(cur)
            parts.append(c)
            cur = ""
        else:
            cur += c
        i += 1
    if cur.strip():
        parts.append(cur)
    # glue the lhs with "=" as the catalogue example does
    out = []
    for p in parts:
        if p == "=" and out:
            out[-1] = out[-1] + "="
        else:
            out.append(p)
    return [p for p in out if p.strip()]


def spec_equation_derivation(scene: Scene, deck: Deck, plan: Plan) -> dict:
    spec = _envelope(scene)
    spec["layout"] = "stack"
    eqs = [e for n in scene.slides for e in deck.slide(n).equations][: config.LIMITS["eq_lines"]]
    for k, e in enumerate(eqs, 1):
        chunks = split_top_level(e.latex)
        parts = []
        for j, c in enumerate(chunks, 1):
            pid = f"eq{k}_op{j}" if c.strip() in "+-" else f"eq{k}_t{j}"
            parts.append({"id": pid, "tex": c})
        obj = {"id": f"eq{k}", "kind": "tex", "latex": e.latex, "size": "equation", "source_eq": e.id}
        if len(parts) > 1:
            obj["parts"] = parts
        spec["objects"].append(obj)
    beats = spec["beats"]
    if not beats or not eqs:
        return _hold_empty(spec)
    nb, ne = len(beats), len(eqs)
    write_at = {min(nb - 1, (k * nb) // ne): k for k in range(ne)}
    terms = {o["id"]: [p["id"] for p in o.get("parts", []) if "_t" in p["id"]] for o in spec["objects"]}
    current, used = None, {k: 0 for k in terms}
    pending = [k for k in range(ne) if k not in write_at.values()]
    for bi, b in enumerate(beats):
        if bi in write_at:
            current = f"eq{write_at[bi] + 1}"
            b["do"].append({"write": current})
        elif current and used[current] < len(terms[current]):
            if used[current]:
                b["do"].append({"unhighlight": terms[current][used[current] - 1]})
            act = {"highlight": {"target": terms[current][used[current]], "style": "box"}}
            if b["do"]:
                act["with_prev"] = True
            b["do"].append(act)
            used[current] += 1
    for k in pending:   # more equations than beats: write the rest with the last one
        beats[-1]["do"].append({"write": f"eq{k + 1}"})
    return _hold_empty(spec)


VAR_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9_]{0,10})\s*[=:←]\s*(-?\d+(?:\.\d+)?)")


def spec_stepper(scene: Scene, deck: Deck, plan: Plan) -> dict:
    spec = _envelope(scene)
    spec["layout"] = "code_left_state_right"
    slides = [deck.slide(n) for n in scene.slides]
    first = slides[0]
    lines: list[str] = []
    for s in slides:                      # union of lines in order: build-up slides add lines
        for t in s.text:
            if t.text not in lines:
                lines.append(t.text)
    lines = lines[: config.LIMITS["stepper_code_lines"]] or [first.title or "step"]
    spec["objects"].append({"id": "algo", "kind": "code", "lines": lines, "position": "left"})
    steps, columns = [], []
    prev_lines: list[str] = []
    for k, s in enumerate(slides[: config.LIMITS["stepper_steps"]], 1):
        cur = [t.text for t in s.text]
        changed = next((i for i, l in enumerate(cur) if l not in prev_lines), None)
        line = None
        if changed is not None:
            best = max(range(len(lines)), key=lambda j: _overlap(lines[j], cur[changed]), default=None)
            line = best if best is not None and _overlap(lines[best], cur[changed]) > 0 else None
        state = {}
        for m in VAR_RE.finditer(" ".join(cur)):
            name, val = m.group(1), float(m.group(2))
            state[name] = val
            if name not in columns and len(columns) < config.LIMITS["stepper_vars"]:
                columns.append(name)
        steps.append({"n": k, "line": line, "state": {c: state[c] for c in columns if c in state}})
        prev_lines = cur
    if columns:
        spec["objects"].append({"id": "state", "kind": "table", "columns": columns, "position": "right"})
    spec["steps"] = steps
    beats = spec["beats"]
    if beats:
        beats[0]["do"].append({"write": "algo"})
        if columns:
            beats[0]["do"].append({"fade_in": "state", "with_prev": True})
        rest = beats[1:] or beats
        for j, st in enumerate(steps):
            b = rest[min(len(rest) - 1, j * len(rest) // max(1, len(steps)))]
            b["do"].append({"step": {"target": "algo", "to": st["n"]}})
    return _hold_empty(spec)


def spec_table_build(scene: Scene, deck: Deck, plan: Plan) -> dict:
    spec = _envelope(scene)
    t = next((t for n in scene.slides for t in deck.slide(n).tables), None)
    if t is None:
        return _hold_empty(spec)
    rows = [r[: config.LIMITS["table_cols"]] for r in t.rows]
    header, body = (rows[0], rows[1:]) if t.header and rows else ([], rows)
    body = body[: config.LIMITS["table_rows"]]
    obj = {"id": "tbl", "kind": "table", "rows": body, "position": "body"}
    if header:
        obj["header"] = header
    spec["objects"].append(obj)
    beats = spec["beats"]
    if beats:
        beats[0]["do"].append({"fade_in": "tbl"})
        rest = beats[1:]
        for r in range(len(body)):
            if rest:
                rest[min(len(rest) - 1, r * len(rest) // max(1, len(body)))]["do"].append(
                    {"reveal": {"target": "tbl", "part": f"row:{r}"}})
            else:
                beats[0]["do"].append({"reveal": {"target": "tbl", "part": f"row:{r}"}})
    return _hold_empty(spec)


def spec_custom(scene: Scene, deck: Deck, plan: Plan) -> dict:
    spec = _envelope(scene)
    spec["class"] = class_name(scene.id)
    spec["brief"] = " ".join(words(scene.goal)[: config.LIMITS["custom_brief_words"]]) or scene.goal
    return _hold_empty(spec)


def spec_fallback(scene: Scene, deck: Deck, plan: Plan) -> dict:
    if not scene.slides or not deck.slide(scene.slides[0]).png:
        # no slide image (e.g. LibreOffice missing): show the slide's own text instead
        spec = _envelope(scene, "fallback_slide")
        title, items = _bullet_items(scene, deck, math=False)   # a fallback never needs LaTeX
        if title:
            spec["objects"].append({"id": "heading", "kind": "text", "text": title, "size": "title", "position": "title"})
        items = items or [{"id": "b1", "text": scene.goal, "level": 0}]
        spec["objects"].append({"id": "list", "kind": "bullets", "title": None, "items": items, "position": "body"})
        if spec["beats"]:
            spec["beats"][0]["do"] = ([{"write": "heading"}] if title else []) + [{"fade_in": "list", "with_prev": bool(title)}]
        return _hold_empty(spec)
    spec, _ = spec_image_reveal(scene, deck, plan, typ="fallback_slide")
    for b in spec["beats"]:
        b["do"] = [a for a in b["do"] if "zoom_image" not in a] or [{"hold": None}]
        if b["do"] and ("with_prev" in b["do"][0]):
            b["do"][0] = {k: v for k, v in b["do"][0].items() if k != "with_prev"}
    spec["camera"] = []
    return spec


def prefill(scene: Scene, deck: Deck, plan: Plan) -> tuple[dict, str]:
    """Returns (spec, who) where who is 'code' (final), 'model' (pre-fill for the spec writer),
    'coder' (custom) or 'fallback'."""
    if scene.fallback:
        return spec_fallback(scene, deck, plan), "fallback"
    t = scene.type
    if t == "title":
        return spec_title(scene, deck, plan), "code"
    if t == "section_card":
        return spec_section_card(scene, deck, plan), "code"
    if t == "bullet_build":
        return spec_bullet_build(scene, deck, plan), "code"
    if t == "image_reveal":
        spec, ambiguous = spec_image_reveal(scene, deck, plan)
        return spec, ("model" if ambiguous else "code")
    if t == "equation_derivation":
        if not latex_available():
            # no LaTeX: no template can render it, so don't spend spec-writer or repair calls on it
            return spec_fallback(scene, deck, plan), "fallback"
        return spec_equation_derivation(scene, deck, plan), "model"
    if t == "stepper":
        return spec_stepper(scene, deck, plan), "model"
    if t == "table_build":
        return spec_table_build(scene, deck, plan), "model"
    if t == "custom":
        return spec_custom(scene, deck, plan), "coder"
    return _hold_empty(_envelope(scene)), "model"
