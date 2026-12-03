"""Pydantic models for every file passed between stages (data_contracts.md).

`s2v schema export` writes JSON Schema for each to `schemas/`.
"""
from __future__ import annotations

import json
from pathlib import Path

from .deck import Deck, Equation, Image, Slide, Source, Table, TextBlock, VisionSlide
from .plan import Beat, Plan, Scene, Script, ScriptBeat
from .runtime import (BeatAudio, ClaimItem, Claims, Durations, LintIssue, LintReport, State, Timeline,
                      TimelineBeat, TimelineScene, Visual, VisualItem)
from .spec import spec_schema
from .style import Lexicon, Style

MODELS = {
    "deck": Deck, "vision": VisionSlide, "style": Style, "lexicon": Lexicon, "plan": Plan,
    "script": Script, "durations": Durations, "lint": LintReport, "timeline": Timeline,
    "claims": Claims, "visual": Visual, "state": State,
}


def export_schemas(out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, model in MODELS.items():
        p = out_dir / f"{name}.schema.json"
        p.write_text(json.dumps(model.model_json_schema(), indent=2) + "\n")
        paths.append(p)
    p = out_dir / "spec.schema.json"
    p.write_text(json.dumps(spec_schema(), indent=2) + "\n")
    paths.append(p)
    return paths


__all__ = [n for n in dir() if not n.startswith("_")]
