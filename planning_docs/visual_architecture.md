# Visual Architecture

Diagrams of the runtime architecture in `roles.md`, with `agentic_plan.md` §3-§5 and `data_contracts.md` for context. §1 is plain text and reads anywhere. The rest are Mermaid, which renders on GitHub and in editors with a Mermaid preview.

Colour key for the Mermaid diagrams:

| Colour | Meaning |
|---|---|
| Blue | Claude (orchestrator or subagent) |
| Grey | deterministic code (`s2v`, local tools) |
| Amber | human gate |
| Green | the operator |
| White cylinders / parallelograms | files |

## 1. The big picture

```
                        ┌────────────┐
                        │  Operator  │
                        └─────┬──────┘
                              │ approves gates, edits plan and beats
┌─────────────────────────────▼──────────────────────────────┐
│ Claude Code main session = Orchestrator (Sonnet, medium)   │
│ loop: s2v next -> RUN | SPAWN | GATE | STOP | DONE         │
└───────────┬──────────────────────────────────┬─────────────┘
            │ Bash                             │ Agent tool, one-line brief path
┌───────────▼─────────────────┐  ┌─────────────▼─────────────┐
│ s2v CLI (Python)            │  │ Subagents (s2v-*)         │
│ state, budgets, retries,    │  │ planner, scriptwriter,    │
│ briefs, validators, metrics │  │ spec writer, repair,      │
│ runs LibreOffice, Tesseract,│  │ custom coder, reviewer,   │
│ pandoc, Kokoro, Manim,      │  │ fallback reader           │
│ ffmpeg                      │  │                           │
└───────────┬─────────────────┘  └─────────────┬─────────────┘
            │ read / write                     │ read brief, write output
┌───────────▼──────────────────────────────────▼─────────────┐
│ work/<deck>/   files are the only hand-off between parts   │
└────────────────────────────────────────────────────────────┘
```

Three rules shape everything below:
- **Python decides, Claude does.** `s2v` owns state, budgets, retries and escalation. The orchestrator only carries out what `s2v next` prints.
- **Files, not chat.** Subagents start cold and get a one-line prompt pointing at a brief file. They reply in four lines; outputs stay on disk.
- **Code first, model last.** Claude is used only for judgement; every Claude output is checked by a validator before it moves on.

## 2. Components

```mermaid
flowchart TB
    OP(["Operator"])

    subgraph CC ["Claude Code, signed in with Claude Pro"]
        ORCH["Orchestrator<br/>main session · Sonnet · medium"]
        subgraph AG ["Subagents · .claude/agents/s2v-*.md"]
            PL["Planner<br/>Opus · medium"]
            SW["Scriptwriter<br/>Sonnet · medium"]
            SP["Spec writer<br/>Sonnet · low-medium"]
            RP["Spec repair<br/>Haiku · low"]
            CO["Custom coder<br/>Opus · medium-high"]
            RV["Reviewer<br/>Sonnet · medium<br/>Opus on escalation"]
            RD["Fallback reader<br/>Sonnet · medium · vision"]
        end
    end

    subgraph PY ["s2v CLI · Python · deterministic"]
        NEXT["s2v next / run<br/>decides the next step"]
        BRIEF["s2v brief<br/>builds brief files"]
        VAL["s2v validate · check-script · lint"]
        REC["s2v record<br/>state.json · metrics.csv"]
    end

    LT["Local tools<br/>LibreOffice · Tesseract · pandoc<br/>Kokoro · Manim · ffmpeg"]
    WS[("work/deck/<br/>the only hand-off")]

    OP <-->|"gates, edits"| ORCH
    ORCH -->|"Bash"| NEXT
    ORCH -->|"Bash"| REC
    ORCH -->|"Agent tool<br/>one-line brief path"| AG
    AG -->|"4-line status"| ORCH
    NEXT --> BRIEF
    NEXT --> LT
    AG -->|"self-check"| VAL
    AG <-->|"read brief<br/>write output"| WS
    PY <--> WS
    LT <--> WS

    classDef claude fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef code fill:#e5e7eb,stroke:#4b5563,color:#111827
    classDef human fill:#dcfce7,stroke:#16a34a,color:#14532d
    classDef file fill:#ffffff,stroke:#6b7280,color:#111827
    class ORCH,PL,SW,SP,RP,CO,RV,RD claude
    class NEXT,BRIEF,VAL,REC,LT code
    class OP human
    class WS file
```

## 3. Pipeline: stages, roles and gates

```mermaid
flowchart LR
    IN[/"deck.pptx / deck.pdf"/] --> S1["S1 ingest<br/>code"]
    S1 -.->|"flagged slides"| RD["Fallback reader"]
    RD -.-> S1
    S1 --> S2["S2 digest<br/>code"]
    S2 --> S3["S3 plan<br/>Planner"]
    S3 --> G1{"Gate 1"}
    G1 -->|"revise"| S3
    G1 -->|"approve"| S4["S4 script<br/>Scriptwriter × sections"]
    S4 --> S5["S5 voice<br/>Kokoro"]
    S5 --> S6["S6 specs<br/>code · Spec writer · Custom coder"]
    S6 --> S7["S7 lint + draft<br/>code"]
    S7 -.->|"failure"| RL["Repair ladder<br/>see §6"]
    RL -.-> S6
    S7 --> S8["S8 review<br/>code + Reviewer"]
    S8 --> G2{"Gate 2"}
    G2 -->|"edit beats or<br/>apply-review"| S5
    G2 -->|"redo scene"| S6
    G2 -->|"approve"| S9["S9 final render<br/>+ assemble"]
    S9 --> OUT[/"video.mp4 · chapters.txt · review.md"/]

    classDef claude fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef code fill:#e5e7eb,stroke:#4b5563,color:#111827
    classDef gate fill:#fef3c7,stroke:#d97706,color:#78350f
    classDef file fill:#ffffff,stroke:#6b7280,color:#111827
    class RD,S3,S4,RL claude
    class S1,S2,S5,S7,S9 code
    class S6,S8 claude
    class G1,G2 gate
    class IN,OUT file
```

S6 and S8 are mixed: code writes specs for `title`, `section_card`, `bullet_build` and `image_reveal`, and runs the maths and lint checks. Claude handles only the remaining scene types and the flagged review items.

## 4. Orchestrator loop

```mermaid
flowchart TD
    A["s2v next --deck d"] --> B{"what does it print?"}
    B -->|"RUN cmd"| C["run the command"]
    C --> A
    B -->|"SPAWN agent brief"| D["spawn subagent(s)<br/>up to 3 if marked parallel"]
    D --> E["s2v record<br/>status · retries · tokens"]
    E --> A
    B -->|"GATE n"| F["show the gate summary<br/>wait for the operator"]
    F --> A
    B -->|"STOP reason"| G["report the reason, stop"]
    B -->|"DONE"| H["report output paths"]

    classDef claude fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef code fill:#e5e7eb,stroke:#4b5563,color:#111827
    classDef gate fill:#fef3c7,stroke:#d97706,color:#78350f
    class A,C,E code
    class B,D,G,H claude
    class F gate
```

`s2v run --until gate1|gate2` runs every `RUN` step itself and hands back at the first `SPAWN`, `GATE` or `STOP`. Budgets are enforced inside `s2v next`, so going over budget shows up as `STOP budget`.

## 5. One subagent call

```mermaid
sequenceDiagram
    autonumber
    participant O as Orchestrator
    participant S as s2v
    participant A as Subagent
    participant W as work/deck
    O->>S: s2v next
    S->>W: write briefs/role__unit.md
    S-->>O: SPAWN s2v-role + brief path
    O->>A: Brief: work/deck/briefs/role__unit.md
    A->>W: read brief
    A->>W: write output file
    loop at most 2 fixes
        A->>S: s2v validate
        S-->>A: pass or errors
    end
    A-->>O: STATUS · OUTPUT · RETRIES · NOTE
    O->>S: s2v record (status, retries, tokens)
    S->>W: update state.json and metrics.csv
```

The orchestrator never opens the brief or the output. Its context only grows by the one-line prompt, the four-line reply and the `s2v` command output.

## 6. Retries and escalation

The first attempt by any role includes up to two self-validation fixes. These diagrams cover failures found later, when S7 renders or lints a scene.

```mermaid
flowchart LR
    F(["S7 failure"]) --> K{"error kind"}
    K -->|"mechanical<br/>schema · reference<br/>LaTeX · exception"| H["Haiku ×2"]
    H --> S1["Sonnet ×2"]
    S1 --> O1["Opus ×2"]
    O1 --> FB["fallback_slide<br/>slide image + narration"]
    K -->|"judgement<br/>layout or timing lint"| AF["auto-fix<br/>scale · reflow · move action"]
    AF --> S2["Sonnet ×2"]
    S2 --> O2["Opus ×2"]
    O2 --> FB
    H & S1 & O1 & AF & S2 & O2 -.->|"passes"| OK(["back to S7 render"])

    classDef claude fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef code fill:#e5e7eb,stroke:#4b5563,color:#111827
    class H,S1,O1,S2,O2 claude
    class F,K,AF,FB,OK code
```

There is never a third try at the same tier, and the video always completes: the worst outcome for a scene is `fallback_slide`, which is listed in `review.md`.

## 7. What each role reads and writes

Roles read only their brief. The left side shows which sources `s2v brief` slices into each brief.

```mermaid
flowchart LR
    subgraph SRC ["Sources sliced into briefs"]
        DIG[("digest.md")]
        DJ[("deck.json<br/>notes · LaTeX · tables · boxes")]
        PLAN[("plan.yaml")]
        DUR[("durations.json")]
        DOCS[("scene_catalogue.md<br/>narration_guide.md<br/>helpers.pyi")]
        IMG[("slide thumbs<br/>contact sheets")]
    end

    subgraph ROLES ["Roles"]
        PL["Planner"]
        SW["Scriptwriter"]
        SP["Spec writer / repair"]
        CO["Custom coder"]
        RV["Reviewer"]
        RD["Fallback reader"]
    end

    subgraph OUT ["Outputs"]
        O1[("plan.yaml<br/>scenes, no beats")]
        O2[("script/sec.yaml<br/>beats")]
        O3[("specs/scene.yaml")]
        O4[("scenes/scene.py")]
        O5[("review/claims.json<br/>review/visual.json")]
        O6[("ingest/vision/slide.json")]
    end

    DIG --> PL
    DOCS -->|"planner card"| PL
    PL --> O1

    PLAN --> SW
    DIG --> SW
    DJ -->|"full notes"| SW
    DOCS -->|"narration guide"| SW
    SW --> O2

    PLAN --> SP
    DUR --> SP
    DJ --> SP
    DOCS -->|"catalogue slices"| SP
    SP --> O3

    PLAN --> CO
    DUR --> CO
    DJ --> CO
    DOCS -->|"helpers.pyi"| CO
    CO --> O4

    PLAN -->|"added beats only"| RV
    DJ -->|"slide text"| RV
    IMG -->|"contact sheets"| RV
    RV --> O5

    IMG -->|"slide thumbs"| RD
    DJ -->|"extracted text"| RD
    RD --> O6

    SWB["scriptwriter brief<br/>and reasoning"] --x|"never sees"| RV

    classDef claude fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef file fill:#ffffff,stroke:#6b7280,color:#111827
    class PL,SW,SP,CO,RV,RD claude
    class DIG,DJ,PLAN,DUR,DOCS,IMG,O1,O2,O3,O4,O5,O6,SWB file
```

`s2v merge-script` merges `script/<section>.yaml` into `plan.yaml`. Separate files per section let scriptwriters run in parallel without overwriting each other.

## 8. Gates

```mermaid
flowchart TD
    subgraph GATE1 ["Gate 1 · after S3"]
        A1["s2v gate 1 --summary<br/>scenes · types · custom share<br/>skipped slides · est. length and tokens"] --> B1{"Operator"}
        B1 -->|"edit plan.yaml"| A1
        B1 -->|"ask for revision"| C1["Planner revision<br/>with operator notes"]
        C1 --> A1
        B1 -->|"s2v approve gate1"| D1(["S4 script"])
    end

    subgraph GATE2 ["Gate 2 · after S8"]
        A2["contact_all.png<br/>+ review.md decisions"] --> B2{"Operator"}
        B2 -->|"apply-review --accept-softens<br/>or edit beats"| C2(["re-voice S5<br/>then re-render, 0 spec tokens"])
        B2 -->|"redo scene --note"| D2(["S6 for that scene"])
        B2 -->|"s2v approve gate2"| E2(["S9 final render"])
    end

    classDef claude fill:#dbeafe,stroke:#2563eb,color:#1e3a8a
    classDef code fill:#e5e7eb,stroke:#4b5563,color:#111827
    classDef human fill:#dcfce7,stroke:#16a34a,color:#14532d
    class C1 claude
    class A1,A2,D1,C2,D2,E2 code
    class B1,B2 human
```

Gate 1 approval is tied to a hash of the plan without its beats. Editing beats later keeps the approval; changing scenes, slides, types or order asks for re-approval.
