# Status and Roadmap

Where the build stands, what it is for, and what is left. Updated 2026-12-02. The design itself is in `agentic_plan.md` and `requirements.md`; this file records progress and the decisions made while building.

## 1. What the system does now

`s2v` turns a PPTX or PDF lecture deck into a narrated, animated MP4. Python does every step that can be computed. Claude does only the writing and judgement. The operator approves at two gates.

| Stage | What happens | Done by |
|---|---|---|
| S1 Ingest | Extract text, notes, tables, images and equations per slide (pandoc for native equations). Slides that flags and OCR agree are missing content go to one vision-read call. | Python; `s2v-reader` (Claude) for flagged slides |
| S2 Digest | Short per-slide summary for planning. | Python |
| S3 Plan | Group slides into sections and scenes; pick a scene type for each. **Gate 1.** | `s2v-planner` (Claude Sonnet; Opus if the validator still fails) |
| S4 Script | Narration for the whole deck in one call (or halves when large), checked for missing or invented content. | `s2v-scriptwriter` (Claude); `s2v check-script` |
| S5 Voice | Every beat spoken locally. | Kokoro (local, zero tokens) |
| S6 Specs | Scene descriptions: most pre-filled from templates, the rest written by Claude in one pass. | Python; `s2v-specwriter`, `s2v-coder` (Claude) |
| S7 Draft | 480p15 draft render and layout lint. Failing scenes go up the repair ladder: a local model (once it passes its evaluation), Haiku or Sonnet, Opus, then the slide image. | Manim; `s2v-repair` (Claude or local) |
| S8 Review | Check narration that is not on the slides; look at a frame grid per flagged scene (a local vision model first, once it passes). **Gate 2.** | `s2v-reviewer` (Claude) |
| S9 Final | 720p30 render, audio, chapters, `review.md`. | Manim, ffmpeg |

**How it is run.** `s2v drive --deck <deck>` runs every step and launches each Claude role as one direct `claude -p` call: the role's prompt as the system prompt, only Read/Write/Edit and its validators allowed, and `dontAsk`, so nothing ever waits on a permission prompt. There is no orchestrator session. If the usage limit is reached, it waits for the reset and resumes. `s2v web` does the same behind a page:
- upload a deck and press Run;
- approve the plan at Gate 1 or ask the planner for changes (`s2v revise`);
- at Gate 2, check the frame grid and the review, then approve;
- retry a step that is waiting on the operator, or raise the token budget;
- watch the video and download `video.mp4`, `chapters.txt` and `review.md`.

Every stage is cached and all state is on disk, so an interrupted run resumes where it stopped. The Claude Code playbook (`s2v next` / `s2v run` from a session) still works.

**Environment.** `s2v doctor` passes every check: LaTeX (BasicTeX), pandoc, tesseract and LibreOffice are installed; ffmpeg comes from imageio-ffmpeg; Kokoro and Manim are installed. Ollama is not installed.

**Tests.** 91 pass and 2 acceptance tests are opt-in (`.venv/bin/pytest -q`). They cover ingest, plan/script validation, specs, templates, lint, the web app, the direct driver with a fake `claude` (batching, usage-limit pause, recording), local models with a fake Ollama, and a simulated end-to-end run.

**First real deck.** `lecture-5-decision-trees-2` (43-slide PDF) is **at Gate 2**, waiting for the operator. It has used 699k of its 700k budget; numbers per stage are in `pilot_report.md`. The review found:
- 15 added beats, 5 with suggested softer wording;
- 14 maths checks failed or not expressible;
- 4 scenes shown as the slide image (`induction_task`, `gini_example`, `evaluating_h`, `overfitting_curves`). The cause was a budget bug, now fixed: the batched spec-writer pass was charged to every scene's 15k budget;
- overlapping text in two code-written bullet scenes (`fa_setup`, `fa_with_dt`) that lint did not catch (§3, item 1).

## 2. What we want it to do

- A good video from a deck with little operator attention: Run, approve twice, done.
- Accurate content: narration matches the slides, and equations and tables are correct.
- Fits within Claude Pro without hitting the 5-hour usage limit on a typical lecture.
- Local models where code can check the output (`agentic_plan.md` §10).

## 3. What more it needs

In priority order.

1. **Fix overlapping bullets, and make lint catch them.** In `fa_setup` (slides 4-5, a diagram slide whose labels were extracted as text) pairs of items render on the same line, and some items show a doubled bullet (`•Input`: the slide's own `•` kept in the text). Lint reported 0 errors, so the overlap rule misses this case. Fix the bullet layout, strip leading bullet glyphs at ingest, add a lint fixture for it, then redo the two scenes.
2. **Finish `lecture-5-decision-trees-2`.** The operator decides at Gate 2:
   - raise `budgets.deck_tokens` (it is at 699k of 700k) and `budgets.scene_tokens` to 60000 in its `style.yaml`;
   - `s2v redo` the four fallback scenes and the two overlapping ones;
   - accept or reject the five rewrites;
   - approve, then `s2v drive` for the final render.
3. **Measure option B on a fresh deck.** Run a deck from the start under `s2v drive` and compare its total with the old per-section estimates. The target is about a third of the old usage. Watch the long calls: cost grows with turns × context (the spec-writer pass took 25 turns).
4. **Local models.** The code is in place and switched off. To enable one: install Ollama, then pull a coder model and run `s2v eval local-repair --model <m>` (10 tasks, ≥ 70% to pass). The visual set grows from reviewed decks with `s2v eval local-visual --build-from <deck>` and needs 10 labelled sheets.
5. **Acceptance tests.** Put the PSO deck and the Ch7 PDF in `tests/corpus/` (sha256 in `corpus.yaml`), then `S2V_ACCEPTANCE=1 .venv/bin/pytest -m acceptance`.

Done on 2026-12-02:
- **Option B.** `s2v drive` launches roles directly: about 5k fixed overhead per call against about 20k, and no orchestrator tokens. Scripts, spec writing and vision reads are batched (`SCRIPT_BATCH_TOKENS`, `SPEC_BATCH_TOKENS`, `READER_BATCH`), validators take several sections or scenes in one command, and the brief text goes inline in the prompt. The planner is on Sonnet and moves to Opus on failure.
- **Robust recording.** The validators decide, not the role's claim. A role that reports `needs_operator` or `failed` but wrote fresh outputs that pass is recorded `ok`; this is what stopped `sec01`. Batch units are recorded per section, so retries and escalation stay per section.
- **Fewer vision reads.** With tesseract, a fresh ingest of the decision-trees deck flags 14 slides instead of 24. All 14 are PDF-maths slides, where glyph extraction flattens subscripts (`errortrain(h)`) and the reader's LaTeX is needed. The thresholds are unchanged.
- **Local models.** `s2v/local.py`, the 10-task repair set, the evaluation gate (`config/local_eval.json`), one model loaded at a time, and every model unloaded before the final render.
- **Pacing.** A usage-limit result pauses `s2v drive` until the reset, then it resumes (`budgets.pause_on_usage_limit`, `--no-wait`).
- **Acceptance tests** written (`tests/test_acceptance.py`); they need the corpus decks.

## 4. Decisions

| Date | Decision | Why |
|---|---|---|
| 2026-12-01 | Final render at 720p30 (was 1080p); drafts stay at 480p15 | Faster final render; no token effect; sizes are in frame units, so legibility limits hold. 1080p is one line in a deck's `style.yaml`. |
| 2026-12-01 | Reduce Claude calls (B) before adding local models (D) | Local scope in §10 (repair, visual check) is a small share of usage; vision reads, planning and scripts dominate. |
| 2026-12-01 | Stay on the Claude Pro subscription; do not move to the API for now | Moving to the API would remove the limit but cost money per deck. |
| 2026-12-01 | Without LaTeX, equation scenes show the slide image and skip repair | Avoids spending repair calls on an environment problem; listed under Fallbacks in `review.md`. |
| 2026-12-02 | Roles run as direct `claude -p` calls with `dontAsk` and only their validators allowed (replaces the headless orchestrator) | No orchestrator tokens; about a quarter of the fixed overhead per call; a refused command fails fast instead of hanging. |
| 2026-12-02 | Budget tokens = input + cache writes + output + 0.1 × cache reads, from the CLI's JSON usage | Exact per call; cache reads repeat the context every turn and cost about a tenth. |
| 2026-12-02 | Scene budget 60k (was 15k) and covers repairs and custom code only | One exact repair call is 20-40k. Charging the shared spec-writer pass to every scene sent four scenes to fallback after a single repair. |
| 2026-12-02 | Vision thresholds unchanged | With OCR, only PDF-maths slides still go to vision, and those need it. |
| 2026-12-02 | Speaking rate estimate 195 wpm | 199 wpm over 210 beats of the first real deck. |

## 5. Open questions

- **Re-ingest `lecture-5-decision-trees-2`?** It was ingested before OCR worked, so 24 slides went to vision (14 would now). The vision files are on disk and would be reused, but the digest would change and Gate 1 would ask to re-plan. Current choice: keep it.
- **Scripts for `sec02` and `sec03`** were written from the short digest, before the brief included full slide content. If their narration skips slide content, redo those scenes at Gate 2.
