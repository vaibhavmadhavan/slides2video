# Agentic Plan: Slides → Narrated Manim Explainer Video

Version 2 (post-audit). Supersedes the multi-agent table in the earlier spreadsheet.

## 1. Goal

Turn a lecture deck (PPTX or PDF) into a narrated, 3Blue1Brown-style Manim video that helps a student understand the slides before working through them.

- Faithful to the deck. No primer scenes, and nothing beyond simple bridging explanation.
- Computer voice (local TTS), synced at sentence level.
- Runs on a MacBook (M5, 32 GB) with Claude Pro as the only paid service.
- Optimised for two things at once: **output quality** and **Claude tokens per deck**.

## 2. Design principles (what changed after the audit)

1. **Code first, model last.** Anything a script can do or verify, a script does. Claude is used only for judgement: planning, narration, specs that templates can't fill, and reviewing what checks flag.
2. **LLMs write specs, not Manim code.** Scenes are described in a small declarative format (Scene Spec, §6) and rendered by tested templates. Free-form Manim code is the exception (custom scenes only). This is the single biggest saving in tokens and failures.
3. **Audio before animation.** Narration is synthesized per beat first. Durations are known before any scene is built, so templates schedule animations to fit and visuals cannot drift from audio.
4. **Deterministic checks before vision.** Layout is checked from Manim object geometry (zero tokens). Vision review sees only scenes that fail or are custom.
5. **Compact handoffs.** Every stage reads a small, structured file, never the raw deck or the conversation. Subagents start cold, so their brief is a file, not chat history.
6. **Cache everything by content hash.** Editing one slide re-runs only the scenes and audio that depend on it.
7. **Fewer agents.** Five Claude roles, not eleven. Local LLMs (Ollama) are optional in v1.

## 3. Runtime model (important)

Claude Pro does not include API access. The pipeline therefore runs **inside Claude Code on the Mac** (included with Pro, usage shared with claude.ai):

- A Python CLI, `s2v`, does all deterministic work.
- The Claude Code main session is the orchestrator. It runs `s2v` commands and spawns subagents for the Claude roles, setting each subagent's model (and effort, where supported).
- No API keys. No Claude calls from inside Python.

If API access is added later, the same role prompts can be called from `s2v` directly. Nothing else changes.

## 4. Pipeline

```
deck.pptx / deck.pdf
  │
  ├─ S1 ingest ............ code (+ Tesseract, + Sonnet vision for flagged slides only)
  ├─ S2 digest ............ code            → digest.md (compact deck summary)
  ├─ S3 plan .............. Opus            → plan.yaml            ◄── GATE 1: you approve
  ├─ S4 script ............ Sonnet          → plan.yaml (beats filled)
  ├─ S5 voice ............. Kokoro (local)  → audio/<beat>.wav + durations.json
  ├─ S6 specs ............. code / Sonnet / Opus → specs/<scene>.yaml
  ├─ S7 lint + draft render code (Manim -ql) → drafts + lint report
  ├─ S8 review ............ code checks → Sonnet only on flagged items
  ├─ S9 final render + assemble  code      → video.mp4             ◄── GATE 2: you approve
```

### S1 Ingest (code; Claude only on fallback)

| Step | Tool | Notes |
|---|---|---|
| Skip hidden slides | python-pptx | 2 of 10 test decks had one |
| Text, notes, tables, images | python-pptx / PyMuPDF | |
| Native equations | OMML → pandoc → LaTeX | 1,252/1,252 converted in testing |
| Equation normaliser | code | Unicode map (∇, θ, ϕ …), tidy `\mathbf{m}\mathbf{a}\mathbf{x}` → `\max`, compile check |
| Slide images | LibreOffice → PDF → pdftoppm | used for reuse, OCR and review |
| Risk flags | code | image-dominant, low text, OLE/SmartArt/chart, many shapes, PDF math glyphs |
| OCR gate | Tesseract | escalate only if flags **and** OCR show missing words |
| Fallback read | Sonnet vision (subagent) | flagged slides only; output LaTeX is compile-checked |
| Stepper detection | code | text diff between consecutive slides groups algorithm steps |
| Repeat-title merge | code | e.g. five "Variable Limits" slides become one build |

Output: `deck.json` (per slide: text, notes, equations, images, flags, step group) plus `coverage.md` (route used and confidence per slide).

Measured on 10 PPTX decks (321 slides): about 15% flagged by code, about 25% of those truly missing content, so roughly 3-10% of slides go to Claude. The 4 PDFs tested need vision on 6-80% of pages.

### S2 Digest (code)

Builds `digest.md`: per slide, title, ≤3 bullet summaries, equation LaTeX, notes excerpt, flags, step group. Target: about 150 tokens per slide. The planner reads this, not `deck.json`.

### S3 Plan (Sonnet, medium effort; Opus if the validator still fails) → Gate 1

Input: `digest.md`, `style.yaml`, scene-type catalogue.

Output: `plan.yaml`, with per scene:
- source slides
- scene type (from the catalogue)
- learning goal (one line)
- diagram decision: `reuse` (slide image with highlight/zoom) or `redraw`
- `custom: true` only when no template fits (target ≤10% of scenes)
- continuity refs to objects reused from earlier scenes
- camera move from a fixed vocabulary (WIDE, CLOSE-UP, PUSH IN, PULL BACK, PAN, CUT)

You approve or edit `plan.yaml`. Nothing downstream runs until you do.

### S4 Script (Sonnet, medium effort)

Fills `beats:` in each scene. A beat is one sentence or clause, which is the unit for audio and animation.
- Uses speaker notes where present, rewritten for listening.
- Plain language, and no prerequisites taught.
- Each beat is tagged `source: slide` or `source: added`. Added beats are listed for review in S8.
- One call for the whole deck, or for consecutive groups of sections (halves, thirds) when the slide content would exceed `SCRIPT_BATCH_TOKENS` (option B, status.md §3). Input is the plan excerpt and full slide content for those sections.

### S5 Voice (Kokoro, local, zero tokens)

- Synthesize each beat separately. Pronunciation fixes come from `lexicon.yaml` (e.g. "argmax", "ReLU").
- Measure exact durations into `durations.json`. Insert a fixed inter-beat pause (default 0.25 s).
- Loudness normalisation with ffmpeg `loudnorm`.
- Changing a beat's text invalidates only that beat's audio and its scene.

### S6 Scene specs

| Scene type | Who writes the spec | Tokens |
|---|---|---|
| title, section card, bullet build, image reveal (reused diagram) | code, from `deck.json` + plan | 0 |
| equation derivation, stepper (algorithm steps), table build | code pre-fill + Sonnet for highlight/ordering choices | low |
| plot / graph, redrawn diagram, comparison | Sonnet, low-medium effort | medium |
| custom | Opus, medium effort, writes a Manim class against `helpers.py` | high, rare |

Specs are validated against a JSON schema. Validation errors go back to the same model up to twice, then escalate one tier (Haiku → Sonnet → Opus).

### S7 Lint and draft render (code)

- **Layout lint, zero tokens:** templates build the scene's mobjects, then check bounding boxes for overlap, off-frame objects and text smaller than a minimum height, before rendering.
- **Timing lint:** sum of animation time per beat ≤ beat duration (the template pads with `wait()`; it never stretches audio).
- Render at 480p15 with `-ql`. Render errors trigger the spec repair loop.
- Contact sheet per scene: 4-6 frames in one image.

### S8 Review (code first, Sonnet on flags)

| Check | How | Claude? |
|---|---|---|
| Added-claim accuracy | list of `source: added` beats + slide text | Sonnet, one batched call per deck |
| Maths | SymPy on stated derivation steps, NumPy simulation for stepper values | no |
| Layout | S7 lint results | no |
| Visual sanity | contact sheets of custom scenes and lint failures only | Sonnet vision |
| Final skim | one combined contact sheet of every scene | you |

Escalate to Opus only if Sonnet flags a conceptual error it cannot resolve.

### S9 Final render and assemble (code) → Gate 2

- Re-render approved scenes at the final resolution (720p30 by default).
- Concatenate clips, place each beat's audio at its scheduled offset, pad automatically (fixes genmanim's manual padding step).
- Optional music bed, ducked under voice.
- Output `video.mp4`, `chapters.txt` (scene → slide numbers) and `review.md` (added claims, unverified items).

## 5. Claude roles

| Role | Model | Effort | Calls per 60-slide deck | Reads | Writes |
|---|---|---|---|---|---|
| Orchestrator | none: `s2v drive` (Python) | - | - | - | launches each role as a direct `claude -p` call |
| Planner | Sonnet (Opus on failure) | medium | 1 (+1 revision) | digest.md, style.yaml, catalogue | plan.yaml |
| Scriptwriter | Sonnet | medium | 1-2 per deck | plan + full slide content | beats |
| Spec writer | Sonnet (Haiku for schema repair) | low-medium | 1-2 per deck | section plan + beats + durations | specs |
| Custom coder | Opus | medium-high | ~0-5 scenes | one scene brief + helpers API | Manim class |
| Reviewer | Sonnet (Opus on escalation) | medium | 1-2 | added-claims list, flagged contact sheets | review notes |
| Fallback reader | Sonnet | medium | 1 per deck (flagged slides only, ≤ 25 per call) | slide image | LaTeX / text |

Independence: the reviewer never sees the scriptwriter's reasoning, only its output and the slides.

## 6. Scene Spec (declarative format)

```yaml
scene: velocity_update
type: equation_derivation
slides: [12, 13]
camera: [{beat: 0, move: WIDE}, {beat: 3, move: CLOSE-UP, target: term_social}]
objects:
  - id: eq
    latex: 'v_{i,t+1} = \alpha v_{i,t} + \beta(p_{i,t}-x_{i,t}) + \gamma(l_{i,t}-x_{i,t}) + \delta(g_t-x_{i,t})'
    parts:
      - {id: lhs, tex: 'v_{i,t+1} ='}
      - {id: term_inertia, tex: '\alpha v_{i,t}'}
      - {id: p1, tex: '+'}
      - {id: term_cognitive, tex: '\beta(p_{i,t}-x_{i,t})'}
      - {id: p2, tex: '+'}
      - {id: term_social, tex: '\gamma(l_{i,t}-x_{i,t})'}
      - {id: p3, tex: '+'}
      - {id: term_global, tex: '\delta(g_t-x_{i,t})'}
beats:
  - text: "Each particle updates its velocity using four ingredients."
    do: [{write: eq}]
  - text: "First, inertia: a share of its previous velocity."
    do: [{highlight: term_inertia, label: "inertia"}]
```

Templates turn verbs (`write`, `highlight`, `transform`, `fade_in`, `step`, `zoom_image`, `plot`, `indicate`) into Manim calls and fit run times to beat durations. A typical spec is 30-80 lines, about 0.5-2k tokens, compared with 3-8k for free Manim code and its debugging. Full verb list, scene types, camera rules and lint thresholds: `scene_catalogue.md`.

## 7. Token budget (estimates, to be measured in the pilot)

Per deck, Claude tokens processed by the roles above. Excludes the one-off build of the tool.

| Stage | 60 slides, full content (PPTX) | 60 slides, step-by-step (PPTX) | 30-slide PSO deck |
|---|---|---|---|
| Ingest fallback | 5-15k | 3-10k | 2-6k |
| Plan (Opus) | 25-45k | 20-35k | 12-25k |
| Script | 30-55k | 20-35k | 15-30k |
| Specs (incl. repairs) | 50-110k | 25-60k | 25-55k |
| Custom scenes (Opus) | 15-50k | 0-20k | 10-30k |
| Review | 15-35k | 10-25k | 8-20k |
| Orchestration overhead | 30-60k | 25-50k | 20-40k |
| **Total** | **~170-370k** | **~105-235k** | **~90-205k** |

Previous plan for the same cases: 670k-1.24M, 310-690k and 195-390k. PDF input adds roughly 10-110k for vision reading of equations and pays for full narration (no notes).

Hard budgets enforced by `s2v`: per scene 60k (repairs and custom code only; raised from 15k when `s2v drive` began counting exact usage, where one repair call is about 20-40k), per deck 400k. If a deck exceeds its budget it stops at the next gate and reports.

## 8. Escalation and retries

- Schema or render failure: retry the same model twice with the error, then one tier up, then mark the scene `fallback: slide_image` (show the slide with narration). The video always completes.
- Never a third retry at the same tier.
- Lint failure: auto-fix first (scale, reflow, move to next beat); only then return to the model.

## 9. Caching and re-runs

Key = hash(inputs of the stage). Cached: slide images, LaTeX, digest, beat audio, specs, draft clips. Editing one slide's notes re-runs: its beats → its audio → its scene spec → its clip → assembly. Re-running TTS invalidates the timing of that scene only.

## 10. Optional local models (v2)

Built in `s2v/local.py`; off until a model passes. Only for stages where code can check the output and a test shows ≥70% first-try success on 10 tasks (`s2v eval local-repair|local-visual --model <m>`, results in `config/local_eval.json`; the model is then named in `style.yaml` under `local:`):
- Spec repair for simple scene types (local coder model).
- First-pass visual check of contact sheets (qwen3-vl class model).

Keep one Ollama model loaded at a time on 32 GB, and never during the final render.

## 11. Milestones

| # | Milestone | Exit criterion |
|---|---|---|
| M0 | Mac environment script | `s2v doctor` passes: Manim renders MathTex, Kokoro speaks, LibreOffice converts |
| M1 | Pilot: PSO slide 12 end to end | 1 scene with voice; tokens measured per stage |
| M2 | Ingest + digest for all 14 test files | coverage.md for each; fallback rate recorded |
| M3 | Template library v1 (title, bullets, image reveal, equation derivation, stepper) | each template renders 3 fixtures with zero lint errors |
| M4 | Planner + scriptwriter + gates | PSO plan approved with ≤5 edits |
| M5 | Review stage + assembly | PSO full video; review.md produced |
| M6 | Second deck (PDF, e.g. Ch7) | complete video under budget |
| M7 | Measure and tune | real token counts replace §7 estimates |

## 12. Inherited from genmanim (ideas only; the repo has no licence file, so no code is copied)

Human approval gate before rendering; fixed camera vocabulary; continuity refs; "pad visuals, never stretch audio"; invalidation rule when audio changes; non-destructive audio steps with a report. Their forced aligner is not needed because TTS gives exact durations.