# slides2video

Turns a lecture deck (PPTX or PDF) into a narrated, Manim-animated explainer video.

Python (`s2v`) does all deterministic work: ingest, digest, voice (Kokoro, offline), spec validation, timing fit, layout lint, rendering, review checks and assembly. Claude roles (planner, scriptwriter, spec writer, repair, custom coder, reviewer, reader) run as Claude Code subagents (`.claude/agents/`), driven by `s2v next`. Models write declarative YAML scene specs, not Manim code (except for rare `custom` scenes).

## Setup (macOS, Apple silicon)

```sh
scripts/setup_mac.sh          # brew tools, BasicTeX packages, .venv, Kokoro weights (review it first)
source .venv/bin/activate
s2v doctor                    # checks every tool; renders MathTex; Kokoro speaks offline
```

Without LaTeX, LibreOffice, pandoc or tesseract the pipeline still runs with reduced function. Equations fall back to plain text in fallback scenes, slide images are skipped, OMML uses a built-in converter, and OCR checks are off. `s2v doctor` lists what is missing.

## Running a deck

```sh
s2v init path/to/lecture.pptx            # prints the deck id; workspace in work/<deck>/
s2v drive --deck <deck>                  # runs everything up to the next gate
s2v approve gate1 --deck <deck>          # or: s2v revise --deck <deck> --notes "…"
s2v drive --deck <deck>                  # on to Gate 2, then approve gate2 and drive again for the final render
```

`s2v drive` runs every step in Python and launches each Claude role (planner, scriptwriter, …) as one direct `claude -p` call with only its validators allowed. There is no orchestrator session, and each call costs about 5k tokens of fixed overhead. If the Claude usage limit is reached, it waits for the reset and resumes (`--no-wait` stops instead; state is always on disk).

Alternatively, a Claude Code pipeline session can act as the orchestrator (`claude`, `/model sonnet`, then follow CLAUDE.md). It loops on `s2v next --deck <deck>` (or `s2v run --until gate1|gate2|done`), spawning the subagent each `SPAWN` line names, and stops at Gate 1 (plan) and Gate 2 (review). Output: `work/<deck>/final/video.mp4`, `chapters.txt`, `review.md`. `s2v status`, `s2v metrics summary` and `s2v measure-sync` report progress, cost and A/V sync.

### Web UI

```sh
s2v web            # http://127.0.0.1:8765, local only
```

Upload a .pptx or .pdf and press **Run / continue**. At Gate 1, approve the plan or describe changes for a planner revision. At Gate 2, check the frame grid and `review.md`, then approve. Watch the video and download `video.mp4`, `chapters.txt` and `review.md`. The page also offers **Retry** for steps waiting on you and **Raise budget** when a run stops on the token budget. Run starts `s2v drive`, so it needs the `claude` CLI and uses your Claude usage. Without LaTeX, equation scenes are shown as the slide image (listed under Fallbacks in the review).

### Local models (optional)

`s2v` can use a local Ollama model for the first spec-repair attempt and for a first look at contact sheets. Each stays off until a model passes its fixed evaluation set with at least 70% first-try success:

```sh
s2v eval local-repair --model qwen2.5-coder:14b      # 10 seeded-broken specs; result in config/local_eval.json
s2v eval local-visual --build-from <reviewed deck>    # grows the visual set from Claude-reviewed contact sheets
```

Then name the model in the deck's `style.yaml` (`local: {repair_model: …, vision_model: …}`). One model is loaded at a time, and all are unloaded before the final render.

## Development

```sh
.venv/bin/pytest -q           # unit tests, template fixtures (Manim), end-to-end run with simulated subagents
s2v schema export             # regenerate schemas/ from the pydantic models
```

Code layout: `s2v/ingest` (S1), `digest.py` (S2), `plan.py` (S3, Gate 1), `script.py` (S4), `voice.py` (S5), `specs/` (S6), `timing.py`, `lint.py`, `render.py`, `helpers.py`, `templates/` (S7), `review.py` (S8, Gate 2), `assemble.py` (S9), `brief.py` and `orchestrator.py` (the loop), `cli.py`.

## Planning docs

| Doc | What it covers |
|---|---|
| [requirements.md](planning_docs/requirements.md) | scope, functional and non-functional requirements, environment, acceptance criteria |
| [agentic_plan.md](planning_docs/agentic_plan.md) | pipeline stages, Claude roles, token budget, milestones |
| [scene_catalogue.md](planning_docs/scene_catalogue.md) | scene types, spec format, verbs, camera, layout and lint rules, custom-scene API |
| [data_contracts.md](planning_docs/data_contracts.md) | every file between stages, IDs, workspace layout, cache keys |
| [roles.md](planning_docs/roles.md) | subagent definitions, role prompts, orchestrator playbook, token measurement |
| [narration_guide.md](planning_docs/narration_guide.md) | beat rules, source tagging, bridges vs prerequisites, speaking maths, lexicon |
| [visual_architecture.md](planning_docs/visual_architecture.md) | diagrams: components, pipeline and gates, orchestrator loop, subagent call, escalation, role data flow |
| [evaluation.md](planning_docs/evaluation.md) | test corpus, test levels, how each target is measured, watch-test rubric, M1 pilot |
| [pilot_report.md](planning_docs/pilot_report.md) | M1 pilot answers (template; preliminary numbers) |
| [status.md](planning_docs/status.md) | what is built, what is left, decisions made while building |
