# Scene Catalogue and Spec Reference

Companion to `agentic_plan.md` §6 (Scene Spec) and requirements F22-F30. Catalogue version 0.1 (draft). It becomes `template_version` 1.0.0 when M3 ships.

## 0. Who reads what

This file is a runtime input as well as a design doc. `s2v brief` slices it by heading and pastes the slices into subagent briefs, so heading names (`### type: <name>`) must stay stable, and every extra word costs tokens on every call that includes it.

| Reader | Sections | When |
|---|---|---|
| Planner (S3) | §1 planner card only | once per plan |
| Spec writer (S6) | §2, §3, §4, plus the §5 section of each type in its batch | once per section |
| Custom coder | §2, §3, §7 | once per custom scene |
| Templates, lint, validators (code) | all; numbers here are the defaults in `style.yaml` and `s2v/templates/` | build time |

## 1. Planner card

| Type | Use when | Avoid when | Slides per scene | Spec written by | v1 |
|---|---|---|---|---|---|
| `title` | first scene of the deck | | 1 | code | Must |
| `section_card` | start of a deck section (agenda item, new heading) | between ordinary scenes | 0-1 | code | Must |
| `bullet_build` | text slides: lists, definitions, short claims | > 2 pages of bullets; diagram-led slides | 1-2 | code | Must |
| `image_reveal` | the slide's own figure carries the meaning and redrawing adds nothing | the figure is simple and animating it would help (use `diagram`/`plot`) | 1 | code (+ Sonnet low to pick regions if ambiguous) | Must |
| `equation_derivation` | one equation built up term by term, or a chain of 2-6 equations | > 6 lines; equations that only make sense with a graph | 1-3 | code pre-fill + Sonnet | Must |
| `stepper` | algorithm walkthroughs; a step group (`gN` in the digest) | one static pseudocode slide (use `bullet_build` or `image_reveal`) | 2-10 | code pre-fill + Sonnet | Must |
| `table_build` | tables up to 6 rows × 5 columns | larger tables (use `image_reveal` with zoom) | 1 | code pre-fill + Sonnet | Should |
| `plot` | function curves, data series, boundaries, anything on axes | charts whose data cannot be recovered (use `image_reveal`) | 1-2 | Sonnet | Should |
| `diagram` | redrawn block diagrams, node-edge graphs, flowcharts, up to 12 nodes | dense figures (use `image_reveal`) | 1 | Sonnet | Should |
| `comparison` | two things side by side: A vs B, before/after, pros/cons | more than two columns (use `table_build`) | 1-2 | Sonnet | Should |
| `custom` | no type above fits and the idea needs motion to land | as a default for "nicer" visuals | 1-2 | Opus | Must |

Planner rules:
- Every non-hidden slide is in exactly one scene, or in `skipped` with a reason.
- `diagram: reuse | redraw | none` per scene. `redraw` means `plot`, `diagram` or `custom`.
- `custom` scenes ≤ 10% of scenes (`style.yaml: planner.custom_max_fraction`).
- Camera hints use the §3 vocabulary only.
- `fallback_slide` is assigned by the pipeline, never by the planner.

## 2. Frame, layout and style

**Frame.** Manim default 16:9: 14.222 × 8 units, origin at centre. At the default 720p, 1 unit = 90 px (135 px at 1080p). Sizes are in frame units, so they hold at any resolution.

**Safe area.** Inset `margin_x` 0.6 and `margin_y` 0.4, giving x ∈ [-6.51, 6.51], y ∈ [-3.6, 3.6]. Nothing visible may leave it.

**Anchors** (boxes as x0, y0, x1, y1 in units). Used by `position`, `move` and layout presets.

| Anchor | Box | Use |
|---|---|---|
| `title` | (-6.51, 2.75, 6.51, 3.6) | scene or slide title |
| `body` | (-6.51, -2.8, 6.51, 2.55) | main content |
| `left` | (-6.51, -2.8, -0.15, 2.55) | left column |
| `right` | (0.15, -2.8, 6.51, 2.55) | right column |
| `caption` | (-6.51, -3.6, 6.51, -2.95) | labels, small notes |
| `full` | the safe area | images, diagrams that need everything |

**Sizes** (Manim `font_size`). Effective size = `font_size` × camera zoom, where zoom = 14.222 / current frame width.

| Role | Default | Minimum (lint) |
|---|---|---|
| `title` | 44 | 36 |
| `body` | 34 | 28 |
| `equation` | 40 | 30 |
| `label` | 28 | 24 |
| `caption` | 24 | 22 |

Minimums are starting values. Calibrate in M3: check legibility on a 13" laptop and on a phone at 720p, then fix the numbers here and in `style.yaml`.

**Colour.** Specs name palette roles (`text`, `muted`, `accent1`..`accent5`, `highlight`), never hex. The schema rejects hex values.

**Density.** Body text wraps at 52 characters per line. At most 60 words and 6 bullets visible at once.

**Fonts.** Text in `fonts.text` (default Helvetica Neue, ships with macOS), code in `fonts.mono` (Menlo), maths in LaTeX Computer Modern.

## 3. Camera vocabulary

Every scene is a `MovingCameraScene`. Camera entries: `{beat: <index>, move: <MOVE>, target: <object id | anchor>, run_time: <s>}`. A move starts at the start of its beat and runs alongside the beat's first action.

| Move | Effect | Default run_time | Target |
|---|---|---|---|
| `WIDE` | frame back to the full 14.222 × 8 at origin | 1.5 (0 on beat 0) | none |
| `CLOSE-UP` | instant reframe to target bbox × 1.5 padding | 0 | required |
| `PUSH IN` | animated move to the CLOSE-UP framing | 2.0 | required |
| `PULL BACK` | animated move to WIDE, or to target's framing if given | 2.0 | optional |
| `PAN` | animated move of the centre to target, width unchanged | 1.5 | required |
| `CUT` | instant change to WIDE, or to target's framing | 0 | optional |

Rules:
- Frame width never below 5 units (max zoom 2.84×). Raster images: max zoom 2.5× (slide PNGs are 300 dpi; see `data_contracts.md`).
- At most one camera move per beat.
- Lint re-checks off-frame and minimum size against the camera frame at the end of every beat.

## 4. Spec format

### Envelope (all types)

| Field | Type | Notes |
|---|---|---|
| `schema_version` | int | 1 |
| `scene` | scene id | must match `plan.yaml` |
| `type` | catalogue type | |
| `slides` | int[] | source slides |
| `layout` | string | optional preset for the type (§5) |
| `continuity` | `{uses: [{scene, object, as}], keep: [ids]}` | `uses` imports another scene's final-state object instead of rebuilding it; `keep` marks objects later scenes may import |
| `camera` | list | §3 |
| `objects` | list | common keys below, type keys in §5 |
| `beats` | list of `{id, do: [actions]}` | code adds each beat's `text` as a comment-field for readability; it is ignored on input |

Object common keys: `id`, `kind` (`text`, `bullets`, `tex`, `image`, `table`, `axes`, `graph`, `points`, `node`, `edge`, `code`, `shape`, `group`), `position` (anchor name, `{next_to: id, dir: UP|DOWN|LEFT|RIGHT, buff: 0.3}`, or `{at: [x, y]}`), `color` (palette role), `size` (size role).

Action form: `{<verb>: <args>}` with optional `with_prev: true` (start together with the previous action), `at: 0..1` (start at that fraction of the beat; not allowed on a beat's first action), `run_time: <s>`.

### Verbs

| Verb | Args | Manim | Default run_time (s) | Min (s) |
|---|---|---|---|---|
| `write` | `target` | `Write` (text, tex), `Create` (shapes) | 0.6 + 0.03 × chars, max 2.5 | 0.5 |
| `fade_in` | `target`, `shift` | `FadeIn` | 0.8 | 0.3 |
| `fade_out` | `target` (id or list) | `FadeOut` | 0.6 | 0.3 |
| `highlight` | `target`, `style: box\|underline\|color`, `color`, `label` | `SurroundingRectangle` / `Underline` / colour change; label placed below target | 0.8 | 0.4 |
| `unhighlight` | `target` | removes highlight | 0.4 | 0.2 |
| `indicate` | `target`, `style: pulse\|circle` | `Indicate` / `Circumscribe` | 1.0 | 0.5 |
| `transform` | `from`, `to`, `mode: match\|replace` | `TransformMatchingTex` / `ReplacementTransform` | 1.5 | 0.7 |
| `move` | `target`, `to`, `scale` | `.animate.move_to` | 1.0 | 0.4 |
| `zoom_image` | `target`, `region` (region id or `[x0,y0,x1,y1]` fractions) | camera move + dim outside region | 1.5 | 0.8 |
| `reveal` | `target`, `part: item:N\|row:N\|col:N\|cell:[r,c]\|line:N\|side:left\|right` | `FadeIn` of the sub-part | 0.6 | 0.3 |
| `step` | `target` (stepper), `to` (step number) | stepper transition (§5) | 1.2 | 0.6 |
| `plot` | `target` (graph id) | `Create` | 2.0 | 0.8 |
| `connect` | `target` (edge id) | `GrowArrow` / `Create` | 0.8 | 0.4 |
| `set_value` | `target` (tracker or value label), `value` | `ValueTracker` animate / label transform | 1.0 | 0.4 |
| `clear` | `keep: [ids]` | `FadeOut` of everything else | 0.6 | 0.3 |
| `hold` | none | explicit wait for the rest of the beat; documents intent | rest of beat | |

### Timing fit (code, S7)

For a beat of duration `d` (from `durations.json`, excluding the pause):
1. Actions run in listed order; `with_prev` runs alongside the previous action; `at: f` starts at `f × d`.
2. `T` = length of the action timeline at default run times.
3. If `T ≤ d`: play at defaults, then `wait(d − T + beat_pause)`.
4. If `T > d`: scale every run time by `d / T`. If any falls below its minimum, raise timing error **T1**.
5. A beat with actions starts its first action at the beat's start (the 0.2 s sync criterion). Violations raise **T2**.
6. Audio is never stretched. Each scene ends with `scene_tail` (default 0.6 s) of hold.

Auto-fix for T1: move trailing actions into the next beat if it has slack; otherwise return the error to the spec writer.

## 5. Scene types

### type: title
Built by code from `deck.json`. Objects: `title` (deck title, max 70 chars, wraps to two lines), `subtitle` (course or lecture line, optional). Beats: usually 1-3 (`write` title, `fade_in` subtitle, `hold`).

### type: section_card
Built by code. Objects: `heading`, optional `index` ("Part 2 of 5"). Previous scene content is cleared at beat 0. Centred preset. 1-2 beats.

### type: bullet_build
Built by code. Object `kind: bullets`: `{title, items: [{id, text, level: 0|1}]}`. Item text is plain with inline maths as `$...$`.
- Pre-fill: items are the slide's bullets verbatim (code never summarises).
- Overflow: > 6 items or > 60 words splits into pages with a `clear` between them. More than 2 pages is a lint warning to re-plan.
- Beat mapping: beat *i* reveals item *i* when counts match; otherwise code matches beats to items by word overlap.
- Verbs: `reveal item:N`, `highlight`, `indicate`, `fade_out`, `clear`.
- Limits: 6 items per page, nesting depth 1.

### type: image_reveal
Built by code. Objects: `image` with `source: slide:<n> | image:<id>`, `full: true|false`, and `regions: [{id, box}]` where `box` is an element id from `deck.json` or `[x0,y0,x1,y1]` fractions (origin top-left).
- Pre-fill: regions come from `deck.json` element boxes (PPTX shapes, PDF text blocks).
- Beat → region mapping: code, by text overlap between beat and region text. Sonnet (low effort) only when the top two scores are within 10%.
- Verbs: `fade_in`, `zoom_image`, `highlight` (box drawn on region), `indicate`, `move`.
- Limits: ≤ 4 zooms per scene; regions narrower than 5% of image width are rejected (would need more than the max zoom).

### type: equation_derivation
Objects: one or more `tex` lines:
```yaml
- id: eq
  kind: tex
  latex: 'v_{i,t+1} = \alpha v_{i,t} + \beta(p_{i,t}-x_{i,t}) + \gamma(l_{i,t}-x_{i,t}) + \delta(g_t-x_{i,t})'
  parts:
    - {id: lhs, tex: 'v_{i,t+1} ='}
    - {id: term_inertia, tex: '\alpha v_{i,t}'}
    - {id: plus1, tex: '+'}
    - {id: term_cognitive, tex: '\beta(p_{i,t}-x_{i,t})'}
    - …
  sympy: null        # optional SymPy expression for the S8 maths check
```
- `parts` are passed to `MathTex` as separate arguments, so each is addressable. Validation: the concatenated parts equal `latex` (whitespace-insensitive) and every part is brace-balanced.
- Layouts: `stack` (lines appear one under another, aligned on `=`; max 4 visible) or `replace` (each line transforms into the next in place).
- Pre-fill (code): LaTeX from `deck.json`, split at top-level `=`, `+`, `-`, with generic part ids.
- Sonnet decides: meaningful part grouping and semantic ids, line order, what to highlight per beat, labels.
- S8 maths check: when consecutive lines both carry `sympy`, SymPy checks equivalence (F32).
- Verbs: `write`, `transform`, `highlight` (with `label`), `indicate`, `fade_in`, `fade_out`, `move`.

### type: stepper
For algorithm walkthroughs built from a step group.
```yaml
- {id: algo, kind: code, lines: ["for each particle i:", "  update v_i", …]}
- {id: state, kind: table, columns: [t, x, v, pbest]}   # or kind: axes for a plot state
steps:
  - {n: 1, line: 0, state: {t: 0, x: 2.0, v: 0.5, pbest: 2.0}}
  - {n: 2, line: 1, state: {…}}
check: {init: {…}, update: "x + v", tol: 1e-6}   # optional NumPy re-simulation (F32)
```
- Layout: code on `left`, state on `right`.
- Pre-fill (code): one step per slide in the group, from the text diff; pseudocode lines and values parsed from slide text where possible.
- Sonnet: fills gaps in the step → line mapping and picks which variables to show. Values must come from the slides; if a slide shows none, the state panel shows symbols, not invented numbers.
- `step` highlights the active line and transforms the state panel to that step.
- Limits: ≤ 14 code lines visible, ≤ 12 steps per scene (split the scene beyond that), ≤ 8 state variables.

### type: table_build
Object `kind: table`: `{header: [...], rows: [[...]], tex_cells: false}`.
- Pre-fill from `deck.json` tables. Sonnet picks reveal order (rows, columns, or all then highlight).
- Verbs: `reveal row:N|col:N|cell:[r,c]`, `highlight`, `indicate`.
- Limits: ≤ 6 × 5 cells, ≤ 6 words per cell.

### type: plot
```yaml
- {id: ax, kind: axes, x_range: [-3, 3, 1], y_range: [0, 9, 3], x_label: 'x', y_label: 'f(x)'}
- {id: f, kind: graph, axes: ax, fn: 'x**2', domain: [-3, 3], color: accent1}
- {id: pts, kind: points, axes: ax, data: [[0, 0], [1, 1]]}
- {id: dot, kind: tracker, axes: ax, on: f, var: x, from: -2, to: 0}
illustrative: false
```
- `fn` is parsed with SymPy `parse_expr` and `lambdify`. Never `eval`.
- Numerical data must come from the slides. A sketch that mirrors a sketch on the slide is allowed with `illustrative: true`; illustrative plots are listed in `review.md`.
- Verbs: `write` (axes), `plot`, `fade_in` (points), `set_value` (tracker), `highlight`, `indicate`, `move`.
- Limits: ≤ 4 graphs, ≤ 200 points.

### type: diagram
```yaml
- {id: n_input, kind: node, label: 'Input', shape: box}
- {id: e1, kind: edge, from: n_input, to: n_hidden, directed: true, label: null}
layout: auto      # auto | tree | rows | grid | manual (then each node has pos: [x, y])
```
- `auto` and `tree` use Manim `Graph` layouts (networkx, already a Manim dependency).
- Verbs: `fade_in` / `write` (nodes), `connect` (edges), `highlight`, `indicate`, `move`, `transform` (node label).
- Limits: ≤ 12 nodes, ≤ 20 edges, ≤ 4 words per label.

### type: comparison
Objects: `left` and `right`, each `{heading, items}` (bullets) or `{heading, ref: <object id>}` (tex or image); `divider: true`.
- Verbs: `reveal side:left|right`, `reveal item:N` on a side, `highlight`, `connect` (link matching items).
- Limits: ≤ 5 items per side.

### type: custom
Envelope plus `class: <ClassName>` and `brief: <≤ 80 words on what the motion must show>`. Code lives in `scenes/<scene>.py`. See §7.

### type: fallback_slide
Pipeline only. Slide PNG fitted to the safe area, slow push from width 14.22 to 13.5 across the scene. If beat → region mapping exists (as in `image_reveal`), each beat highlights its region. Assigned after the retry ladder is exhausted (F28).

## 6. Lint rules

Lint runs templates in a `LintScene` where `play()` applies each animation's end state instantly (no frames rendered) and checks the scene graph at the end of every beat. Zero tokens, seconds per scene.

| Rule | Check | Severity | Auto-fix (in order) |
|---|---|---|---|
| L1 `off_frame` | visible mobject bbox leaves the safe area of the current camera frame (tolerance 0.05) | error | scale the group down (not below 0.85×), then reflow |
| L2 `overlap` | two visible text/tex/image bboxes intersect > 3% of the smaller, unless attached (label, highlight, parent/child) | error | reflow preset, then nudge along preset axis |
| L3 `text_size` | effective size below the role minimum | error | split across pages (bullets), `stack` → `replace` (equations), else return |
| L4 `density` | > 60 words or > 6 bullets visible | warning | |
| L5 `idle` | > 8 s with no visual change | warning | |
| L6 `unknown_ref` | action, camera or continuity refers to a missing id | error | none (schema stage) |
| T1 `overrun` | actions cannot fit the beat even at minimum run times | error | move trailing actions to next beat |
| T2 `late_start` | first action of a beat does not start at the beat start | error | none (schema stage) |
| T3 `fast_camera` | non-CUT camera move shorter than 0.5 s | warning | |

Errors block rendering. Warnings go to `lint/<scene>.json` and select the scene for vision review (S8).

## 7. Custom scenes and `helpers.py`

```python
from s2v.helpers import *          # re-exports manim

class VelocityIntuition(S2VScene):
    def construct(self):
        eq = self.eq("eq", r"v_{i,t+1} = \alpha v_{i,t} + \dots",
                     parts=["lhs", "term_inertia", "rest"])
        with self.beat(0):
            self.play(Write(eq))                       # run time fitted to the beat
        with self.beat(1):
            self.play(self.highlight(eq["term_inertia"], label="inertia"))
```

| API | Purpose |
|---|---|
| `S2VScene(MovingCameraScene)` | loads the `SceneContext` (beats, durations, style, slide paths) that `s2v render` passes in |
| `self.beat(i)` | context manager. Beats must be entered once each, in order. Tracks run time, pads with `wait`, raises `TimingError` on overrun |
| `self.play(...)` | overridden: default run times are compressed to fit the beat as in §4 |
| `self.fit(*anims, share=0.5)` | play using a share of the remaining beat time |
| `self.register(id, mob, role="body")` | names an object for lint, continuity and review |
| `self.text`, `self.eq`, `self.bullets`, `self.slide_image`, `self.axes` | builders that apply style sizes and colours and register the object |
| `self.label(target, s, dir)`, `self.highlight(target, style)` | standard annotations |
| `self.place(mob, anchor)`, `self.fit_to(mob, anchor)` | layout helpers using §2 anchors |
| `self.camera_to(move, target=None)` | §3 vocabulary |
| `self.import_object(scene, id)` | continuity |
| `self.palette.<role>`, `self.sizes.<role>` | style values |

A `helpers.pyi` stub (signatures and one-line docstrings) is what goes into the custom coder's brief, not the source.

Rules, enforced by `s2v validate custom` (AST check plus a lint-mode run):
- Imports: `s2v.helpers`, `numpy`, `math` only. No file, network or subprocess access.
- Seed any randomness.
- Every beat entered exactly once, in order. No `wait()` outside beats.
- Colours and sizes from `self.palette` / `self.sizes`.
- ≤ 150 lines. Class name equals the spec's `class`.

## 8. Versioning and adding types

- `template_version` is semver. A patch (bug fix with identical output) invalidates nothing. A minor bump (visual change) invalidates draft and final clips of the affected types. A major bump (schema change) invalidates specs of the affected types.
- Adding a type requires: a §1 row, a §5 section, a schema, a template, 3 fixtures (`evaluation.md` §3), and a lint pass on all fixtures.

## 9. Reconciliations with other docs

- F23 puts `section_card` in the first five templates; M3 lists `stepper` instead. Both are Must here (`section_card` is trivial). M3's exit criterion should list six templates.
- The "redrawn diagram" row in `agentic_plan.md` §4 S6 is the `diagram` type.
- The §6 example in `agentic_plan.md` used `split: [names]`. It is replaced by `parts: [{id, tex}]` so the split can be checked; the example there has been updated.
