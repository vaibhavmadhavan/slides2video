"""Constants shared across stages: versions, paths and catalogue defaults.

The numbers mirror `planning_docs/scene_catalogue.md`. When the catalogue changes,
change them here and bump the matching version so the cache invalidates.
"""
from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "config"
DOCS_DIR = REPO_ROOT / "planning_docs"
SCHEMAS_DIR = REPO_ROOT / "schemas"
WORK_ROOT = Path(os.environ.get("S2V_WORK", REPO_ROOT / "work"))

# MacTeX/BasicTeX put latex in /Library/TeX/texbin, which only new login shells have on PATH.
# Manim calls `latex` and `dvisvgm` by name, so make them findable for this process and its children.
_TEXBIN = "/Library/TeX/texbin"
if os.path.isdir(_TEXBIN) and _TEXBIN not in os.environ.get("PATH", "").split(os.pathsep):
    os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + _TEXBIN

SCHEMA_VERSION = 1

# Code versions. They are part of cache keys (data_contracts.md §4).
INGEST_VERSION = "1.0.0"
DIGEST_VERSION = "1.0.0"
SCRIPT_CHECK_VERSION = "1.0.0"
VOICE_VERSION = "1.0.0"
SPEC_PREFILL_VERSION = "1.0.4"
TEMPLATE_VERSION = "1.0.4"          # scene_catalogue.md §8: semver
CATALOGUE_VERSION = "1.0"           # major.minor, catalogue 0.1 -> 1.0 at M3
NARRATION_GUIDE_VERSION = "1.0"
ASSEMBLY_VERSION = "1.0.0"
BRIEF_VERSIONS = {
    "planner": "1", "planner_revision": "1", "scriptwriter": "1", "specwriter": "1",
    "repair": "1", "coder": "1", "reviewer_claims": "1", "reviewer_visual": "1",
    "reviewer_escalate": "1", "reader": "1",
}


def major_minor(v: str) -> str:
    return ".".join(v.split(".")[:2])


# Narration (narration_guide.md §1). Measured in M1; update both here and the guide.
WPM_ESTIMATE = 195   # Kokoro af_heart at speed 1.0: ~190 wpm on the test deck, 199 wpm on 210 real beats
BEAT_WORDS_MIN, BEAT_WORDS_WARN, BEAT_WORDS_MAX = 6, 22, 30
SCENE_BEATS_MIN, SCENE_BEATS_MAX = 3, 12
SCENE_SECONDS_MIN, SCENE_SECONDS_MAX = 20, 90
ADDED_MAX_SCENE, ADDED_MAX_DECK = 0.30, 0.15
INTRO_TYPES = {"title", "section_card"}  # short scenes: 1-3 beats, no length rule

# Digest (data_contracts.md §3.3)
DIGEST_BULLETS, DIGEST_BULLET_WORDS = 3, 20
DIGEST_EQ_CHARS, DIGEST_NOTES_WORDS = 120, 40
DIGEST_SLIDE_TOKENS = 150

# Ingest thresholds (F7, F8)
FLAG_IMAGE_DOMINANT = 0.45      # image area / slide area
FLAG_LOW_TEXT_WORDS = 8
FLAG_SHAPE_HEAVY = 15
OCR_MISSING_WORDS = 8           # escalate to vision at or above this many missing words
SLIDE_DPI = 300
THUMB_LONG_EDGE = 1280
# One reader call per deck (status.md §3, option B): each Claude call carries a fixed overhead, so fewer,
# bigger calls are cheaper. A very large deck still splits so one call's context stays readable.
READER_BATCH = 25

# Batching for the writing roles (option B). Sections are grouped, in order, into as few calls as fit under
# these estimates of brief input tokens; a deck that does not fit in one call splits into halves, thirds, …
SCRIPT_BATCH_TOKENS = 14_000
SPEC_BATCH_TOKENS = 18_000

# ---------------------------------------------------------------- catalogue

SCENE_TYPES = [
    "title", "section_card", "bullet_build", "image_reveal", "equation_derivation",
    "stepper", "table_build", "plot", "diagram", "comparison", "custom",
]
PIPELINE_TYPES = ["fallback_slide"]
CODE_SPEC_TYPES = {"title", "section_card", "bullet_build", "image_reveal"}
MODEL_SPEC_TYPES = {"equation_derivation", "stepper", "table_build", "plot", "diagram", "comparison"}
REDRAW_TYPES = {"plot", "diagram", "custom"}

CAMERA_MOVES = {
    # move: (default run_time, target requirement: "required" | "optional" | "none")
    "WIDE": (1.5, "none"),
    "CLOSE-UP": (0.0, "required"),
    "PUSH IN": (2.0, "required"),
    "PULL BACK": (2.0, "optional"),
    "PAN": (1.5, "required"),
    "CUT": (0.0, "optional"),
}
FRAME_W, FRAME_H = 14.222, 8.0
MIN_FRAME_WIDTH = 5.0
MAX_IMAGE_ZOOM = 2.5
CLOSEUP_PADDING = 1.5

ANCHORS = {
    "title": (-6.51, 2.75, 6.51, 3.6),
    "body": (-6.51, -2.8, 6.51, 2.55),
    "left": (-6.51, -2.8, -0.15, 2.55),
    "right": (0.15, -2.8, 6.51, 2.55),
    "caption": (-6.51, -3.6, 6.51, -2.95),
    "full": (-6.51, -3.6, 6.51, 3.6),
}

OBJECT_KINDS = ["text", "bullets", "tex", "image", "table", "axes", "graph", "points",
                "tracker", "node", "edge", "code", "shape", "group"]
PALETTE_ROLES = ["text", "muted", "accent1", "accent2", "accent3", "accent4", "accent5", "highlight",
                 "background"]
SIZE_ROLES = ["title", "body", "equation", "label", "caption"]

# verb: (default run_time, min run_time). `write` default depends on characters.
VERBS = {
    "write": (None, 0.5), "fade_in": (0.8, 0.3), "fade_out": (0.6, 0.3), "highlight": (0.8, 0.4),
    "unhighlight": (0.4, 0.2), "indicate": (1.0, 0.5), "transform": (1.5, 0.7), "move": (1.0, 0.4),
    "zoom_image": (1.5, 0.8), "reveal": (0.6, 0.3), "step": (1.2, 0.6), "plot": (2.0, 0.8),
    "connect": (0.8, 0.4), "set_value": (1.0, 0.4), "clear": (0.6, 0.3), "hold": (0.0, 0.0),
}

TYPE_VERBS = {
    "title": {"write", "fade_in", "fade_out", "hold", "indicate"},
    "section_card": {"write", "fade_in", "fade_out", "clear", "hold"},
    "bullet_build": {"write", "reveal", "highlight", "unhighlight", "indicate", "fade_out", "clear", "hold", "fade_in"},
    "image_reveal": {"fade_in", "zoom_image", "highlight", "unhighlight", "indicate", "move", "hold", "write", "fade_out"},
    "equation_derivation": {"write", "transform", "highlight", "unhighlight", "indicate", "fade_in", "fade_out", "move", "hold", "clear"},
    "stepper": {"write", "fade_in", "step", "highlight", "unhighlight", "indicate", "hold", "fade_out", "clear"},
    "table_build": {"write", "fade_in", "reveal", "highlight", "unhighlight", "indicate", "hold", "fade_out"},
    "plot": {"write", "plot", "fade_in", "set_value", "highlight", "unhighlight", "indicate", "move", "hold", "fade_out", "clear"},
    "diagram": {"fade_in", "write", "connect", "highlight", "unhighlight", "indicate", "move", "transform", "hold", "fade_out", "clear"},
    "comparison": {"write", "reveal", "highlight", "unhighlight", "connect", "indicate", "hold", "fade_in", "fade_out"},
    "custom": set(VERBS),
    "fallback_slide": {"fade_in", "write", "highlight", "unhighlight", "hold"},
}

LIMITS = {
    "bullets_per_page": 6, "words_visible": 60, "bullet_pages_warn": 2,
    "image_zooms": 4, "region_min_width": 0.05,
    "eq_lines": 6, "eq_visible": 4,
    "stepper_code_lines": 14, "stepper_steps": 12, "stepper_vars": 8,
    "table_rows": 6, "table_cols": 5, "table_cell_words": 6,
    "plot_graphs": 4, "plot_points": 200,
    "diagram_nodes": 12, "diagram_edges": 20, "diagram_label_words": 4,
    "comparison_items": 5,
    "custom_brief_words": 80, "custom_lines": 150,
    "title_chars": 70,
}

# Lint (scene_catalogue.md §6)
LINT_FRAME_TOL = 0.05
LINT_OVERLAP_FRACTION = 0.03
LINT_IDLE_SECONDS = 8.0
LINT_MIN_GROUP_SCALE = 0.85
LINT_FAST_CAMERA = 0.5

# Retry ladders (roles.md §1). "Haiku x2" = one call at that tier whose two self-validation
# fixes are the two retries (roles.md: "Those fixes are the two retries at that tier").
LADDERS = {
    "mechanical": ["haiku", "sonnet", "opus"],
    "judgement": ["sonnet", "opus"],
}
TIERS = ["haiku", "sonnet", "opus"]

# Token accounting for direct `claude -p` calls (s2v drive). The CLI reports usage summed over every turn of
# a call; cache reads repeat the whole context each turn and cost about a tenth of fresh input, so the
# budget counts them at that weight: tokens = input + cache_write + output + cache_read * CACHE_READ_WEIGHT.
CACHE_READ_WEIGHT = 0.1

# Local models (agentic_plan.md §10). A role switches on only when its model passed the fixed evaluation
# set with at least this first-try success rate on at least LOCAL_EVAL_TASKS tasks.
LOCAL_EVAL_PASS = 0.70
LOCAL_EVAL_TASKS = 10
LOCAL_EVAL_RESULTS = CONFIG_DIR / "local_eval.json"
LOCAL_EVAL_DIR = REPO_ROOT / "tests" / "local_eval"

# Token estimates per slide for gate summaries (agentic_plan.md §7 midpoints, 60-slide full deck).
TOKENS_PER_SLIDE_ESTIMATE = 4500
SECONDS_PER_SLIDE_ESTIMATE = 40
