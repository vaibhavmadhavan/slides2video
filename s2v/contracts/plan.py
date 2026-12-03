"""plan.yaml (S3 writes, operator edits, S4 fills beats) and script/<section>.yaml."""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ..config import CAMERA_MOVES, SCENE_TYPES

SCENE_ID = re.compile(r"^[a-z][a-z0-9_]{2,40}$")
SECTION_ID = re.compile(r"^sec\d{2}$")
BEAT_ID = re.compile(r"^[a-z][a-z0-9_]{2,40}\.b\d{2}$")
WHY = Literal["bridge", "intuition", "example", "restatement"]


class M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Approval(M):
    at: str
    plan_hash: str


class SectionRef(M):
    id: str
    title: str
    scenes: list[str]

    @field_validator("id")
    @classmethod
    def _id(cls, v):
        if not SECTION_ID.match(v):
            raise ValueError(f"section id {v!r} must look like sec02")
        return v


class ContinuityUse(M):
    scene: str
    object: str
    as_: Optional[str] = Field(default=None, alias="as")
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class Continuity(M):
    uses: list[ContinuityUse] = Field(default_factory=list)


class CameraHint(M):
    move: str
    target_hint: Optional[str] = None

    @field_validator("move")
    @classmethod
    def _move(cls, v):
        if v not in CAMERA_MOVES:
            raise ValueError(f"camera move {v!r} not in {sorted(CAMERA_MOVES)}")
        return v


class Beat(M):
    id: Optional[str] = None
    text: str
    source: Literal["slide", "added"]
    slides: list[int] = Field(default_factory=list)
    why: Optional[WHY] = None


class Scene(M):
    id: str
    section: str
    slides: list[int] = Field(default_factory=list)
    type: str
    goal: str
    diagram: Literal["reuse", "redraw", "none"] = "none"
    custom: bool = False
    continuity: Continuity = Field(default_factory=Continuity)
    camera: list[CameraHint] = Field(default_factory=list)
    notes_for_writer: Optional[str] = None
    fallback: Optional[Literal["slide_image"]] = None
    beats: list[Beat] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _id(cls, v):
        if not SCENE_ID.match(v):
            raise ValueError(f"scene id {v!r} must match {SCENE_ID.pattern}")
        return v

    @field_validator("type")
    @classmethod
    def _type(cls, v):
        if v not in SCENE_TYPES:
            raise ValueError(f"scene type {v!r} not in the catalogue")
        return v

    @field_validator("continuity", mode="before")
    @classmethod
    def _cont(cls, v):
        return v or {}

    @field_validator("camera", "beats", mode="before")
    @classmethod
    def _lists(cls, v):
        return v or []


class Skipped(M):
    slide: int
    reason: str


class LexSuggestion(M):
    word: str
    say: Optional[str] = None
    ipa: Optional[str] = None


class Plan(M):
    schema_version: Literal[1] = 1
    deck: str
    approved: Optional[Approval] = None
    sections: list[SectionRef]
    scenes: list[Scene]
    skipped: list[Skipped] = Field(default_factory=list)
    lexicon_suggestions: list[LexSuggestion] = Field(default_factory=list)

    @field_validator("skipped", "lexicon_suggestions", mode="before")
    @classmethod
    def _lists(cls, v):
        return v or []

    def scene(self, sid: str) -> Scene:
        for s in self.scenes:
            if s.id == sid:
                return s
        raise KeyError(f"scene {sid} not in plan")

    def section_of(self, sid: str) -> SectionRef:
        for sec in self.sections:
            if sid in sec.scenes:
                return sec
        raise KeyError(f"scene {sid} in no section")

    def ordered_scenes(self) -> list[Scene]:
        """Scenes in section order (the video's order)."""
        by_id = {s.id: s for s in self.scenes}
        out = []
        for sec in self.sections:
            out.extend(by_id[i] for i in sec.scenes if i in by_id)
        return out


# ---------------------------------------------------------------- script/<section>.yaml

class ScriptBeat(M):
    text: str
    source: Literal["slide", "added"]
    slides: list[int] = Field(default_factory=list)
    why: Optional[WHY] = None


class ScriptScene(M):
    beats: list[ScriptBeat]


class Script(M):
    schema_version: Literal[1] = 1
    section: str
    scenes: dict[str, ScriptScene]
    lexicon_suggestions: list[LexSuggestion] = Field(default_factory=list)
    notes_to_operator: list[str] = Field(default_factory=list)

    @field_validator("lexicon_suggestions", "notes_to_operator", mode="before")
    @classmethod
    def _lists(cls, v):
        return v or []
