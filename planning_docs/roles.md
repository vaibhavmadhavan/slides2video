# Claude Roles and Orchestrator Playbook

Companion to `agentic_plan.md` §3, §5 and §8, and requirements F38-F43. Defines how each Claude role is set up, what it reads and writes, its prompt, and how the main Claude Code session drives the pipeline.

## 1. Mechanics

### Subagent definitions
Each role becomes a Claude Code subagent at `.claude/agents/s2v-<role>.md`, created at M1 from §3. The frontmatter sets model and effort; the body is the role's system prompt.

```markdown
---
name: s2v-scriptwriter
description: Writes narration beats for one section of an s2v plan. Use only when `s2v next` says so.
model: sonnet
effort: medium
tools: Read, Write, Bash
---
<system prompt from §3.2>
```

- Model aliases (`opus`, `sonnet`, `haiku`) follow the latest models. Pin full model IDs if a model update changes output mid-project.
- Confirm in M1 that the `effort` frontmatter key is honoured for subagents.
- Permissions: project `.claude/settings.json` allows `Bash(s2v validate:*)`, `Bash(s2v check-script:*)` and `Bash(s2v lint:*)` without prompting. Any other Bash command prompts. Subagents write only inside `work/`.

### Direct calls (`s2v drive`, option B)
`s2v drive` launches each role without an orchestrator session: `claude -p "Brief: <path>"` with the agent body as `--system-prompt`, the frontmatter's model (or the `model=` tier `s2v` chose) and effort, `--tools Read,Write,Bash`, and only the three validator patterns allowed. `--permission-mode dontAsk` refuses anything else instead of prompting, so a headless call never hangs; refused commands are listed in the metrics note. Measured overhead: about 5k tokens per call, against about 20k for a subagent spawned from an orchestrator session. Usage comes from the CLI's JSON result (§5).

### Briefs, not chat
Subagents start cold. The orchestrator's prompt to a subagent is one line:

```
Brief: work/pso-lecture/briefs/scriptwriter__sec02.md
```

`s2v brief <role> <unit>` builds that file deterministically from a template plus the unit's data. Rules that never change live in the agent body; everything specific to the unit lives in the brief. This keeps the orchestrator's context small, and every brief is reproducible and diffable when tuning prompts.

```
# Brief: <role> / <unit>
## Task        1-3 lines
## Reference   sliced docs (catalogue sections, narration guide)
## Input       unit data (digest excerpt, plan excerpt, durations, slide text…)
## Output      path, format, example, validator command
## Budget      tokens left for this unit
```

Brief template versions are part of the cache keys (`data_contracts.md` §4).

### Return protocol
A subagent's final message is at most four lines. The orchestrator does not open output files; it runs `s2v` commands that summarise them.

```
STATUS: ok | failed | needs_operator
OUTPUT: <path>[, <path>…]
RETRIES: <n>
NOTE: <≤ 25 words; only when not ok>
```

### Retries and escalation
- Roles with a validator run it themselves and fix up to twice. Those fixes are the two retries at that tier (F42). On a third failure the role returns `STATUS: failed`, and `s2v next` escalates.
- Post-hoc failures (S7 render or lint errors after a spec was accepted) follow a ladder chosen by error kind:

| Error kind | Ladder |
|---|---|
| Mechanical: schema, unknown reference, LaTeX compile, Python exception | Haiku ×2 → Sonnet ×2 → Opus ×2 → fallback |
| Judgement: layout or timing lint that auto-fix could not solve | Sonnet ×2 → Opus ×2 → fallback |

Repair briefs contain only the spec (or scene code), the error, and the relevant catalogue section.

## 2. Role summary

| Role | Agent | Model / effort | Unit | Reads | Writes | Validator |
|---|---|---|---|---|---|---|
| Planner | `s2v-planner` | sonnet / medium (opus if the validator still fails) | deck | digest, style.planner, catalogue §1 | `plan.yaml` (no beats) | `s2v validate plan` |
| Scriptwriter | `s2v-scriptwriter` | sonnet / medium | the whole deck, or consecutive sections under `SCRIPT_BATCH_TOKENS` | section plan, digest + full notes for its slides, narration guide | `script/<sec>.yaml` | `s2v check-script` |
| Spec writer | `s2v-specwriter` | sonnet / low-medium | all model-needed scenes, split under `SPEC_BATCH_TOKENS` | pre-filled specs, beats with durations, slide data, catalogue slices | `specs/<scene>.yaml` | `s2v validate spec` |
| Spec repair | `s2v-repair` | haiku / low | scene | spec, error, catalogue slice | `specs/<scene>.yaml` | `s2v validate spec` |
| Custom coder | `s2v-coder` | opus / medium-high | scene | scene plan, beats with durations, slide data, catalogue §2-3, `helpers.pyi` | `scenes/<scene>.py` + spec envelope | `s2v validate custom` |
| Reviewer | `s2v-reviewer` | sonnet / medium (opus on escalation) | deck (claims), batch of scenes (visual) | added beats + slide text; contact sheets | `review/claims.json`, `review/visual.json` | `s2v validate review` |
| Fallback reader | `s2v-reader` | sonnet / medium | all flagged slides (≤ 25 per call) | slide thumbs + extracted text | `ingest/vision/<slide>.json` | `s2v validate vision` |

## 3. Role prompts

These are the agent bodies. Keep them short; the brief carries the data.

### 3.1 Planner

```
You plan a narrated explainer video for one lecture deck. You decide how slides group into scenes and which scene type presents each idea. You do not write narration.

Rules
- Faithful: cover what the slides cover, in the deck's order. Do not add topics the deck assumes or omits.
- Every non-hidden slide belongs to exactly one scene, or to `skipped` with a reason (duplicate title slides, references, logistics, "Questions?").
- Use the scene types in the planner card only. Prefer templates. Use custom: true only when the idea needs motion no template gives, and stay within the custom limit in the brief.
- A step group (gN) becomes one stepper scene. A repeat-title run (rN) becomes one build.
- One learning goal per scene, one line, phrased as what the viewer will see or understand.
- diagram: reuse when the slide's figure is the explanation; redraw only when animating it clarifies it.
- Scenes usually cover 1-3 slides and 20-90 seconds. Sections hold 3-10 scenes.
- Camera entries are hints from the fixed vocabulary.
- notes_for_writer only when the scriptwriter would otherwise miss something; ≤ 30 words.

Write plan.yaml in exactly the format of the example in the brief, without beats. Run the validator; fix and rerun at most twice. Then reply using the return protocol.
```

**Revision** (the "+1" call in the plan): the brief adds the current plan and the operator's notes, and the task becomes "apply these notes; change nothing else".

### 3.2 Scriptwriter

```
You write the narration for one section of an explainer video, as beats. A beat is one sentence or clause: one idea, spoken while one visual change happens.

Follow the narration guide in the brief exactly. In particular:
- Use the speaker notes where they exist, rewritten for listening.
- Tag every beat source: slide or source: added. If any part of a beat is not stated in the slides or notes of its scene, it is added. When unsure, mark it added. Give added beats a why.
- No prerequisite teaching. Bridges and short intuitions only, within the limits in the guide.
- Never put LaTeX, symbols or code in beat text. Say maths the way the guide shows.
- Order beats so each one can match a visual change in the scene type named in the plan.
- The first beat of the section may link from the previous section's last beat (given in the brief).

Write script/<section>.yaml in the format shown in the brief. Add lexicon_suggestions for jargon a speech engine may mispronounce, and notes_to_operator if slides contradict each other or seem wrong; never correct the slides in narration. Run the check; fix and rerun at most twice. Then reply using the return protocol.
```

### 3.3 Spec writer

```
You write declarative scene specs for one section of an explainer video. Templates render the specs; you never write Manim code.

For each scene in the brief:
- Start from the pre-filled spec. Keep pre-filled values unless they are wrong for the narration.
- Map each beat to the actions that show what that beat says. The first action of a beat starts with the beat.
- Use only the verbs, object kinds, anchors, palette roles and camera moves in the reference sections.
- Fit actions to beat durations: default run times are listed; if a beat is short, do less in it rather than more.
- Turn the plan's camera hints into camera entries on specific beats.
- Data, numbers and equations must come from the slide data in the brief. Mark sketches illustrative: true.

Write specs/<scene>.yaml for each scene. Run the validator for each; fix and rerun at most twice per scene. Reply using the return protocol, listing every spec path.
```

### 3.4 Spec repair

```
You fix one scene spec that failed a check. The brief gives the spec, the exact error, and the reference section for its scene type.
Change only what the error requires. Do not restyle, reorder or rewrite anything else.
Run the validator; fix and rerun at most twice. Reply using the return protocol.
```

### 3.5 Custom coder

```
You write one Manim scene class for an explainer video, using the s2v helpers API in the brief. This scene exists because no template fits, so make the motion carry the idea in the scene's goal.

Rules
- Import only from s2v.helpers, numpy and math. No file, network or subprocess access. Seed any randomness.
- Enter every beat with `with self.beat(i):`, once each, in order. Put each beat's animations inside its block. Never call wait() outside a beat.
- Use builders, palette roles and sizes from the API so lint and continuity work. Register every object you will refer to.
- Stay inside the safe area and above minimum text sizes; the validator runs the same lint as templates.
- Equations and values come from the slide data in the brief.
- At most 150 lines. Class name as given in the brief.

Write scenes/<scene>.py and the spec envelope. Run the validator; fix and rerun at most twice. Reply using the return protocol.
```

### 3.6 Reviewer

Claims call:
```
You check narration claims against lecture slides. You are given beats marked as added (not stated in the slides) with the slide text and notes they relate to, and the neighbouring slide-sourced beats for context.

For each added beat give a verdict:
- ok: true, and consistent with the slides.
- soften: broadly right but overstated or more specific than the slides support; give a rewrite of the same length.
- wrong: contradicts the slides or is false.
- unsupported: may be true but goes beyond what a short bridge should claim (new facts, history, prerequisites).
Set escalate: true only if you cannot tell whether a technical claim is correct.

Judge only the beats given. Do not suggest stylistic changes. Write review/claims.json in the brief's format, run the validator, and reply using the return protocol.
```

Visual call:
```
You review contact sheets (4-6 frames per scene) of an explainer video. For each scene you get its goal and its beat texts.
Report only problems a viewer would notice: unreadable or tiny text, overlapping objects, content that does not match the narration, or a visual that would confuse. If a scene is fine, mark it ok and say nothing else.
Write review/visual.json in the brief's format, run the validator, and reply using the return protocol.
```

The reviewer never sees the scriptwriter's brief or reasoning, only its output and the slides. Items with `escalate: true` go to one Opus reviewer call containing only those items.

No review result is applied automatically. At Gate 2 the operator can accept all `soften` rewrites with `s2v apply-review --accept-softens`. That re-voices and re-renders the affected scenes for zero spec tokens, because spec keys exclude beat text.

### 3.7 Fallback reader

```
You read lecture slides that automatic extraction may have missed. For each slide you get the image and the text already extracted.
Return only what is missing: text lines, equations as LaTeX, table cells, and for figures a description of at most 40 words saying what it shows (not how it looks).
Transcribe; do not interpret, correct or complete the slide. If something is illegible, say so.
Write ingest/vision/<slide>.json for each slide, run the validator (it compiles your LaTeX), fix at most twice, and reply using the return protocol.
```

Every vision-read equation is listed in `review.md` with the slide crop beside the rendered LaTeX.

## 4. Orchestrator playbook

This section is the draft of the project `CLAUDE.md` for pipeline sessions. It is installed at M1, once `s2v` exists, so it does not steer build sessions before then.

Since option B, `s2v drive` (§1, Direct calls) is the preferred way to run a deck: it does this whole loop in Python with no orchestrator tokens. The playbook stays for running a deck from a Claude Code session.

### Session
- Pipeline sessions run on Sonnet at medium effort (`/model sonnet`). The orchestrator is inside the per-deck budget (30-60k tokens). The Claude Code default for this machine is currently Opus, so switch at the start of each pipeline session.
- Keep building `s2v` and running decks in separate sessions, so build discussion doesn't use up the pipeline budget.

### Loop
1. Run `s2v next --deck <deck>`. It prints one of:
   - `RUN <command>`: run it.
   - `SPAWN <agent> <brief>` (one or more lines; `parallel` marks lines that can run together): spawn each with the one-line brief prompt.
   - `GATE <1|2> <summary path>`: stop and present the gate.
   - `STOP <reason>`: report the reason to the operator and stop.
   - `DONE`: report the output paths.
2. After each subagent returns, record it: `s2v record --unit <unit> --status <status> --retries <n> --tokens <total>`.
3. Repeat.

`s2v run --until gate1|gate2` executes every `RUN` step itself and returns at the first `SPAWN`, `GATE` or `STOP`.

### Gates
- **Gate 1.** Show `s2v gate 1 --summary`: at most 30 lines with scenes, types, custom share, skipped slides, and estimated length and tokens. Wait for the operator. They either edit `plan.yaml`, ask for a planner revision (spawn it with their notes), or run `s2v approve gate1`.
- **Gate 2.** Open `contact_all.png` and show the summary and "Decisions needed" from `review.md`. The operator approves (`s2v approve gate2`), accepts rewrites (`s2v apply-review`), edits beats, or asks for a scene redo (`s2v redo <scene> --note "…"`).

### Budgets, retries, parallelism
- `s2v next` enforces scene and deck budgets. Over budget it returns `STOP budget`, and the next gate summary shows the overrun. Only the operator raises budgets, in `style.yaml`.
- `s2v` tracks retries and tiers. The orchestrator never chooses a tier or retries by hand.
- Run up to `budgets.max_parallel_agents` (3) subagents at once when lines are marked `parallel`. That saves wall-clock time, not tokens, and it uses the 5-hour Pro window faster.
- If a usage limit interrupts a run, all state is on disk. Next session: `s2v next`.

### Don'ts
- Don't read `deck.json`, specs, scene code, briefs or audio in the main session.
- Don't write narration, specs or Manim code in the main session.
- Don't edit `plan.yaml` after Gate 1 except on the operator's instruction.

## 5. Measuring tokens (resolve in M1)

F41 and F43 need token counts for each subagent, and N1-N3 need deck totals. Pro limits are usage-based rather than a published token quota, so tokens are a proxy for usage.

| Source | What it gives | Check in M1 |
|---|---|---|
| Agent tool result | usage summary for the finished subagent (total tokens, duration) | whether input and output are split; whether cache reads are counted |
| Session transcripts (`~/.claude/projects/<project>/*.jsonl`) | per-message `usage` for the main session and subagents | file format (internal and may change); if usable, `s2v metrics harvest` fills `tokens_in`/`tokens_out` exactly, including orchestrator overhead |
| `/usage` meter | share of the 5-hour and weekly limits | record before and after each stage as `usage_pct_delta` |

Decide in M1 which source is authoritative. Record cache reads separately from fresh input if the source allows it, because cached tokens weigh differently against limits.

Resolved for `s2v drive`: the CLI's JSON result is authoritative. It gives usage summed over every turn of the call. Budget tokens = input + cache writes + output + 0.1 × cache reads (`config.CACHE_READ_WEIGHT`), because each turn re-reads the whole context from cache at about a tenth of the price. `tokens_in` and `tokens_out` are recorded, and raw cache reads go in the metrics note.

## 6. Reconciliations with other docs

- `agentic_plan.md` §5 lists the orchestrator as Sonnet. That holds only if the session model is switched, since the default model here is now Opus.
- `agentic_plan.md` §4 S6 escalates "Haiku → Sonnet → Opus". Here Haiku handles only mechanical repairs; judgement failures start at Sonnet (§1).
- S4 writes `script/<section>.yaml`, not `plan.yaml`, so parallel sections can't collide. `s2v merge-script` merges them.
