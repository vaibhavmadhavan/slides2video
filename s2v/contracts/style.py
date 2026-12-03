"""style.yaml (operator -> all) and lexicon.yaml."""
from __future__ import annotations

import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


class M(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Video(M):
    width: int = 1280
    height: int = 720
    fps: int = 30


class Palette(M):
    background: str = "#14161B"
    text: str = "#ECECEC"
    muted: str = "#8A8F98"
    accent1: str = "#58C4DD"
    accent2: str = "#FFD866"
    accent3: str = "#83C167"
    accent4: str = "#FC6255"
    accent5: str = "#B48EF0"
    highlight: str = "accent2"

    @model_validator(mode="after")
    def _check(self):
        for k, v in self.model_dump().items():
            if k == "highlight":
                continue
            if not HEX.match(v):
                raise ValueError(f"palette.{k} must be #RRGGBB, got {v!r}")
        if not (HEX.match(self.highlight) or self.highlight in self.model_dump()):
            raise ValueError("palette.highlight must be a hex colour or another palette role")
        return self

    def resolve(self, role: str) -> str:
        d = self.model_dump()
        seen = set()
        v = role
        while v in d and v not in seen:
            seen.add(v)
            v = d[v]
        if not HEX.match(v):
            raise KeyError(f"unknown palette role {role!r}")
        return v


class Fonts(M):
    text: str = "Helvetica Neue"
    mono: str = "Menlo"


class Sizes(M):
    title: float = 44
    body: float = 34
    equation: float = 40
    label: float = 28
    caption: float = 24


class MinSizes(M):
    title: float = 36
    body: float = 28
    equation: float = 30
    label: float = 24
    caption: float = 22


class Layout(M):
    margin_x: float = 0.6
    margin_y: float = 0.4
    max_words_visible: int = 60
    max_bullets: int = 6
    wrap_chars: int = 52


class Timing(M):
    beat_pause: float = 0.25
    scene_head: float = 0.3
    scene_tail: float = 0.6


class VoiceFallback(M):
    engine: Literal["say"] = "say"
    voice: str = "Samantha"


class Voice(M):
    engine: Literal["kokoro", "say"] = "kokoro"
    lang: str = "a"
    voice: str = "af_heart"
    speed: float = 1.0
    fallback: VoiceFallback = Field(default_factory=VoiceFallback)


class Audio(M):
    loudnorm: Optional[str] = "I=-16:TP=-1.5:LRA=11"
    trim_silence_db: float = -50
    music: Optional[str] = None
    music_db: float = -22


class Planner(M):
    custom_max_fraction: float = 0.10


class Budgets(M):
    deck_tokens: int = 400_000
    scene_tokens: int = 60_000          # one direct repair call is ~20-40k (s2v drive accounting)
    max_parallel_agents: int = 3
    pause_on_usage_limit: bool = True     # s2v drive: wait for the usage limit to reset, then resume


class Local(M):
    """Local Ollama models (agentic_plan.md §10). Each is used only after it passed `s2v eval local-*`."""
    host: str = "http://127.0.0.1:11434"
    repair_model: Optional[str] = None    # first repair attempt for spec scenes (S7)
    vision_model: Optional[str] = None    # first look at contact sheets (S8)


class Style(M):
    schema_version: Literal[1] = 1
    video: Video = Field(default_factory=Video)
    palette: Palette = Field(default_factory=Palette)
    fonts: Fonts = Field(default_factory=Fonts)
    sizes: Sizes = Field(default_factory=Sizes)
    min_sizes: MinSizes = Field(default_factory=MinSizes)
    layout: Layout = Field(default_factory=Layout)
    timing: Timing = Field(default_factory=Timing)
    voice: Voice = Field(default_factory=Voice)
    audio: Audio = Field(default_factory=Audio)
    planner: Planner = Field(default_factory=Planner)
    budgets: Budgets = Field(default_factory=Budgets)
    local: Local = Field(default_factory=Local)


# ---------------------------------------------------------------- lexicon

class LexEntry(M):
    say: Optional[str] = None
    ipa: Optional[str] = None

    @model_validator(mode="after")
    def _one(self):
        if bool(self.say) == bool(self.ipa):
            raise ValueError("lexicon entry needs exactly one of say / ipa")
        return self


class Lexicon(M):
    schema_version: Literal[1] = 1
    entries: dict[str, LexEntry] = Field(default_factory=dict)

    @field_validator("entries", mode="before")
    @classmethod
    def _none(cls, v):
        return v or {}
