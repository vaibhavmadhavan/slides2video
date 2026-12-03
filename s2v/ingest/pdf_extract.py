"""PDF extraction with PyMuPDF (F3, F7 math glyphs, F9 header/footer stripping)."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from ..contracts.deck import Deck, Equation, Image, Slide, Source, TextBlock
from ..util import sha256_file
from .latex import normalize

MATH_FONT = re.compile(r"CMMI|CMSY|CMEX|CMBSY|MSAM|MSBM|LMMath|STIXMath|STIXGeneral-Italic|Cambria\s?Math|"
                       r"Symbol|rsfs|eufm|esint|Asana|XITSMath|LatinModernMath", re.I)
MATH_CHARS = set("∑∏∫∂∇≤≥≠≈∈∉⊂⊆∪∩∞±×÷√αβγδεζηθλμνξπρστφχψωΓΔΘΛΞΠΣΦΨΩ→⇒⇔∀∃‖")
BULLET = re.compile(r"^\s*([•▪▸►▶◦‣∙·\-–—*]|\d+[.)])\s+")
BAND = 0.12            # top / bottom fraction of the page treated as header / footer zone
MIN_REPEAT_PAGES = 3


def _norm_line(t: str) -> str:
    return re.sub(r"\d+", "#", " ".join(t.split())).strip().lower()


def _lines(page) -> list[dict]:
    """Lines with text, bbox (fractions), max font size, math share."""
    W, H = page.rect.width, page.rect.height
    out = []
    d = page.get_text("dict")
    for bi, b in enumerate(d.get("blocks", [])):
        if b.get("type") != 0:
            continue
        for ln in b.get("lines", []):
            spans = [s for s in ln.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            text = "".join(s["text"] for s in spans)
            chars = sum(len(s["text"].strip()) for s in spans) or 1
            mchars = sum(len(s["text"].strip()) for s in spans
                         if MATH_FONT.search(s.get("font", "")) or any(c in MATH_CHARS for c in s["text"]))
            x0, y0, x1, y1 = ln["bbox"]
            out.append({"text": " ".join(text.split()), "block": bi,
                        "box": [round(x0 / W, 4), round(y0 / H, 4), round(x1 / W, 4), round(y1 / H, 4)],
                        "size": max(s.get("size", 0) for s in spans), "math": mchars / chars,
                        "mchars": mchars})
    return out


def repeated_margin_lines(pages_lines: list[list[dict]]) -> set[str]:
    """F9: normalised lines that repeat in the top/bottom band on many pages (Beamer navigation, footers)."""
    n = len(pages_lines)
    if n < MIN_REPEAT_PAGES:
        return set()
    cnt = Counter()
    for lines in pages_lines:
        seen = {_norm_line(l["text"]) for l in lines if l["box"][1] < BAND or l["box"][3] > 1 - BAND}
        cnt.update(seen)
    need = max(MIN_REPEAT_PAGES, int(0.5 * n + 0.5))
    rep = {t for t, c in cnt.items() if c >= need and t}
    # page numbers like "# / #" or "#" in the margins are always stripped
    rep |= {t for t in cnt if re.fullmatch(r"#(\s*(/|of)\s*#)?", t)}
    return rep


def extract_pdf(path: Path, ws) -> Deck:
    import pymupdf as fitz
    doc = fitz.open(str(path))
    pages_lines = [_lines(p) for p in doc]
    strip = repeated_margin_lines(pages_lines)
    slides = []
    deck_title = (doc.metadata or {}).get("title") or ""
    for pi, page in enumerate(doc):
        idx = pi + 1
        s = Slide(idx=idx)
        lines = []
        for l in pages_lines[pi]:
            in_band = l["box"][1] < BAND or l["box"][3] > 1 - BAND
            if in_band and _norm_line(l["text"]) in strip:
                s.stripped.append(l["text"])
            else:
                lines.append(l)
        if lines:
            top = [l for l in lines if l["box"][1] < 0.35] or lines
            biggest = max(l["size"] for l in top)
            tl = [l for l in top if l["size"] >= biggest - 0.5]
            if biggest >= 1.15 * min(l["size"] for l in lines) or len(lines) == 1:
                s.title = " ".join(l["text"] for l in tl[:2])
                lines = [l for l in lines if l not in tl[:2]]
        # math lines become equation candidates; the rest group into text blocks by PDF block
        x_min = min((l["box"][0] for l in lines), default=0)
        n_text = n_eq = 0
        cur_block, cur = None, None
        for l in lines:
            if l["math"] >= 0.5 and l["mchars"] >= 3:
                n_eq += 1
                s.equations.append(Equation(id=f"e{idx}.{n_eq}", latex=normalize(l["text"]), raw=l["text"],
                                            source="pdf_text", box=l["box"]))
                cur_block = None
                continue
            text = BULLET.sub("", l["text"])
            level = 1 if l["box"][0] - x_min > 0.04 else 0
            new_item = bool(BULLET.match(l["text"])) or l["block"] != cur_block
            if new_item or cur is None:
                n_text += 1
                cur = TextBlock(id=f"x{idx}.{n_text}", text=text, level=level, box=list(l["box"]))
                s.text.append(cur)
            else:
                cur.text = f"{cur.text} {text}"
                cur.box = [min(cur.box[0], l["box"][0]), cur.box[1], max(cur.box[2], l["box"][2]), l["box"][3]]
            cur_block = l["block"]
        # images
        W, H = page.rect.width, page.rect.height
        n_img = 0
        for info in page.get_image_info(xrefs=True):
            x0, y0, x1, y1 = info["bbox"]
            if (x1 - x0) * (y1 - y0) < 0.01 * W * H:
                continue
            n_img += 1
            iid = f"i{idx}.{n_img}"
            rel = None
            try:
                xref = info.get("xref")
                if xref:
                    pix = fitz.Pixmap(doc, xref)
                    if pix.n - pix.alpha >= 4:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    out = ws.images_dir / f"{iid}.png"
                    out.parent.mkdir(parents=True, exist_ok=True)
                    pix.save(str(out))
                    rel = ws.rel(out)
            except Exception:
                rel = None
            s.images.append(Image(id=iid, path=rel, kind="picture",
                                  box=[round(x0 / W, 4), round(y0 / H, 4), round(x1 / W, 4), round(y1 / H, 4)]))
        try:
            s.shape_count = len(page.get_drawings()) // 4
        except Exception:
            s.shape_count = 0
        math_chars = sum(l["mchars"] for l in pages_lines[pi])
        if math_chars >= 5:
            s.flags.append("pdf_math_glyphs")
        if not deck_title and idx == 1 and s.title:
            deck_title = s.title
        slides.append(s)
    deck = Deck(source=Source(path=f"input/{path.name}", sha256=sha256_file(path), kind="pdf",
                              slide_count=len(slides)), title=deck_title or path.stem, slides=slides)
    return deck
