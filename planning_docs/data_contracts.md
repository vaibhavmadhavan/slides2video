# Data Contracts

Companion to requirements §6. Defines every file passed between stages, the IDs that link them, and the cache keys that decide what re-runs.

From M1 the source of truth moves to pydantic models in `s2v/contracts/`. `s2v schema export` writes JSON Schema to `schemas/`. This doc then shrinks to a summary that links to them.

## 1. Conventions

- UTF-8. YAML for files people edit (`style.yaml`, `plan.yaml`, `lexicon.yaml`, specs). JSON for machine-only files.
- Every file carries `schema_version` (currently 1). Readers reject versions they do not know.
- Times in seconds as floats (3 decimals). Image boxes as `[x0, y0, x1, y1]` fractions of width and height, origin top-left. Manim positions in frame units.
- Writes are atomic (write to a temp file, then rename), so an interrupted run never leaves half a file.

### IDs

| Thing | Format | Example | Notes |
|---|---|---|---|
| Deck | `^[a-z0-9-]{3,40}$`, from the file name | `pso-lecture` | workspace folder name |
| Slide | int, original 1-based number | `12` | hidden slides keep their number; numbers are never reused |
| Element (text block, shape) | `x<slide>.<n>` | `x12.3` | in source order |
| Equation | `e<slide>.<n>` | `e12.1` | |
| Table | `t<slide>.<n>` | `t12.1` | |
| Image | `i<slide>.<n>` | `i12.2` | |
| Step group / repeat group | `g<n>` / `r<n>` | `g3` | |
| Section | `sec<NN>` | `sec02` | |
| Scene | `^[a-z][a-z0-9_]{2,40}$`, unique, no order numbers | `velocity_update` | survives re-ordering |
| Beat | `<scene>.b<NN>` | `velocity_update.b03` | renumbered freely; audio is keyed by content, not ID |
| Object | slug, unique within a scene; `scene:object` across scenes | `velocity_update:eq` | |

## 2. Workspace layout

```
work/<deck>/
  input/<original file>            read-only copy
  style.yaml                       copied from config/style.yaml on `s2v init`, then operator-edited
  lexicon.yaml                     deck overrides (global list: config/lexicon.yaml)
  state.json                       stage status, gates, retries, budget
  ingest/deck.json
  ingest/coverage.md
  ingest/slides/012.png            300 dpi master (reuse, OCR, zoom)
  ingest/thumbs/012.jpg            1280 px long edge (contact sheets, vision, review)
  ingest/images/i12.2.png
  ingest/vision/012.json           fallback-reader output, flagged slides only
  digest.md
  plan.yaml
  script/sec02.yaml                scriptwriter output per section, merged into plan.yaml
  briefs/<role>__<unit>.md         generated subagent briefs
  audio/<sha12>.wav                one per beat, content-addressed
  durations.json
  specs/<scene>.yaml
  scenes/<scene>.py                custom scenes only
  lint/<scene>.json
  draft/<scene>.mp4
  contact/<scene>.png, contact_all.png
  review/claims.json, review/visual.json
  review.md
  final/<scene>.mp4
  final/video.mp4, final/timeline.json, final/chapters.txt
  metrics.csv
  .cache/manifest.json
```

## 3. Files

### 3.1 `deck.json` (S1 → S2, S6)

```jsonc
{
  "schema_version": 1,
  "source": {"path": "input/pso.pptx", "sha256": "…", "kind": "pptx", "slide_count": 32},
  "title": "Particle Swarm Optimisation",
  "slides": [{
    "idx": 12,
    "hidden": false,                       // hidden slides: listed with hidden: true, nothing else extracted
    "title": "Velocity update",
    "text": [{"id": "x12.1", "text": "…", "level": 0, "box": [0.05, 0.20, 0.95, 0.60]}],
    "notes": "…",                          // full speaker notes, raw
    "equations": [{"id": "e12.1", "latex": "…", "source": "omml|pdf_text|vision",
                   "compiles": true, "display": true, "box": […]}],
    "tables": [{"id": "t12.1", "header": true, "rows": [["…"]], "box": […]}],
    "images": [{"id": "i12.2", "path": "ingest/images/i12.2.png", "kind": "picture|chart|smartart|ole", "box": […]}],
    "png": "ingest/slides/012.png",
    "thumb": "ingest/thumbs/012.jpg",
    "flags": ["image_dominant", "low_text", "ole", "smartart", "chart", "shape_heavy", "pdf_math_glyphs"],
    "ocr": {"ran": true, "missing_words": 14},
    "route": "native|ocr_checked|vision",
    "confidence": "high|medium|low",
    "step_group": "g3",                    // or null
    "repeat_group": null,
    "stripped": ["Introduction > PSO"]     // removed header/footer strings (F9)
  }]
}
```

### 3.2 `coverage.md` (S1 → operator)

A summary line (slides, hidden, flagged, sent to vision, equations compiled), then one row per slide: `slide | route | confidence | flags | note`. Rows with `confidence: low` come first.

### 3.3 `digest.md` (S2 → planner, scriptwriter)

```
# Particle Swarm Optimisation (32 slides, 2 hidden)

## 12 Velocity update   [flags: -] [group: g3]
- first top-level bullet, truncated to 20 words
- second …
- third …
eq e12.1: v_{i,t+1} = \alpha v_{i,t} + …
notes: first 40 words of the notes…
```

- Code only: first 3 top-level bullets, each cut to 20 words; equations cut at 120 chars with the ID kept; notes cut to 40 words. No summarising.
- Budget: ≤ 150 tokens per slide (estimate = chars / 4). `s2v digest` reports any slide over budget.
- Vision-read content is marked `(vision)`.

### 3.4 `style.yaml` (operator → all)

```yaml
schema_version: 1
video: {width: 1280, height: 720, fps: 30}        # final 720p30; drafts always -ql (480p15)
palette:
  background: "#14161B"
  text: "#ECECEC"
  muted: "#8A8F98"
  accent1: "#58C4DD"
  accent2: "#FFD866"
  accent3: "#83C167"
  accent4: "#FC6255"
  accent5: "#B48EF0"
  highlight: accent2
fonts: {text: "Helvetica Neue", mono: "Menlo"}
sizes: {title: 44, body: 34, equation: 40, label: 28, caption: 24}
min_sizes: {title: 36, body: 28, equation: 30, label: 24, caption: 22}
layout: {margin_x: 0.6, margin_y: 0.4, max_words_visible: 60, max_bullets: 6, wrap_chars: 52}
timing: {beat_pause: 0.25, scene_head: 0.3, scene_tail: 0.6}
voice:
  engine: kokoro
  lang: a                 # a = American, b = British
  voice: af_heart         # choose in M1
  speed: 1.0
  fallback: {engine: say, voice: Samantha}
audio: {loudnorm: "I=-16:TP=-1.5:LRA=11", trim_silence_db: -50, music: null}
planner: {custom_max_fraction: 0.10}
budgets: {deck_tokens: 400000, scene_tokens: 15000, max_parallel_agents: 3}
```

### 3.5 `plan.yaml` (S3 writes, operator edits, S4 fills beats)

```yaml
schema_version: 1
deck: pso-lecture
approved: null            # set by `s2v approve gate1`: {at: <ISO time>, plan_hash: <sha>}
sections:
  - {id: sec02, title: "How a particle moves", scenes: [velocity_update, position_update]}
scenes:
  - id: velocity_update
    section: sec02
    slides: [12, 13]
    type: equation_derivation
    goal: "See how each velocity term pulls the particle."
    diagram: redraw                    # reuse | redraw | none
    custom: false
    continuity: {uses: [{scene: pso_overview, object: eq}]}
    camera: [{move: WIDE}, {move: PUSH IN, target_hint: "social term"}]   # hints; the spec assigns beats
    notes_for_writer: "Stress that the random factors change every step."  # optional, ≤ 30 words
    fallback: null                     # pipeline sets slide_image after the retry ladder
    beats:                             # filled by S4 via script/<section>.yaml
      - id: velocity_update.b00
        text: "Each particle updates its velocity using four ingredients."
        source: slide                  # slide | added
        slides: [12]
        why: null                      # added only: bridge | intuition | example | restatement
skipped:
  - {slide: 31, reason: "Reading list"}
lexicon_suggestions: []                # from S4; the operator merges them into lexicon.yaml
```

**Gate 1 hash** covers everything except `approved`, `beats` and `lexicon_suggestions`. Editing beats after approval does not revoke it; changing scenes, slides, types or order does, and `s2v` asks for re-approval.

### 3.6 `script/<section>.yaml` (S4 → `s2v merge-script` → `plan.yaml`)

```yaml
schema_version: 1
section: sec02
scenes:
  velocity_update:
    beats: [ {text, source, slides, why}, … ]   # ids assigned on merge
lexicon_suggestions: [{word: "argmax", say: "arg max"}]
notes_to_operator: []                           # e.g. "slide 13 seems to contradict slide 12"
```

Scriptwriters write one file per section so parallel subagents never edit the same file.

### 3.7 `lexicon.yaml`

```yaml
schema_version: 1
entries:
  PSO: {say: "P S O"}
  ReLU: {say: "ray loo"}
  argmax: {say: "arg max"}
  Kokoro: {ipa: "kˈOkəɹO"}
```

Whole-word, case-sensitive replacement before synthesis. `say` is a respelling; `ipa` uses Kokoro's phoneme syntax (emitted as `[word](/ipa/)`). Deck entries override global ones. Details in `narration_guide.md` §7.

### 3.8 `durations.json` (S5 → S6, S7, S9)

```json
{
  "schema_version": 1,
  "voice": {"engine": "kokoro", "voice": "af_heart", "speed": 1.0, "model": "kokoro-v1.0"},
  "beats": {
    "velocity_update.b00": {"audio": "audio/3fa9c2e1b7d0.wav", "seconds": 3.412,
                            "spoken": "Each particle updates its velocity using four ingredients.",
                            "engine": "kokoro"}
  }
}
```

`seconds` is measured after leading and trailing silence is trimmed and excludes `beat_pause`. The audio hash is `sha256(spoken text after lexicon + voice block + model version)[:12]`.

### 3.9 `specs/<scene>.yaml` (S6 → S7)

Envelope: `scene_catalogue.md` §4. Type fields: §5.

### 3.10 `lint/<scene>.json` (S7 → S6 repair, S8)

```json
{
  "schema_version": 1, "scene": "velocity_update", "spec_hash": "…", "passed": false,
  "issues": [{"rule": "L2", "severity": "error", "beat": "velocity_update.b03",
              "objects": ["eq", "label_social"], "detail": "overlap 12% of label_social",
              "autofix": "tried reflow"}],
  "timing": [{"beat": "velocity_update.b03", "needed": 4.1, "available": 3.4}]
}
```

### 3.11 `timeline.json` (S7 drafts, S9 final)

```json
{
  "schema_version": 1, "fps": 30,
  "scenes": [{"id": "velocity_update", "start": 182.4, "end": 214.9, "slides": [12, 13], "fallback": false,
              "beats": [{"id": "velocity_update.b00", "audio_start": 182.7, "audio_end": 186.112,
                         "visual_start": 182.7}]}]
}
```

Drives audio placement, `chapters.txt`, and the sync test (`evaluation.md` §4).

### 3.12 `review/claims.json`, `review/visual.json` (S8 reviewer → `review.md`)

```json
{"schema_version": 1, "items": [{"beat": "velocity_update.b04", "verdict": "ok|soften|wrong|unsupported",
  "rewrite": null, "note": "…", "escalate": false}]}
```
```json
{"schema_version": 1, "items": [{"scene": "swarm_demo", "beat": "swarm_demo.b02",
  "kind": "ok|legibility|overlap|wrong_content|confusing", "note": "…"}]}
```

### 3.13 `review.md` (S8 → operator at Gate 2)

```
# Review: <deck>
Summary: 14 added beats (2 need a decision), 3 maths checks failed or not expressible, 1 fallback, 0 lint errors.

## Decisions needed        wrong / unsupported claims, failed maths, visual issues
## Added claims            beat | text | slides | verdict | note
## Maths checks            scene | check | result (pass | fail | not_expressible)
## Vision-read equations   slide crop and rendered LaTeX, side by side (image paths)
## Illustrative visuals    plots marked illustrative
## Fallbacks               scene | reason | attempts
## Visual review           custom and flagged scenes
```

### 3.14 `chapters.txt` (S9)

One line per scene, YouTube format, first line at `00:00`:
```
00:00 Particle Swarm Optimisation (slide 1)
03:02 Velocity update (slides 12-13)
```

### 3.15 `metrics.csv` (all stages)

| Column | Type | Notes |
|---|---|---|
| `run_id` | str | one per `s2v` invocation |
| `deck` | str | |
| `stage` | S1..S9 | |
| `unit` | str | slide, section, scene or deck id |
| `role` | str | `code` or a role name from `roles.md` |
| `model`, `effort` | str | empty for code |
| `tokens_in`, `tokens_out`, `tokens_total` | int | in/out may be empty if only a total is available (`roles.md` §5) |
| `usage_pct_delta` | float | change in the Pro usage meter, where recorded |
| `retries` | int | at this tier |
| `tier` | str | haiku, sonnet, opus |
| `outcome` | str | ok, cached, retry, escalated, fallback, failed |
| `started_at` | ISO time | |
| `seconds` | float | wall-clock |
| `peak_rss_mb` | int | process tree peak |
| `notes` | str | |

### 3.16 `state.json` (`s2v`)

```json
{
  "schema_version": 1, "deck": "pso-lecture",
  "stages": {"S1": {"status": "done", "key": "…", "at": "…"}},
  "gates": {"gate1": {"approved": true, "plan_hash": "…", "at": "…"}, "gate2": {"approved": false}},
  "units": {"specs/velocity_update": {"status": "retrying", "tier": "sonnet", "attempt": 2,
                                      "last_error": "lint/velocity_update.json"}},
  "budget": {"deck_tokens_used": 183400, "scene_tokens": {"velocity_update": 6200}}
}
```

Only `s2v` writes this file. The orchestrator reads it through `s2v status` and `s2v next`.

## 4. Cache keys and invalidation

A unit's key is the sha256 of the canonical JSON of its inputs plus the stage's code version. `.cache/manifest.json` maps unit → key → output paths. A unit is stale when its key changes. `s2v status` lists stale units and `s2v run` re-runs only those.

| Stage | Unit | Key inputs | Notes |
|---|---|---|---|
| S1 ingest | deck | source sha256, ingest version, ingest config | vision results cached per slide: PNG sha + brief version + model |
| S2 digest | slide entry | that slide's `deck.json` entry, digest version | |
| S3 plan | deck | digest hash, planner card version, planner brief version, `style.planner` | **never re-runs automatically**: a stale plan stops at Gate 1 and the operator chooses to re-plan or keep (`s2v approve gate1 --keep`) |
| S4 script | section | its scenes minus beats, its slides' digest and notes, narration guide version, brief version | existing beats are kept if the scene's beat-free hash is unchanged (protects operator edits) |
| S5 voice | beat | spoken text after lexicon, `style.voice`, Kokoro version | content-addressed, so renumbering beats costs nothing |
| S6 specs | scene | scene plan entry **with beat ids and count but not beat text**, its slides' `deck.json` entries, catalogue major.minor, `style.layout` and `style.sizes`, continuity source object ids | durations and beat wording are excluded on purpose: voice or wording changes cost no spec tokens unless S7 timing lint then fails |
| S7 lint + draft | scene | spec hash, its beats' durations, template major.minor, style, Manim version | |
| S8 review | deck (claims), scene (visual) | added beats and their slides' text; contact sheet hashes | |
| S9 final | scene clip, then deck | as S7 at final quality; assembly adds all clip and audio hashes, `style.timing`, `style.audio` | |

### What an edit re-runs

| Change | Re-runs | Claude tokens |
|---|---|---|
| Notes of slide 12 | digest entry 12 → plan stale (operator keeps it) → S4 for its section → changed beats' audio → renders of affected scenes | one scriptwriter call (target N3 ≤ 15k) |
| One beat's wording in `plan.yaml` | that beat's audio, that scene's draft and final render | 0 unless the beat no longer fits |
| Voice or speed | all audio, all renders (local) | 0 unless timing lint fails |
| Palette or fonts | all renders | 0 |
| A scene's type or slides | that scene from S4 onwards | scriptwriter for its section + spec writer for the scene |
| Template patch / minor | nothing / renders of that type | 0 |

## 5. Additions relative to requirements §6

New files: `script/<section>.yaml`, `lexicon.yaml` (named in F19 but not listed), `timeline.json`, `review/*.json`, `state.json`, `briefs/`, `ingest/vision/`. New `metrics.csv` columns beyond the requirement: `run_id`, `deck`, `unit`, `effort`, `tokens_total`, `usage_pct_delta`, `tier`, `started_at`, `seconds`, `peak_rss_mb`, `notes`.
