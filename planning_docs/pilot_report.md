# M1 Pilot Report

Template for `evaluation.md` §7. Planned scope: PSO slide 12 (velocity update) as one `equation_derivation` scene, end to end.

Status: **the PSO pilot has not run** (the PSO deck is not in `tests/corpus/` yet). In its place, the first real deck, `lecture-5-decision-trees-2` (43-slide PDF), ran from S1 to Gate 2 on 2026-12-01/02. Numbers below come from that deck unless marked *synthetic*.

| # | Question | Answer |
|---|---|---|
| 1 | Token numbers Claude Code exposes per subagent and per session; authoritative source (`roles.md` §5) | `claude -p --output-format json` returns usage summed over every turn of a call: input, cache writes, cache reads, output. `s2v drive` records these exactly. Budget tokens = input + cache writes + output + 0.1 × cache reads. The Agent tool's "total tokens" (used before 2026-12-02) is a different measure, so the two sets of numbers do not compare one to one. |
| 2 | Is `effort` in subagent frontmatter honoured? Does `tools` accept command patterns? | `s2v drive` passes `--effort` from the frontmatter directly, so it is honoured. Command patterns go in `--allowedTools` (`Bash(s2v validate:*)` …) with `--permission-mode dontAsk`. Commands outside them are refused, not prompted, and appear in the metrics note. |
| 3 | Kokoro wpm at speed 1.0 for the chosen voice; Greek letter names, numbers, acronyms | 199 wpm over 210 beats (783 s of speech). `config.WPM_ESTIMATE` is now 195. Pronunciation not yet checked by ear. |
| 4 | Kokoro leading and trailing silence; trim threshold that removes it cleanly | Not yet checked by ear; A/V sync is measured after the final render (`s2v measure-sync`). |
| 5 | Render time per scene at `-ql` and 720p30; peak memory | Draft renders for the whole deck took 135 s in total (S7, including re-renders after repairs). Voice for 210 beats took 96 s. The final render has not run yet (it follows Gate 2). *synthetic:* 10-15 s scenes take 1.5-2.3 s at `-ql`. |
| 6 | Does the spec format express the scene without awkward workarounds? | Mostly. Two code-written `bullet_build` scenes (`fa_setup`, `fa_with_dt`) render items on top of each other, and lint did not report it; the visual reviewer did. See `status.md` §3. |
| 7 | Actual tokens per stage vs `agentic_plan.md` §7 | See the table below. |

## Tokens per stage, `lecture-5-decision-trees-2`

| Stage | Calls | Tokens | How measured |
|---|---|---|---|
| S1 vision reads (24 slides) | 5 | 109k | Agent tool totals, orchestrator session |
| S3 plan (Opus) | 1 | 28k | Agent tool total |
| S4 scripts `sec02`, `sec03` | 2 | 47k | Agent tool totals (the first `sec01` attempt, 14k, was blocked by a permission prompt) |
| S4 scripts `sec01`, `sec04`-`sec06` | 1 | 97k | `s2v drive`, exact (12 turns, 214k cache reads) |
| S6 spec writer, 5 sections | 1 | 206k | `s2v drive`, exact (25 turns, 657k cache reads) |
| S7 repairs | 6 | 158k | `s2v drive`, exact (18-41k each) |
| S8 review: claims + visual | 2 | 41k | `s2v drive`, exact |
| **Total to Gate 2** | 19 | **699k** | plus orchestrator-session tokens before 2026-12-02, which were not recorded |

What this shows:
- Fixed overhead per call fell from about 20k to about 5k (measured with a one-turn call).
- Long calls are dominated by turns × context: each turn re-reads the whole context. The spec-writer pass spent 25 turns on one context. Briefs now carry their text inline (one turn fewer), and roles have the Edit tool, so a fix is a small edit rather than a full rewrite.
- Not yet measured: a full deck run under the new settings from the start. That is the comparison the "a third of current usage" target needs.

Exit artefacts: `work/lecture-5-decision-trees-2/metrics.csv`, `drive.log`, `review.md`, `contact/contact_all.png`.
