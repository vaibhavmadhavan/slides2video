"""Machine files: durations.json, lint/<scene>.json, timeline.json, review/*.json, state.json."""
from __future__ import annotations

from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- durations.json

class VoiceInfo(M):
    engine: str
    voice: str
    speed: float
    model: str


class BeatAudio(M):
    audio: str
    seconds: float
    spoken: str
    engine: str


class Durations(M):
    schema_version: Literal[1] = 1
    voice: VoiceInfo
    beats: dict[str, BeatAudio] = Field(default_factory=dict)


# ---------------------------------------------------------------- lint/<scene>.json

class LintIssue(M):
    rule: str
    severity: Literal["error", "warning"]
    beat: Optional[str] = None
    objects: list[str] = Field(default_factory=list)
    detail: str = ""
    autofix: Optional[str] = None


class TimingEntry(M):
    beat: str
    needed: float
    available: float


class LintReport(M):
    schema_version: Literal[1] = 1
    scene: str
    spec_hash: str
    passed: bool
    issues: list[LintIssue] = Field(default_factory=list)
    timing: list[TimingEntry] = Field(default_factory=list)


# ---------------------------------------------------------------- timeline.json

class TimelineBeat(M):
    id: str
    audio_start: float
    audio_end: float
    visual_start: Optional[float] = None


class TimelineScene(M):
    id: str
    start: float
    end: float
    slides: list[int]
    fallback: bool = False
    title: str = ""
    beats: list[TimelineBeat] = Field(default_factory=list)


class Timeline(M):
    schema_version: Literal[1] = 1
    fps: int
    scenes: list[TimelineScene] = Field(default_factory=list)


# ---------------------------------------------------------------- review

class ClaimItem(M):
    beat: str
    verdict: Literal["ok", "soften", "wrong", "unsupported"]
    rewrite: Optional[str] = None
    note: str = ""
    escalate: bool = False


class Claims(M):
    schema_version: Literal[1] = 1
    items: list[ClaimItem] = Field(default_factory=list)


class VisualItem(M):
    scene: str
    beat: Optional[str] = None
    kind: Literal["ok", "legibility", "overlap", "wrong_content", "confusing"]
    note: str = ""


class Visual(M):
    schema_version: Literal[1] = 1
    items: list[VisualItem] = Field(default_factory=list)


# ---------------------------------------------------------------- state.json

class StageState(M):
    status: Literal["pending", "running", "done", "failed", "stale"] = "pending"
    key: Optional[str] = None
    at: Optional[str] = None


class Gate(M):
    approved: bool = False
    plan_hash: Optional[str] = None
    review_hash: Optional[str] = None
    at: Optional[str] = None
    kept_stale: bool = False


class Unit(M):
    status: Literal["pending", "spawned", "ok", "failed", "retrying", "escalated", "fallback", "needs_operator"] = "pending"
    tier: Optional[str] = None
    attempt: int = 0
    ladder: Optional[str] = None
    last_error: Optional[str] = None
    brief: Optional[str] = None
    brief_hash: Optional[str] = None
    tokens: int = 0
    note: Optional[str] = None
    spawned_at: Optional[float] = None      # epoch seconds; outputs older than this are not this attempt's


class Budget(M):
    deck_tokens_used: int = 0
    scene_tokens: dict[str, int] = Field(default_factory=dict)


class State(M):
    schema_version: Literal[1] = 1
    deck: str
    stages: dict[str, StageState] = Field(default_factory=dict)
    gates: dict[str, Gate] = Field(default_factory=lambda: {"gate1": Gate(), "gate2": Gate()})
    units: dict[str, Unit] = Field(default_factory=dict)
    budget: Budget = Field(default_factory=Budget)
    notes_to_operator: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)
