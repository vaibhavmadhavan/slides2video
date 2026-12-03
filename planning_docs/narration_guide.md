# Narration Guide

Companion to requirements F15-F21 and `agentic_plan.md` S4-S5. The scriptwriter reads §1-§6 in full in every brief, so keep those sections short. §7-§8 are for code and the operator.

## 1. Beats and pacing

- A beat is one sentence or clause: one idea, spoken while one visual change happens (or one deliberate hold).
- 6-22 words per beat; hard maximum 30. At Kokoro's default speed that is about 2.5-8 s.
- 3-12 beats per scene; a scene runs 20-90 s.
- Kokoro (`af_heart`, speed 1.0) speaks about 190-200 words per minute (199 measured over 210 beats of the first real deck). A 12-word beat is about 4 s, so give busy visual moments longer beats rather than more short ones.
- Pauses are added by code (0.25 s between beats, 0.6 s at scene end). Do not write "…" or pause markers.

## 2. Writing for the visual

- Write each beat so there is something to show while it plays. If a beat names a term, the spec can highlight that term; if it describes a step, the stepper can advance.
- Describe what appears, in the order it appears. Do not say "as you can see", "on this slide" or "in this video".
- Do not read on-screen lists word for word. Say what the list is for, then let each item land with its own beat in a few words.
- A long equation is described by structure while it is written ("The new velocity is a sum of four terms."), then each term gets its own beat.

## 3. Sources and tags

Every beat has `source` and `slides`:
- `source: slide`: every claim in the beat is stated in the text, notes, equations, tables or figures of the listed slides, possibly reworded.
- `source: added`: anything else, including bridges, intuitions, analogies and examples. When in doubt, mark it added.
- Added beats carry `why`: `bridge` (links two ideas or scenes), `intuition` (plain-language reading of a slide's formula or claim), `example` (a concrete instance), or `restatement` (re-saying a slide term in other words).

Limits, checked by `s2v check-script`:
- Added beats ≤ 30% of a scene's beats and ≤ 15% of the deck's.
- No two `added` beats in a row unless one is a `bridge`.

## 4. Speaker notes

- Use them. They are the lecturer's own explanation and count as `source: slide`.
- Rewrite for listening: split long sentences, put the subject first, drop asides.
- Drop logistics: exams, coursework, "next week", "as I said in the lecture", references to pointing or clicking.
- Keep the lecturer's examples and analogies; they are slide-sourced.
- If notes and slide text disagree, follow the slide and add a `notes_to_operator` entry.

## 5. Bridges, not prerequisites (F17)

The viewer will study these slides next. The video explains what is on them; it does not teach what the deck assumes.

| Allowed | Not allowed |
|---|---|
| One-beat links between scenes: "Now that each particle has a velocity, moving it is the easy part." | Teaching an assumed concept: "Before we go on, recall that a vector has a magnitude and a direction." |
| Restating a slide term plainly: "Inertia here means the particle keeps some of its old velocity." | History or attributions not on the slides: "PSO was introduced in 1995 by…" |
| A short intuition for a formula on the slide (≤ 2 beats per scene): "Beta sets how much a particle trusts its own memory." | New worked examples with numbers that are not on the slides |
| Pointing out a relationship the slides imply: "Notice the last three terms share the same shape." | Proofs, derivations or variants the slides do not contain |
| Recapping at the end what the scenes covered | Correcting the slides in narration (use `notes_to_operator`) |

## 6. Saying maths aloud

Beat text is exactly what is spoken. It must contain no LaTeX, symbols or code. `s2v check-script` rejects `$ \ _ ^ { } = + < > ≤ ≥ ∑ ∫ ∇ ∈` and similar characters.

Principles:
- Refer to maths by meaning first, symbols second: "the new velocity", then "v" if the symbol matters.
- Name a symbol when it is introduced, with its role: "alpha, the inertia weight".
- Read an equation in full only if it is short (about six symbols or fewer): "x becomes x plus v."
- For indices, say what they mean: "particle i's best position", "at the next time step", not "p sub i comma t".

| Written | Say |
|---|---|
| α, β, γ, δ, θ, λ | alpha, beta, gamma, delta, theta, lambda |
| x_i | x i (or "particle i's position") |
| x_{t+1} | x at the next step |
| a / b, \frac{a}{b} | a over b |
| x², x^n | x squared, x to the n |
| √x | the square root of x |
| ∑_i x_i | the sum of x i over all i |
| ∏ | the product of |
| ∫ f dx | the integral of f with respect to x |
| df/dx, ∂f/∂x | the derivative of f with respect to x, the partial derivative of f with respect to x |
| ∇f | the gradient of f |
| ‖x‖ | the norm of x (the length of x) |
| x ∈ S | x in S |
| ≤, ≥, ≠, ≈ | at most, at least, is not equal to, is roughly |
| xᵀ, x̂, x̄, x* | x transpose, x hat, x bar, x star |
| P(A \| B) | the probability of A given B |
| E[X] | the expected value of X |
| argmax_x f | the x that maximises f (lexicon: "arg max") |
| f: X → Y | f maps X to Y |
| O(n log n) | order n log n |
| 0.5, 1e-3 | zero point five, one in a thousand |
| [0, 1] | between zero and one |

Bold or vector notation is not voiced ("the vector x" only when the distinction matters). Matrices are named, not read element by element.

## 7. Pronunciation and lexicon (operator and code)

- `lexicon.yaml` maps words to a respelling (`say`) or Kokoro phonemes (`ipa`), applied whole-word and case-sensitive before synthesis. Deck entries override `config/lexicon.yaml`. Format: `data_contracts.md` §3.7.
- Acronyms: if the lecturer would spell it, respell with spaces ("PSO" → "P S O"); if they'd say it as a word, leave it ("NASA").
- Homographs that TTS gets wrong ("lead", "read" in past tense, "minute" as small): rephrase or add a lexicon entry.
- `s2v voice --check` lists all-caps tokens, words outside the English dictionary, and numbers with units for review before synthesis.
- The scriptwriter proposes `lexicon_suggestions`; the operator merges them. Code never adds lexicon entries on its own.
- Seed the global lexicon in M1 with the test decks' jargon (argmax, ReLU, softmax, Adam, sigmoid, tanh, PSO, and so on), each checked by ear.

## 8. Tone and structure

- Speak to the viewer as "we" for shared steps ("We start with…") and "you" sparingly. Present tense.
- Plain, calm, precise. No hype or filler: "amazing", "simply", "basically", "just" (as a minimiser), "let's dive in".
- At most one rhetorical question per scene.
- Opening scene: one sentence on what the deck covers, from its title and agenda.
- Section cards: one or two beats naming what comes next.
- Closing: a recap of what the scenes covered, ≤ 3 beats, nothing new.

## 9. Checks (`s2v check-script`)

| Check | Rule |
|---|---|
| Length | 6-30 words per beat; warn above 22 |
| Characters | none of the banned maths and code characters (§6) |
| Tags | every beat has `source` and `slides`; added beats have `why` |
| Added share | ≤ 30% per scene, ≤ 15% per deck; no two added in a row unless one is a bridge |
| Slides | every `slides` entry belongs to the beat's scene |
| Scene shape | 3-12 beats; estimated length 20-90 s at the measured wpm |
| Phrases | none of the banned phrases (§2, §8) |

## 10. Example

Scene `velocity_update`, type `equation_derivation`, slide 12. The slide shows the velocity update equation; the notes say each term pulls the particle toward a different target.

```yaml
- text: "Each particle updates its velocity using four ingredients."
  source: slide
  slides: [12]
- text: "First, inertia: alpha times its current velocity."
  source: slide
  slides: [12]
- text: "Inertia here means the particle keeps some of the speed it already has."
  source: added
  why: restatement
  slides: [12]
- text: "Next, beta pulls it back toward its own best position so far."
  source: slide
  slides: [12]
- text: "Gamma pulls it toward the best position among its neighbours."
  source: slide
  slides: [12]
- text: "And delta pulls it toward the best position the whole swarm has found."
  source: slide
  slides: [12]
- text: "Notice the last three terms share the same shape: a target minus where the particle is now."
  source: added
  why: intuition
  slides: [12]
```

Not acceptable for the same scene:
- "v sub i comma t plus one equals alpha v sub i comma t plus…" (reads symbols, not meaning)
- "Recall from linear algebra that subtracting two vectors gives the direction between them." (prerequisite)
- "Kennedy and Eberhart modelled this on flocking birds." (history not on the slides)
