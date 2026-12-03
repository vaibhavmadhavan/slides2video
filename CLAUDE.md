# slides2video (s2v)

Lecture deck (PPTX/PDF) → narrated, Manim-animated explainer video. Python (`s2v/`) does all deterministic work; Claude roles run as subagents in `.claude/agents/`. Design: `planning_docs/`.

There are two kinds of session. Keep them separate so build discussion doesn't use the pipeline budget.

- **Build session** (changing `s2v` itself): normal development. Run tests with `.venv/bin/pytest -q`. The playbook below does not apply. When catalogue numbers change, update `s2v/config.py` and bump the matching version so caches invalidate.
- **Pipeline session** (turning a deck into a video): follow the playbook below strictly.

## Running a deck: `s2v drive` (preferred)

`s2v drive --deck <deck>` runs the whole loop from Python and launches each Claude role as one direct `claude -p`
call: no orchestrator session, about 5k tokens of fixed overhead per call instead of about 20k. It stops at each
gate, at `STOP`, or at `DONE`. If the Claude usage limit is reached it waits for the reset and resumes
(`budgets.pause_on_usage_limit` in `style.yaml`; `--no-wait` to stop instead). Run it from a plain terminal or
from `s2v web`; a Claude Code session is not needed. `--auto-approve` approves both gates as-is (Gate 2 keeps the
original narration) and runs straight to `DONE`. Gate 1 revision: `s2v revise --deck <deck> --notes "…"`.

The playbook below is the alternative: a Claude Code session acting as the orchestrator.

## Pipeline playbook (roles.md §4)

### Session
- Switch to Sonnet at medium effort first (`/model sonnet`). The orchestrator must stay within 30-60k tokens per deck.
- `s2v` must already be on PATH for you and your subagents (start Claude Code from an activated venv, or use `s2v web`, which sets PATH). Call it as plain `s2v …`, one command per Bash call. Never activate a venv, use `.venv/bin/s2v`, or chain commands inside the session; those forms are not pre-approved and will be refused.
- New deck: `s2v init <path/to/deck.pptx|pdf>`, which prints the deck id. Workspaces live in `work/<deck>/`.

### Loop
1. Run `s2v next --deck <deck>`. It prints exactly one kind of step:
   - `RUN s2v …`: run that command.
   - `SPAWN <agent> <brief> unit=<unit> [model=<tier>] [parallel]`, one or more lines: for each line call the Agent tool with
     - `subagent_type`: `<agent>`
     - `model`: `<tier>` if the line has `model=` (escalation), otherwise omit it
     - `prompt`: exactly `Brief: <brief>` (one line, nothing else)
     - `description`: `<agent> <unit>`

     Lines marked `parallel` may run together, at most 3 at once (`budgets.max_parallel_agents`).
   - `GATE <1|2> <summary path>`: stop and present the gate (below).
   - `STOP <reason>`: report the reason to the operator and stop.
   - `DONE <path>`: report the output paths (`final/video.mp4`, `final/chapters.txt`, `review.md`).
2. After each subagent returns, record it from its return block and the Agent tool's usage summary:
   `s2v record --deck <deck> --unit <unit> --status <ok|failed|needs_operator> --retries <n> --tokens <total tokens> [--model <tier>] [--note "<NOTE>"]`
3. Repeat. `s2v run --deck <deck> --until gate1|gate2|done` runs every `RUN` step itself and returns at the first `SPAWN`, `GATE` or `STOP`; prefer it.

### Gates
- **Gate 1**: show the gate summary file (≤ 30 lines). Wait for the operator. They edit `plan.yaml`, ask for a planner revision (`s2v revise --deck <deck> --notes "…"`), or run `s2v approve gate1`.
- **Gate 2**: open `contact/contact_all.png` and show the summary and "Decisions needed" from `review.md`. The operator approves (`s2v approve gate2`), accepts rewrites (`s2v apply-review --accept-softens`), edits beats, or asks for a redo (`s2v redo <scene> --note "…"`).

### Budgets, retries, parallelism
- A unit that stopped with `needs_operator` is re-run only by the operator: `s2v retry --unit <unit>` (or Retry in `s2v web`).
- `s2v next` enforces scene and deck budgets and returns `STOP budget` when over. Only the operator raises budgets, in `work/<deck>/style.yaml`.
- `s2v` tracks retries, tiers and fallbacks. Never choose a tier or retry by hand; only pass the `model=` it prints.
- If a usage limit interrupts a run, all state is on disk. In the next session run `s2v next`.

### Don'ts
- Don't read `deck.json`, specs, scene code, briefs or audio in the main session.
- Don't write narration, specs or Manim code in the main session.
- Don't edit `plan.yaml` after Gate 1 unless the operator says to.
- Don't open subagent output files to check them; `s2v record` validates them.
