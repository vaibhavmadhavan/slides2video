# Requirements: Slides → Narrated Manim Explainer Video (`s2v`)
 
Companion to `agentic_plan.md`. "Must" items are required for v1; "Should" items are wanted but can slip; "Could" items are v2.
 
## 1. Scope
 
**In scope (v1):** PPTX and PDF lecture decks in English; one narrated MP4 per deck; local computer voice; Claude Pro via Claude Code; macOS on Apple silicon.
 
**Out of scope (v1):** primer or prerequisite scenes; voice cloning; recorded human narration; background music generation; languages other than English; Google Slides / Keynote native files (exports to PPTX/PDF are accepted but untested); web UI.
 
## 2. Users and use
 
- **Student:** uploads a deck, approves the plan, watches the video before studying the slides.
- **Operator (you):** runs the pipeline in Claude Code, approves gates, edits plan or script files.
## 3. Functional requirements
 
### Ingestion
| ID | Requirement | Priority |
|---|---|---|
| F1 | Accept `.pptx` and `.pdf`; reject other formats with a clear message | Must |
| F2 | Skip hidden PPTX slides | Must |
| F3 | Extract per slide: title, body text, tables, speaker notes, images | Must |
| F4 | Convert native PowerPoint equations (OMML) to LaTeX via pandoc | Must |
| F5 | Normalise LaTeX (Unicode symbol map, tidy bold-letter runs) and compile-check every equation | Must |
| F6 | Render every slide to PNG (LibreOffice for PPTX) | Must |
| F7 | Compute risk flags (image-dominant, low text, OLE/SmartArt/chart, shape-heavy, PDF math glyphs) | Must |
| F8 | OCR-gate escalation: send a slide to Claude vision only if flags and Tesseract both indicate missing content | Must |
| F9 | Strip repeated PDF headers/footers (e.g. Beamer navigation) by rule | Must |
| F10 | Detect step-by-step runs and repeated-title runs by text diff | Must |
| F11 | Write `deck.json` and `coverage.md` (route and confidence per slide) | Must |
 
### Planning and script
| ID | Requirement | Priority |
|---|---|---|
| F12 | Build `digest.md` at ≤ ~150 tokens per slide | Must |
| F13 | Planner outputs `plan.yaml` using only catalogue scene types; `custom` ≤ ~10% of scenes unless overridden | Must |
| F14 | Stop at Gate 1 until the operator approves `plan.yaml` | Must |
| F15 | Narration split into beats; each tagged `source: slide` or `source: added` | Must |
| F16 | Reuse speaker notes where present | Must |
| F17 | No prerequisite teaching; explanations limited to what the slides contain plus short bridges | Must |
 
### Voice and timing
| ID | Requirement | Priority |
|---|---|---|
| F18 | Synthesize each beat with Kokoro; configurable voice and speed | Must |
| F19 | Pronunciation overrides from `lexicon.yaml` | Should |
| F20 | Record exact beat durations; fixed inter-beat pause | Must |
| F21 | Fallback voice: macOS `say` | Should |
 
### Scenes and rendering
| ID | Requirement | Priority |
|---|---|---|
| F22 | Scene specs in YAML, validated against a JSON schema | Must |
| F23 | Templates: title, section card, bullet build, image reveal/zoom, equation derivation, stepper, table build, plot, comparison | Must (first five), Should (rest) |
| F24 | Templates fit animation run times to beat durations; pad with `wait()`, never stretch audio | Must |
| F25 | Layout lint from mobject bounding boxes (overlap, off-frame, min text height) before render | Must |
| F26 | Camera vocabulary: WIDE, CLOSE-UP, PUSH IN, PULL BACK, PAN, CUT | Should |
| F27 | Custom scenes as Manim classes using `helpers.py`; same lint rules | Must |
| F28 | Scene that fails after escalation falls back to slide image + narration | Must |
| F29 | Draft at 480p15; final at 720p30 (1080p available in `style.yaml`) | Must |
| F30 | Contact sheet (4-6 frames) per scene | Must |
 
### Review and output
| ID | Requirement | Priority |
|---|---|---|
| F31 | Batched review of all `added` beats against slide text | Must |
| F32 | SymPy check of derivation steps where expressible; NumPy check of stepper values | Should |
| F33 | Vision review only for custom scenes and lint failures | Must |
| F34 | Stop at Gate 2 with combined contact sheet before final render | Must |
| F35 | Assemble MP4 with audio placed per beat and padded automatically | Must |
| F36 | Output `chapters.txt` (scene → slide numbers) and `review.md` (added claims, unverified items, fallbacks) | Must |
| F37 | Optional music bed ducked under voice | Could |
 
### Orchestration
| ID | Requirement | Priority |
|---|---|---|
| F38 | `s2v` CLI with one subcommand per stage and `s2v run --until <gate>` | Must |
| F39 | Content-hash cache; re-run only stale stages | Must |
| F40 | Claude roles run as Claude Code subagents with model per role (and effort where supported) | Must |
| F41 | Per-scene and per-deck token budgets; stop and report on overrun | Must |
| F42 | Retry policy: 2 retries per tier, then escalate one tier, then fallback | Must |
| F43 | Log tokens and outcome per stage to `metrics.csv` | Must |
| F44 | Optional Ollama hooks for spec repair and first-pass visual check | Could |
 
## 4. Non-functional requirements
 
| ID | Requirement | Target |
|---|---|---|
| N1 | Claude tokens per 60-slide PPTX deck (full content) | ≤ 400k; goal ≤ 250k after tuning |
| N2 | Claude tokens per 30-slide PPTX deck | ≤ 200k |
| N3 | Re-run after editing one slide | ≤ 15k tokens |
| N4 | Wall-clock for 60 slides on M5 (excluding gates) | ≤ 90 min draft, ≤ 3 h final (to be measured) |
| N5 | Peak memory | ≤ 24 GB (leaves headroom on 32 GB) |
| N6 | Pipeline completes even if scenes fail (fallbacks) | always |
| N7 | Every added claim visible to the operator | 100% listed in `review.md` |
| N8 | Equation compile rate after normalisation (PPTX) | 100% (measured: 1,252/1,252) |
| N9 | Unflagged slides silently missing content | ≤ 2% (measured: 1/96) |
| N10 | Works offline except Claude calls | yes |
 
## 5. Environment
 
### Hardware
MacBook with Apple M5, 32 GB unified memory, ~20 GB free disk.
 
### Software
| Component | Purpose | Notes |
|---|---|---|
| macOS (current) | host | |
| Claude Code, signed in with Claude Pro | orchestration and Claude roles | Pro has no API access; usage shared with claude.ai |
| Python 3.11-3.12 | runtime | separate venv; Kokoro/Manim wheels may lag the newest Python |
| Homebrew | system packages | |
| `ffmpeg`, `cairo`, `pango`, `pkg-config` | Manim deps, audio/video | `brew install` |
| LaTeX: BasicTeX + `standalone preview doublestroke relsize fundus-calligra wasysym physics dvisvgm rsfs wasy cm-super jknapltx` | MathTex | or full MacTeX if packages keep missing |
| `manim` (Community Edition), pinned | rendering | genmanim pinned 0.21.0; pin whatever M0 validates |
| LibreOffice | PPTX → PDF render | `brew install --cask libreoffice` |
| Tesseract | OCR gate | `brew install tesseract` |
| pandoc | OMML → LaTeX | `brew install pandoc` |
| `espeak-ng` | Kokoro phonemizer fallback | `brew install espeak-ng` |
| Python packages | `python-pptx`, `pymupdf`, `lxml`, `kokoro`, `soundfile`, `numpy`, `sympy`, `pydantic`, `pyyaml`, `jsonschema`, `pillow` | pinned in `requirements.txt` |
| Ollama (optional) | v2 local stages | one model loaded at a time |
 
## 6. Data contracts

Key fields only. Full definitions, IDs, extra files and cache keys: `data_contracts.md`.
 
| File | Producer | Consumer | Key fields |
|---|---|---|---|
| `deck.json` | S1 | S2, S6 | slides[]: idx, title, text, notes, equations[], images[], flags[], step_group, route, confidence |
| `coverage.md` | S1 | operator | per-slide route and confidence |
| `digest.md` | S2 | planner | ≤150 tokens/slide |
| `style.yaml` | operator | all | palette, fonts, sizes, safe margins, pause length, voice |
| `plan.yaml` | S3, S4 | S5-S9 | scenes[]: id, slides, type, goal, diagram, custom, continuity, camera, beats[] |
| `durations.json` | S5 | S6, S7, S9 | beat_id → seconds |
| `specs/<scene>.yaml` | S6 | S7 | see agentic_plan.md §6 |
| `lint/<scene>.json` | S7 | S6, S8 | issues[] with type and object ids |
| `review.md` | S8 | operator | added claims, verdicts, unverified, fallbacks |
| `metrics.csv` | all | operator | stage, role, model, tokens_in, tokens_out, retries, outcome |
 
## 7. Acceptance criteria (v1 done)
 
1. PSO deck (30 slides) and Ch7 PDF (20 pages) each produce a complete 720p MP4 with narration.
2. Audio and visuals stay in sync: every beat's visual change starts within 0.2 s of its audio.
3. Zero lint errors in final renders; zero crashed scenes (fallbacks allowed, listed in `review.md`).
4. Measured Claude tokens recorded in `metrics.csv` and within N1/N2.
5. Every `added` beat appears in `review.md` with a verdict.
6. Editing one slide's notes and re-running stays within N3.
## 8. Risks and constraints
 
| Risk | Mitigation |
|---|---|
| Token estimates are unmeasured | M1 pilot measures per stage before scaling |
| Pro usage limits (5-hour session + weekly) | gates double as stopping points; cache makes resumes free |
| Templates too rigid for some slides | `custom` escape hatch; slide-image fallback |
| PDF equations read incorrectly by vision | compile check + side-by-side in `review.md` for every vision-read equation |
| Kokoro mispronounces jargon | `lexicon.yaml` overrides |
| Test decks come from one course family | add Google Slides / Keynote exports before calling v1 general |
| Lecture slides are university material | personal study use; get permission before sharing videos |
| genmanim has no licence | borrow ideas only, write own code |
 