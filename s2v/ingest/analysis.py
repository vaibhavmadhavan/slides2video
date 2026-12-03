"""Risk flags (F7), OCR gate (F8), step and repeat groups (F10)."""
from __future__ import annotations

import re
import subprocess
from functools import lru_cache
from pathlib import Path

from ..config import FLAG_IMAGE_DOMINANT, FLAG_LOW_TEXT_WORDS, FLAG_SHAPE_HEAVY, OCR_MISSING_WORDS
from ..contracts.deck import Slide
from ..util import jaccard, which, words


def slide_words(s: Slide, include_title: bool = True) -> list[str]:
    parts = [s.title] if include_title else []
    parts += [t.text for t in s.text]
    parts += [" ".join(" ".join(r) for r in t.rows) for t in s.tables]
    return [w.lower() for w in words(" ".join(parts))]


def compute_flags(s: Slide) -> list[str]:
    flags = set(s.flags)
    area = 0.0
    for im in s.images:
        if im.box:
            area += max(0.0, im.box[2] - im.box[0]) * max(0.0, im.box[3] - im.box[1])
    if area >= FLAG_IMAGE_DOMINANT:
        flags.add("image_dominant")
    body_words = len(slide_words(s, include_title=False)) + sum(len(e.latex) // 6 for e in s.equations)
    if body_words < FLAG_LOW_TEXT_WORDS:
        flags.add("low_text")
    if s.shape_count >= FLAG_SHAPE_HEAVY:
        flags.add("shape_heavy")
    return sorted(flags)


# ---------------------------------------------------------------- OCR gate

@lru_cache(maxsize=1)
def _dictionary() -> frozenset[str]:
    p = Path("/usr/share/dict/words")
    if not p.exists():
        return frozenset()
    return frozenset(w.strip().lower() for w in p.read_text(errors="ignore").splitlines() if w.strip())


def ocr_text(png: Path) -> str | None:
    exe = which("tesseract")
    if not exe or not png.exists():
        return None
    try:
        p = subprocess.run([exe, str(png), "stdout", "--psm", "3"], capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return None
    return p.stdout if p.returncode == 0 else None


def missing_words(ocr: str, s: Slide) -> list[str]:
    """Dictionary words OCR sees on the slide that extraction did not capture."""
    have = set(slide_words(s))
    have |= {w.lower() for e in s.equations for w in re.findall(r"[A-Za-z]{3,}", e.latex)}
    d = _dictionary()
    miss = []
    for w in {w.lower() for w in re.findall(r"[A-Za-z]{4,}", ocr)}:
        if w in have or (w.endswith("s") and w[:-1] in have):
            continue
        if d and w not in d:
            continue
        miss.append(w)
    return sorted(miss)


STRONG_FLAGS = {"image_dominant", "ole", "smartart", "chart", "shape_heavy", "pdf_math_glyphs"}


def route_slide(s: Slide, ws) -> None:
    """Sets ocr, route and confidence. Vision only when flags AND OCR agree content is missing."""
    if s.hidden:
        return
    s.flags = compute_flags(s)
    if not s.flags:
        s.route, s.confidence = "native", "high"
        return
    can_see = bool(s.png) and ws.p(s.png).exists()
    if "pdf_math_glyphs" in s.flags and not any(e.source == "vision" for e in s.equations):
        # PDF maths read from glyphs is unreliable; vision reads it and the compile check verifies it.
        s.route, s.confidence, s.vision_pending = ("vision", "low", True) if can_see else ("native", "low", False)
        return
    text = ocr_text(ws.p(s.png)) if can_see else None
    if text is None:
        # No OCR to confirm: only strong flags justify a vision read; low_text alone does not.
        s.ocr.ran = False
        strong = set(s.flags) & STRONG_FLAGS
        if strong and can_see:
            s.route, s.confidence, s.vision_pending = "vision", "low", True
        else:
            s.route, s.confidence = "native", "low" if strong else "medium"
        return
    miss = missing_words(text, s)
    s.ocr.ran, s.ocr.missing_words, s.ocr.sample = True, len(miss), miss[:10]
    if len(miss) >= OCR_MISSING_WORDS:
        s.route, s.confidence, s.vision_pending = "vision", "low", True
    else:
        s.route, s.confidence = "ocr_checked", "medium" if miss else "high"


# ---------------------------------------------------------------- step / repeat groups

def _norm_title(t: str) -> str:
    t = re.sub(r"\(\s*(cont\.?|continued|\d+)\s*\)|\b\d+\s*/\s*\d+\b", "", t.lower())
    return " ".join(t.split()).strip(" :-–")


STEP_SIMILARITY = 0.6          # same title
STEP_SIMILARITY_STRONG = 0.8   # any title


def detect_groups(slides: list[Slide]) -> None:
    """Step groups (gN): consecutive slides whose body text largely overlaps (builds, algorithm steps).
    Repeat groups (rN): consecutive slides with the same title that are not a step run."""
    vis = [s for s in slides if not s.hidden]
    for s in vis:
        s.step_group = s.repeat_group = None
    bodies = [slide_words(s, include_title=False) for s in vis]
    g = 0
    i = 0
    while i < len(vis) - 1:
        j = i
        while j + 1 < len(vis) and bodies[j] and bodies[j + 1]:
            sim = jaccard(bodies[j], bodies[j + 1])
            same_title = _norm_title(vis[j].title) == _norm_title(vis[j + 1].title)
            if not (sim >= STEP_SIMILARITY_STRONG or (same_title and sim >= STEP_SIMILARITY)):
                break
            j += 1
        if j > i:
            g += 1
            for k in range(i, j + 1):
                vis[k].step_group = f"g{g}"
            i = j + 1
        else:
            i += 1
    r = 0
    i = 0
    while i < len(vis) - 1:
        t = _norm_title(vis[i].title)
        j = i
        while t and j + 1 < len(vis) and _norm_title(vis[j + 1].title) == t and \
                vis[j + 1].step_group is None and vis[i].step_group is None:
            j += 1
        if j > i:
            r += 1
            for k in range(i, j + 1):
                vis[k].repeat_group = f"r{r}"
            i = j + 1
        else:
            i += 1
