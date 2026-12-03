"""PPTX extraction (F2, F3): text, notes, tables, images, charts, SmartArt, OLE, OMML."""
from __future__ import annotations

import io
from pathlib import Path

from lxml import etree

from ..contracts.deck import Deck, Equation, Image, Slide, Source, Table, TextBlock
from ..util import sha256_file
from .omml import find_omml

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
DGM_URI = "http://schemas.openxmlformats.org/drawingml/2006/diagram"
OLE_URI = "http://schemas.openxmlformats.org/presentationml/2006/ole"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
DGM_NS = "http://schemas.openxmlformats.org/drawingml/2006/diagram"

SKIP_PLACEHOLDERS = {"FOOTER", "SLIDE_NUMBER", "DATE"}


def _box(x, y, w, h, sw, sh):
    if None in (x, y, w, h) or not sw or not sh:
        return None
    b = [x / sw, y / sh, (x + w) / sw, (y + h) / sh]
    return [round(min(max(v, 0.0), 1.0), 4) for v in b]


def _iter_shapes(shapes, xf=None):
    """Yields (shape, absolute (x, y, w, h)) with group transforms applied, in source order."""
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    for sh in shapes:
        x, y, w, h = sh.left, sh.top, sh.width, sh.height
        if xf and None not in (x, y, w, h):
            ox, oy, sx, sy, cx, cy = xf
            x, y, w, h = ox + (x - cx) * sx, oy + (y - cy) * sy, w * sx, h * sy
        if sh.shape_type == MSO_SHAPE_TYPE.GROUP:
            g = sh._element.grpSpPr.find(f"{{{A_NS}}}xfrm")
            sub = None
            if g is not None:
                off, ext = g.find(f"{{{A_NS}}}off"), g.find(f"{{{A_NS}}}ext")
                choff, chext = g.find(f"{{{A_NS}}}chOff"), g.find(f"{{{A_NS}}}chExt")
                if None not in (off, ext, choff, chext):
                    cw, ch = int(chext.get("cx")) or 1, int(chext.get("cy")) or 1
                    sx, sy = int(ext.get("cx")) / cw, int(ext.get("cy")) / ch
                    ox, oy = x if x is not None else int(off.get("x")), y if y is not None else int(off.get("y"))
                    sub = (ox, oy, sx, sy, int(choff.get("x")), int(choff.get("y")))
            yield from _iter_shapes(sh.shapes, sub)
        else:
            yield sh, (x, y, w, h)


def _graphic_uri(sh) -> str | None:
    gd = sh._element.find(f".//{{{A_NS}}}graphicData")
    return gd.get("uri") if gd is not None else None


def _smartart_text(slide, sh) -> list[str]:
    rel = sh._element.find(f".//{{{DGM_NS}}}relIds")
    if rel is None:
        return []
    rid = rel.get(f"{{{R_NS}}}dm")
    try:
        part = slide.part.related_part(rid)
        root = etree.fromstring(part.blob)
    except Exception:
        return []
    return [t.text.strip() for t in root.iter(f"{{{A_NS}}}t") if t.text and t.text.strip()]


def _para_boxes(box, paras: list[str]):
    """Approximate per-paragraph boxes by splitting the shape box in proportion to estimated lines."""
    if not box or not paras:
        return [box] * len(paras)
    lines = [max(1, len(p) // 60 + 1) for p in paras]
    total = sum(lines)
    y0, h = box[1], box[3] - box[1]
    out, acc = [], 0
    for n in lines:
        out.append([box[0], round(y0 + h * acc / total, 4), box[2], round(y0 + h * (acc + n) / total, 4)])
        acc += n
    return out


def _save_image(blob: bytes, ext: str, dst_base: Path) -> Path:
    from PIL import Image as PILImage
    dst_base.parent.mkdir(parents=True, exist_ok=True)
    try:
        im = PILImage.open(io.BytesIO(blob))
        im.load()
        out = dst_base.with_suffix(".png")
        if im.mode not in ("RGB", "RGBA", "L", "LA"):
            im = im.convert("RGBA")
        im.save(out)
        return out
    except Exception:
        out = dst_base.with_suffix("." + (ext or "bin"))
        out.write_bytes(blob)
        return out


def extract_pptx(path: Path, ws) -> tuple[Deck, list]:
    """Returns the deck (equations with raw OMML text as placeholder) and the OMML jobs list.

    OMML jobs: (slide_idx, eq_index_in_slide, element) for batch conversion by the caller.
    """
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE, PP_PLACEHOLDER

    prs = Presentation(str(path))
    sw, sh_ = prs.slide_width, prs.slide_height
    slides: list[Slide] = []
    omml_jobs = []
    deck_title = ""
    for idx, slide in enumerate(prs.slides, start=1):
        hidden = slide._element.get("show") == "0"
        if hidden:
            slides.append(Slide(idx=idx, hidden=True))
            continue
        s = Slide(idx=idx)
        n_text = n_img = n_tab = 0
        stripped = []
        title_shape = slide.shapes.title
        if title_shape is not None and title_shape.has_text_frame:
            s.title = " ".join(title_shape.text_frame.text.split())
        shape_count = 0
        for shp, (x, y, w, h) in _iter_shapes(slide.shapes):
            box = _box(x, y, w, h, sw, sh_)
            if shp.is_placeholder:
                try:
                    pht = shp.placeholder_format.type
                    name = pht.name if pht is not None else ""
                except Exception:
                    name = ""
                if name in SKIP_PLACEHOLDERS:
                    if shp.has_text_frame and shp.text_frame.text.strip():
                        stripped.append(shp.text_frame.text.strip())
                    continue
                if title_shape is not None and shp.shape_id == title_shape.shape_id:
                    for el, disp in find_omml(shp._element):
                        omml_jobs.append((idx, len(s.equations), el))
                        s.equations.append(Equation(id=f"e{idx}.{len(s.equations) + 1}", latex="",
                                                    source="omml", display=disp, box=box))
                    continue
            uri = _graphic_uri(shp)
            if shp.has_text_frame:
                paras = [(" ".join(p.text.split()), p.level) for p in shp.text_frame.paragraphs]
                paras = [(t, lv) for t, lv in paras if t]
                for (t, lv), pbox in zip(paras, _para_boxes(box, [t for t, _ in paras])):
                    n_text += 1
                    s.text.append(TextBlock(id=f"x{idx}.{n_text}", text=t, level=min(lv, 1), box=pbox))
                if not paras and shp.shape_type == MSO_SHAPE_TYPE.AUTO_SHAPE:
                    shape_count += 1
            elif shp.shape_type in (MSO_SHAPE_TYPE.AUTO_SHAPE, MSO_SHAPE_TYPE.FREEFORM, MSO_SHAPE_TYPE.LINE):
                shape_count += 1
            if getattr(shp, "has_table", False) and shp.has_table:
                n_tab += 1
                rows = [[" ".join(c.text.split()) for c in r.cells] for r in shp.table.rows]
                s.tables.append(Table(id=f"t{idx}.{n_tab}", rows=rows, box=box))
            elif getattr(shp, "has_chart", False) and shp.has_chart:
                n_img += 1
                s.images.append(Image(id=f"i{idx}.{n_img}", kind="chart", box=box))
                s.flags.append("chart")
                try:
                    ch = shp.chart
                    cats = [str(c) for c in ch.plots[0].categories]
                    series = list(ch.series)
                    header = ["category"] + [se.name for se in series]
                    rows = [header] + [[cats[i]] + [str(se.values[i]) for se in series] for i in range(len(cats))]
                    n_tab += 1
                    s.tables.append(Table(id=f"t{idx}.{n_tab}", rows=rows, box=box))
                except Exception:
                    pass
            elif uri == DGM_URI:
                n_img += 1
                s.images.append(Image(id=f"i{idx}.{n_img}", kind="smartart", box=box))
                s.flags.append("smartart")
                for t in _smartart_text(slide, shp):
                    n_text += 1
                    s.text.append(TextBlock(id=f"x{idx}.{n_text}", text=t, level=1, box=box))
            elif uri == OLE_URI or shp.shape_type == MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT:
                n_img += 1
                s.images.append(Image(id=f"i{idx}.{n_img}", kind="ole", box=box))
                s.flags.append("ole")
            elif shp.shape_type == MSO_SHAPE_TYPE.PICTURE or (shp.is_placeholder and hasattr(shp, "image")):
                try:
                    img = shp.image
                    n_img += 1
                    iid = f"i{idx}.{n_img}"
                    out = _save_image(img.blob, img.ext, ws.images_dir / iid)
                    s.images.append(Image(id=iid, path=ws.rel(out), kind="picture", box=box))
                except Exception:
                    pass
            for el, disp in find_omml(shp._element):
                omml_jobs.append((idx, len(s.equations), el))
                s.equations.append(Equation(id=f"e{idx}.{len(s.equations) + 1}", latex="",
                                            source="omml", display=disp, box=box))
        if slide.has_notes_slide:
            nt = slide.notes_slide.notes_text_frame
            s.notes = (nt.text if nt is not None else "").strip()
        s.stripped = stripped
        s.shape_count = shape_count
        s.flags = sorted(set(s.flags))
        if not deck_title and s.title:
            deck_title = s.title
        slides.append(s)
    title = (prs.core_properties.title or "").strip() or deck_title or path.stem
    deck = Deck(source=Source(path=f"input/{path.name}", sha256=sha256_file(path), kind="pptx",
                              slide_count=len(slides)), title=title, slides=slides)
    return deck, omml_jobs
