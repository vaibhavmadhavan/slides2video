"""Slide images (F6): PPTX -> PDF with LibreOffice, then every page -> 300 dpi PNG + 1280 px thumb."""
from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from ..config import SLIDE_DPI, THUMB_LONG_EDGE
from ..util import S2VError, which


def soffice_bin() -> str | None:
    return which("soffice", "libreoffice") or next(
        (p for p in ["/Applications/LibreOffice.app/Contents/MacOS/soffice"] if os.path.exists(p)), None)


def pptx_to_pdf(src: Path, out_dir: Path) -> Path:
    exe = soffice_bin()
    if not exe:
        raise S2VError("LibreOffice not found (brew install --cask libreoffice)")
    out_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as profile:
        cmd = [exe, f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", "pdf",
               "--outdir", str(out_dir), str(src)]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    pdf = out_dir / (src.stem + ".pdf")
    if p.returncode != 0 or not pdf.exists():
        raise S2VError(f"LibreOffice conversion failed: {(p.stderr or p.stdout)[-400:]}")
    return pdf


def render_pdf_pages(pdf: Path, ws, slide_numbers: list[int]) -> dict[int, tuple[str, str]]:
    """Renders page i to slide_numbers[i]. Returns {slide: (png_rel, thumb_rel)}."""
    import pymupdf as fitz
    from PIL import Image
    ws.slides_dir.mkdir(parents=True, exist_ok=True)
    ws.thumbs_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    doc = fitz.open(str(pdf))
    for page, idx in zip(doc, slide_numbers):
        png = ws.slide_png(idx)
        pix = page.get_pixmap(dpi=SLIDE_DPI, alpha=False)
        pix.save(str(png))
        im = Image.open(png)
        im.thumbnail((THUMB_LONG_EDGE, THUMB_LONG_EDGE))
        thumb = ws.slide_thumb(idx)
        im.convert("RGB").save(thumb, "JPEG", quality=85)
        out[idx] = (ws.rel(png), ws.rel(thumb))
    return out


def render_slides(ws, src: Path, deck) -> list[str]:
    """Fills png/thumb on deck slides. Returns warnings."""
    warnings = []
    visible = [s.idx for s in deck.slides if not s.hidden]
    if deck.source.kind == "pdf":
        pdf = src
        numbers = visible
    else:
        try:
            pdf = pptx_to_pdf(src, ws.p("ingest", "pdf"))
        except S2VError as e:
            return [str(e) + "; slide images skipped"]
        import pymupdf as fitz
        n_pages = len(fitz.open(str(pdf)))
        if n_pages == len(visible):
            numbers = visible
        elif n_pages == len(deck.slides):
            numbers = [s.idx for s in deck.slides]
        else:
            warnings.append(f"PDF has {n_pages} pages for {len(visible)} visible slides; mapping in order")
            numbers = visible[:n_pages]
    got = render_pdf_pages(pdf, ws, numbers)
    for s in deck.slides:
        if s.idx in got and not s.hidden:
            s.png, s.thumb = got[s.idx]
    return warnings
