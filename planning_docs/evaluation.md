# Test and Evaluation Plan

Companion to requirements §4 (non-functional targets) and §7 (acceptance criteria), and `agentic_plan.md` §11 (milestones). Says how each target is measured, which tests exist at each level, and how video quality is judged.

## 1. Test corpus

Measured so far: 10 PPTX decks (321 slides) and 4 PDFs. The files are university material, so they stay out of git: `tests/corpus/` is gitignored and `tests/corpus.yaml` (committed) lists each file by name, sha256 and what it exercises.

| ID | File | Kind | Slides | Exercises |
|---|---|---|---|---|
| P01 | PSO deck | PPTX | 30 | OMML equations, step groups, speaker notes; acceptance deck 1 |
| D01 | Ch7 | PDF | 20 | PDF maths glyphs, vision equations; acceptance deck 2 |
| P02-P10 | *to fill in* | PPTX | | |
| D02-D04 | *to fill in* | PDF | | |
| X01-X02 | *to add* | Google Slides and Keynote exports | | risk in requirements §8: decks from outside one course family |

The manifest must cover at least once each of: hidden slides (2 decks known), native equations, image-led slides, SmartArt / charts / OLE, step-by-step runs, repeated-title runs, Beamer navigation headers, decks with and without speaker notes, and a scanned or image-only PDF if one exists.

**Ground truth.** Hand-label each corpus slide once in `tests/labels/<id>.yaml`: `missing_content` (true if extraction misses something meaningful), `step_group`, `repeat_group`, `hidden`. N9 and the stepper and repeat detectors are scored against these labels.

## 2. Test levels

| Level | What | Tokens | When |
|---|---|---|---|
| Unit (pytest) | equation normaliser, OMML cases, risk flags, stepper and repeat detection, header/footer stripping, lexicon, script checks, schema validation, cache keys, timing fit, lint geometry | 0 | every change |
| Ingest golden | each corpus file → `coverage.md` and detector output compared with labels; N8 and N9 recomputed | 0 (vision results replayed from cache) | ingest changes |
| Template fixtures | 3 fixtures per scene type: normal, stress (long text, many items, tall equation), edge (minimal content). Zero lint errors; frame snapshots compared by perceptual hash | 0 | template changes |
| Replay end-to-end | a 3-slide synthetic deck (title, bullets, one equation) through S1-S9 with recorded subagent outputs; checks every file contract and the final MP4 | 0 | every change touching contracts or orchestration |
| Prompt evals | fixed set of briefs (§6) run against live models | yes | brief or model changes |
| Acceptance | full PSO and Ch7 runs from a clean cache | yes | M5, M6, M7 |

**Replay mode.** `s2v --replay <dir>` substitutes recorded subagent outputs for live calls, keyed by brief hash. This lets the whole pipeline be tested at zero tokens. Recordings come from the M1 pilot and are refreshed deliberately.

**Snapshot updates.** Frame snapshots change only through `pytest --update-snapshots`, and the diff is reviewed by eye. A snapshot change means a template minor version bump (`scene_catalogue.md` §8).

**Regression fixtures from failures.** Every spec or scene that failed validation in a real run is saved to `tests/fixtures/failures/` with its error, so repair prompts and validators are re-tested against real failures.

## 3. Template fixtures (M3 exit)

For each Must type (`title`, `section_card`, `bullet_build`, `image_reveal`, `equation_derivation`, `stepper`):
- 3 fixture specs with fixed beat durations, including one where the default run times overrun and must compress.
- Pass: zero lint errors, render succeeds at `-ql`, every beat's first visual change within one frame of its beat start (from `timeline.json`).
- One fixture per type is rendered at the final resolution (720p) and watched once.

## 4. How each target is measured

| Target | Measurement | Tool |
|---|---|---|
| N1, N2 tokens per deck | sum of `tokens_total` in `metrics.csv` for a run from a clean cache, including the orchestrator | `s2v metrics summary` |
| N3 re-run after one edit | change one slide's notes, re-run, sum tokens for the new `run_id` | same |
| N4 wall-clock | `seconds` per stage in `metrics.csv`, gate waiting excluded | same |
| N5 peak memory | sample the RSS of the `s2v` process tree (including Manim, LibreOffice, Kokoro) every 2 s; record the peak per stage in `peak_rss_mb` | built into `s2v` |
| N6 always completes | fault injection: `S2V_FAULT=<scene>:render` forces a scene to fail every tier; the video must complete with that scene as `fallback_slide` | replay e2e |
| N7 added claims visible | every `source: added` beat in `plan.yaml` appears in `review.md` with a verdict | `s2v check-review` |
| N8 equation compile rate | compiled / extracted in the ingest report, PPTX corpus | ingest golden |
| N9 silent misses | slides with `missing_content: true` in labels and no flag, ÷ total slides | ingest golden |
| N10 offline | run S1-S2 and S5-S9 with networking off. Kokoro weights must be pre-fetched by `s2v doctor`, and `s2v` sets `HF_HUB_OFFLINE=1` | manual, once per milestone |
| AC2 sync ≤ 0.2 s | see below | `s2v measure-sync` |
| AC3 lint, crashes | all `lint/*.json` pass in the final run; no scene ends `failed` in `state.json` | `s2v status` |
| AC5 verdicts | as N7 | `s2v check-review` |

**Sync measurement (AC2).** For each beat with actions, `timeline.json` gives `audio_start`.
- Audio side: detect speech onset in the final mix near `audio_start` (energy threshold over 20 ms windows). It must be within 0.05 s of `audio_start`. This catches placement bugs and untrimmed Kokoro leading silence.
- Visual side: find the first frame after `audio_start − 0.2 s` whose pixel difference from the previous frame exceeds a threshold. It must lie within ±0.2 s of `audio_start`.
- Report the worst beats per scene; pass requires 100% of beats with actions.

## 5. Quality: the watch test

Tokens and lint can be measured automatically; whether the video helps cannot. The operator watches each acceptance video once, straight through, then scores every scene in `quality.csv`.

| Criterion | 1 | 2 | 3 |
|---|---|---|---|
| Faithful | something wrong or not from the deck | minor overreach | matches the slides |
| Clear narration | confusing or stilted | understandable | natural, easy to follow |
| Visual matches voice | visuals drift from what is said | mostly in step | each change lands with its words |
| Legible | something hard to read | readable with effort | comfortable |
| Pacing | rushed or dragging | uneven | right |
| Polish | glitches (flicker, overlaps, abrupt cuts) | minor | clean |

Deck-level questions: "Would I watch this before studying these slides?" (yes/no) and "Did it skip anything important?" (list).

Automatic coverage check alongside: every non-hidden slide appears in a scene or in `skipped`, and every scene has at least one beat tagged with each of its slides.

**v1 pass bar:** no scene scores 1 on Faithful; at least 80% of scenes score 2 or more on every criterion; the deck-level answer is yes.

Optional: one fresh viewer (a classmate on the same course) watches one deck and answers the two deck-level questions. Use only within the course, per the licensing risk in requirements §8.

## 6. Prompt evaluation set

A fixed set of briefs is used to compare prompt or model changes, and later local models (`agentic_plan.md` §10: ≥ 70% first-try success on 10 tasks).

| Set | Briefs | Pass measure |
|---|---|---|
| Planner | PSO and Ch7 digests | validator passes first try; operator edits at Gate 1 (M4 target ≤ 5) |
| Scriptwriter | 3 sections from 3 decks | `check-script` passes first try; added share; watch-test scores for those scenes |
| Spec writer | 10 scenes across all model-written types | validator and lint pass first try; tokens |
| Spec repair | 10 saved failures from `tests/fixtures/failures/` | fixed in ≤ 2 tries |
| Reviewer | 20 added beats with known verdicts (including 5 seeded errors) | seeded errors caught; false alarms |
| Fallback reader | 10 flagged slides with hand transcriptions | LaTeX compiles; content matches transcription |

Run with `s2v eval <set>`. Results go to `evals/<date>-<set>.csv` with tokens and pass rate, so tuning in M7 compares numbers instead of impressions.

Local-model sets (`agentic_plan.md` §10):

| Set | Tasks | Pass measure |
|---|---|---|
| `local-repair` | `tests/local_eval/repair_tasks.yaml`: 10 valid specs (plot, diagram, comparison, table, bullets), each with one seeded break (unknown verb, verb not allowed for the type, missing object, bad palette role, bad anchor, missing edge node, duplicate id, bad camera move, missing field, bad highlight style) | the first reply validates and keeps every object and beat id |
| `local-visual` | `tests/local_eval/visual/tasks.yaml`: contact sheets from reviewed decks, labelled by the Claude reviewer's verdicts (`s2v eval local-visual --build-from <deck>`) | the ok / problem verdict matches the label |

`s2v eval local-repair --model <m>` writes `config/local_eval.json`. A model is used only with ≥ 10 tasks and ≥ 70% passed.

## 7. M1 pilot protocol

Scope: PSO slide 12 (velocity update) as one `equation_derivation` scene, end to end.

Questions M1 must answer, recorded in `planning_docs/pilot_report.md`:
1. Which token numbers Claude Code exposes per subagent and per session, and which source becomes authoritative (`roles.md` §5).
2. Whether the `effort` key in subagent frontmatter is honoured, and whether `tools` accepts command patterns.
3. Kokoro words per minute at speed 1.0 for the chosen voice, and how it handles Greek letter names, numbers and acronyms.
4. Kokoro leading and trailing silence, and the trim threshold that removes it cleanly.
5. Render time per scene at `-ql` and at the final 720p30, and peak memory.
6. Whether the spec format expresses the scene without awkward workarounds.
7. Actual tokens per stage compared with `agentic_plan.md` §7.

Exit: one scene video with voice, a filled `metrics.csv`, and the pilot report. Recorded subagent outputs are saved for replay.

## 8. Milestone exit tests

| Milestone | Exit test |
|---|---|
| M0 | `s2v doctor`: Manim renders a `MathTex`, Kokoro speaks offline, LibreOffice converts a PPTX, Tesseract and pandoc run, LaTeX packages present |
| M1 | §7 complete |
| M2 | ingest golden passes for all corpus files; N8 and N9 recomputed and recorded; fallback rate per deck in `coverage.md` |
| M3 | §3 passes for the six Must types |
| M4 | PSO plan approved with ≤ 5 operator edits; `check-script` passes for every section |
| M5 | PSO full video; AC2-AC5 pass; watch test meets the v1 bar |
| M6 | Ch7 full video under N2; same checks |
| M7 | `agentic_plan.md` §7 estimates replaced by measured numbers; prompt eval results recorded before and after tuning |

## 9. Regression routine

- Every change: unit tests and replay end-to-end.
- Template change: fixtures and snapshots.
- Brief or model change: the relevant prompt eval set, compared with the last results file.
- Before calling a milestone done: one live run of the acceptance deck(s) for that milestone.
