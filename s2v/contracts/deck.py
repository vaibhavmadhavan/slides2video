"""deck.json (S1 -> S2, S6) and ingest/vision/<slide>.json (fallback reader)."""
from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

Box = list[float]  # [x0, y0, x1, y1] fractions, origin top-left

FLAG_NAMES = ["image_dominant", "low_text", "ole", "smartart", "chart", "shape_heavy", "pdf_math_glyphs"]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(Model):
    path: str
    sha256: str
    kind: Literal["pptx", "pdf"]
    slide_count: int


class TextBlock(Model):
    id: str
    text: str
    level: int = 0
    box: Optional[Box] = None
    source: Literal["native", "vision"] = "native"


class Equation(Model):
    id: str
    latex: str
    source: Literal["omml", "pdf_text", "vision"]
    compiles: Optional[bool] = None    # None = not checked (no LaTeX installed)
    display: bool = True
    box: Optional[Box] = None
    raw: Optional[str] = None          # pre-normalisation LaTeX, for review


class Table(Model):
    id: str
    header: bool = True
    rows: list[list[str]]
    box: Optional[Box] = None
    source: Literal["native", "vision"] = "native"


class Image(Model):
    id: str
    path: Optional[str] = None
    kind: Literal["picture", "chart", "smartart", "ole"] = "picture"
    box: Optional[Box] = None
    description: Optional[str] = None  # vision-read figures only


class OCR(Model):
    ran: bool = False
    missing_words: int = 0
    sample: list[str] = Field(default_factory=list)


class Slide(Model):
    idx: int
    hidden: bool = False
    title: str = ""
    text: list[TextBlock] = Field(default_factory=list)
    notes: str = ""
    equations: list[Equation] = Field(default_factory=list)
    tables: list[Table] = Field(default_factory=list)
    images: list[Image] = Field(default_factory=list)
    png: Optional[str] = None
    thumb: Optional[str] = None
    flags: list[str] = Field(default_factory=list)
    ocr: OCR = Field(default_factory=OCR)
    route: Literal["native", "ocr_checked", "vision"] = "native"
    confidence: Literal["high", "medium", "low"] = "high"
    step_group: Optional[str] = None
    repeat_group: Optional[str] = None
    stripped: list[str] = Field(default_factory=list)
    vision_pending: bool = False       # routed to vision, reader output not merged yet
    shape_count: int = 0


class Deck(Model):
    schema_version: Literal[1] = 1
    source: Source
    title: str
    slides: list[Slide]

    def slide(self, idx: int) -> Slide:
        for s in self.slides:
            if s.idx == idx:
                return s
        raise KeyError(f"slide {idx} not in deck")

    def visible(self) -> list[Slide]:
        return [s for s in self.slides if not s.hidden]


# ---------------------------------------------------------------- vision (fallback reader)

class VisionEquation(Model):
    latex: str
    box: Optional[Box] = None


class VisionTable(Model):
    rows: list[list[str]]
    header: bool = True


class VisionFigure(Model):
    description: str = Field(max_length=400)
    box: Optional[Box] = None


class VisionSlide(Model):
    schema_version: Literal[1] = 1
    slide: int
    text: list[str] = Field(default_factory=list)
    equations: list[VisionEquation] = Field(default_factory=list)
    tables: list[VisionTable] = Field(default_factory=list)
    figures: list[VisionFigure] = Field(default_factory=list)
    illegible: list[str] = Field(default_factory=list)
