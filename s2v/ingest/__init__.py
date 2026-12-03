"""S1 ingest: deck file -> deck.json + coverage.md (+ vision merge for flagged slides)."""
from __future__ import annotations

from pathlib import Path

from .. import config
from ..cache import Manifest
from ..contracts.deck import Deck, Equation, Image, Table, TextBlock, VisionSlide
from ..util import atomic_write_text, read_json, sha256_file
from .analysis import detect_groups, route_slide
from .latex import check_compiles, normalize
from .omml import omml_to_latex
from .pdf_extract import extract_pdf
from .pptx_extract import extract_pptx
from .render_slides import render_slides


def ingest_key(ws) -> str:
    src = ws.input_file()
    cfg = {k: getattr(config, k) for k in ("FLAG_IMAGE_DOMINANT", "FLAG_LOW_TEXT_WORDS", "FLAG_SHAPE_HEAVY",
                                           "OCR_MISSING_WORDS", "SLIDE_DPI", "THUMB_LONG_EDGE")}
    return Manifest.key(config.INGEST_VERSION, {"sha": sha256_file(src), "cfg": cfg})


def _compile_all(ws, deck: Deck) -> None:
    eqs = [e for s in deck.slides for e in s.equations]
    results = check_compiles([e.latex for e in eqs], ws.cache_dir / "latex_compile.json")
    for e, ok in zip(eqs, results):
        e.compiles = ok


def run_ingest(ws, force: bool = False) -> tuple[str, list[str]]:
    man = Manifest(ws)
    key = ingest_key(ws)
    if not force and man.fresh("S1/deck", key):
        return "cached", []
    src = ws.input_file()
    warnings: list[str] = []
    if src.suffix.lower() == ".pptx":
        deck, jobs = extract_pptx(src, ws)
        latex = omml_to_latex([el for _, _, el in jobs])
        for (idx, k, _), tex in zip(jobs, latex):
            eq = deck.slide(idx).equations[k]
            eq.raw = tex
            eq.latex = normalize(tex)
    else:
        deck = extract_pdf(src, ws)
    warnings += render_slides(ws, src, deck)
    _compile_all(ws, deck)
    for s in deck.slides:
        route_slide(s, ws)
    detect_groups(deck.slides)
    merge_vision(ws, deck, save=False)
    ws.save_deck(deck)
    write_coverage(ws, deck, warnings)
    man.put("S1/deck", key, [ws.rel(ws.deck_json), ws.rel(ws.coverage_md)])
    man.save()
    return "ok", warnings


def pending_vision(deck: Deck) -> list[int]:
    return [s.idx for s in deck.slides if s.vision_pending and not s.hidden]


def merge_vision(ws, deck: Deck | None = None, save: bool = True) -> list[int]:
    """Merges ingest/vision/<slide>.json into deck.json for slides routed to vision."""
    deck = deck or ws.deck_data()
    merged = []
    for s in deck.slides:
        vp = ws.vision_dir / f"{s.idx:03d}.json"
        if not s.vision_pending or not vp.exists():
            continue
        v = VisionSlide.model_validate(read_json(vp))
        n = len(s.text)
        for line in v.text:
            n += 1
            s.text.append(TextBlock(id=f"x{s.idx}.{n}", text=line, level=0, source="vision"))
        if "pdf_math_glyphs" in s.flags and v.equations:
            s.equations = [e for e in s.equations if e.source != "pdf_text"]
        for ve in v.equations:
            s.equations.append(Equation(id=f"e{s.idx}.{len(s.equations) + 1}", latex=normalize(ve.latex),
                                        raw=ve.latex, source="vision", box=ve.box))
        for vt in v.tables:
            s.tables.append(Table(id=f"t{s.idx}.{len(s.tables) + 1}", rows=vt.rows, header=vt.header,
                                  source="vision"))
        for vf in v.figures:
            s.images.append(Image(id=f"i{s.idx}.{len(s.images) + 1}", kind="picture", box=vf.box,
                                  description=vf.description))
        s.vision_pending = False
        s.confidence = "low" if v.illegible else "medium"
        merged.append(s.idx)
    if merged:
        _compile_all(ws, deck)
    if save and merged:
        ws.save_deck(deck)
        write_coverage(ws, deck, [])
    return merged


def write_coverage(ws, deck: Deck, warnings: list[str]) -> None:
    vis = deck.visible()
    hidden = len(deck.slides) - len(vis)
    flagged = [s for s in vis if s.flags]
    vision = [s for s in vis if s.route == "vision"]
    eqs = [e for s in vis for e in s.equations]
    compiled = sum(1 for e in eqs if e.compiles)
    unchecked = sum(1 for e in eqs if e.compiles is None)
    lines = [f"# Coverage: {deck.title}", "",
             f"Slides: {len(deck.slides)} ({hidden} hidden). Flagged: {len(flagged)}. "
             f"Sent to vision: {len(vision)} ({100 * len(vision) / max(1, len(vis)):.0f}%). "
             f"Equations compiled: {compiled}/{len(eqs)}" + (f" ({unchecked} unchecked: no LaTeX)" if unchecked else "") + ".",
             ""]
    for w in warnings:
        lines.append(f"> warning: {w}")
    if warnings:
        lines.append("")
    lines += ["| slide | route | confidence | flags | note |", "|---|---|---|---|---|"]
    order = {"low": 0, "medium": 1, "high": 2}
    for s in sorted(vis, key=lambda s: (order[s.confidence], s.idx)):
        notes = []
        if s.vision_pending:
            notes.append("vision pending")
        if s.ocr.ran and s.ocr.missing_words:
            notes.append(f"OCR: {s.ocr.missing_words} missing ({', '.join(s.ocr.sample[:4])})")
        if s.flags and not s.ocr.ran and s.route == "vision" and "pdf_math_glyphs" not in s.flags:
            notes.append("OCR unavailable")
        bad = [e.id for e in s.equations if e.compiles is False]
        if bad:
            notes.append("does not compile: " + ", ".join(bad))
        if s.step_group or s.repeat_group:
            notes.append(f"group {s.step_group or s.repeat_group}")
        if s.stripped:
            notes.append(f"stripped {len(s.stripped)} header/footer lines")
        lines.append(f"| {s.idx} | {s.route} | {s.confidence} | {', '.join(s.flags) or '-'} | {'; '.join(notes)} |")
    atomic_write_text(ws.coverage_md, "\n".join(lines) + "\n")
