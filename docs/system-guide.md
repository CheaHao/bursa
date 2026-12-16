# How Bursa Screening works

A guide to the whole system, with diagrams: what happens to an annual report from upload to a frozen, re-checkable result, which part of the code does each step, and how every model call, decision and number is recorded.

Updated 16 December 2026, at commit `72724c2`. The diagrams are Mermaid; GitHub renders them, as does VS Code with a Mermaid preview extension. For the reasons behind each decision, see [design decisions](design-decisions.md). For field-level trace and API details, see [observability and evidence](observability-and-evidence.md).

## Contents

1. [What the system does](#1-what-the-system-does)
2. [System context](#2-system-context)
3. [Backend components](#3-backend-components)
4. [The workflow graph](#4-the-workflow-graph)
5. [Assessment lifecycle](#5-assessment-lifecycle)
6. [Upload, run and review: the request flow](#6-upload-run-and-review-the-request-flow)
7. [Node 2: extracting evidence](#7-node-2-extracting-evidence)
8. [Node 3: reviewing every part of the report](#8-node-3-reviewing-every-part-of-the-report)
9. [Node 4: the investigator](#9-node-4-the-investigator)
10. [The second check](#10-the-second-check)
11. [Nodes 5 and 6: human review and the calculation](#11-nodes-5-and-6-human-review-and-the-calculation)
12. [The dossier and offline re-checking](#12-the-dossier-and-offline-re-checking)
13. [The model gateway: Haiku or a local model](#13-the-model-gateway-haiku-or-a-local-model)
14. [Observability: traces, artifacts and the timeline](#14-observability-traces-artifacts-and-the-timeline)
15. [Data model](#15-data-model)
16. [The web interface](#16-the-web-interface)
17. [Testing and verification](#17-testing-and-verification)
18. [Running it locally](#18-running-it-locally)
19. [Glossary](#19-glossary)

---

## 1. What the system does

Bursa Screening reads a Malaysian listed company's annual report (an English digital PDF). It answers one question from the Securities Commission Malaysia's Shariah screening methodology: **is income from non-permissible activities strictly below 5% of group total income?** The answer is one of three:

- **passes** the business-income screen;
- **fails** it;
- **insufficient evidence**, with the reasons listed.

It is not an overall Shariah classification, and it does not do the financial-ratio screen.

Four rules shape everything else:

| Rule | How the system keeps it |
| --- | --- |
| Every figure has evidence | A figure is only accepted if its amount appears in a cited element of the extracted report, with page and position. |
| The model proposes, code checks, a person decides | Model output goes through validated tools; a reviewer accepts, corrects or rejects each figure and treatment. |
| Code does the arithmetic | The ratio is calculated in Python `Decimal` from the reviewer's decisions alone, never by a model. |
| Everything is recorded and re-checkable | Every step has a persisted trace with its input, process and output; results are frozen with hashes and can be replayed offline. |

The whole idea in one picture:

```mermaid
flowchart LR
    PDF["Annual report PDF"] --> X["Extract evidence<br/>(code: pdfplumber + Docling)"]
    X --> C["Review every part<br/>(model, in batches)"]
    C --> I["Investigate income<br/>(model + checked tools)"]
    I --> V["Second check<br/>(model)"]
    V --> H["Person decides<br/>each figure and treatment"]
    H --> F["Calculate and freeze<br/>(code, Decimal)"]
    F --> D["Dossier<br/>(re-checkable offline)"]
    H -. "send back with a note" .-> I
```

## 2. System context

Everything runs on one Windows machine. The only network traffic is to Anthropic, through the LiteLLM gateway, and only when Haiku is selected. With the local model, nothing leaves the machine.

```mermaid
flowchart LR
    subgraph People
        U1["Consumer<br/>checks a report, reads the result"]
        U2["Admin / analyst<br/>inspects evidence, traces, cost"]
    end
    subgraph Local machine
        UI["Web interface<br/>React + PDF.js<br/>:5173"]
        API["Backend<br/>FastAPI + LangGraph worker<br/>:8000"]
        DATA[("data/<br/>SQLite, original PDFs,<br/>hashed artifacts")]
        DOC["Docling layout and<br/>table models<br/>.cache/docling"]
        GW["LiteLLM gateway<br/>:4000, portal /ui"]
        GDB[("Gateway database<br/>Postgres in Docker :5442<br/>.cache/gateway-db")]
        OLL["Ollama<br/>:11434<br/>qwen3.5:4b"]
    end
    ANT["Anthropic API<br/>Claude Haiku 5.5"]

    U1 --> UI
    U2 --> UI
    UI -- "HTTP / JSON" --> API
    API --> DATA
    API --> DOC
    API -- "every model call" --> GW
    GW --> GDB
    GW -- "budget alerts" --> API
    U2 -- "request log, spend" --> GW
    GW -- "BURSA_LLM_PROVIDER=haiku" --> ANT
    GW -- "BURSA_LLM_PROVIDER=ollama" --> OLL
```

## 3. Backend components

The backend is one Python package, `backend/bursa`, of about 5,600 lines. The modules fall into six layers:

```mermaid
flowchart TB
    subgraph HTTP["HTTP"]
        app["app.py<br/>FastAPI routes"]
    end
    subgraph ORCH["Orchestration"]
        runtime["runtime.py<br/>one background worker,<br/>start / resume / review"]
        workflow["workflow.py<br/>LangGraph graph,<br/>SQLite checkpoints"]
    end
    subgraph STAGES["Pipeline stages"]
        extraction["extraction.py<br/>node 2"]
        coverage["coverage.py<br/>node 3"]
        investigation["investigation.py<br/>node 4: agent + 21 tools"]
        verification["verification.py<br/>second check"]
        review["review.py<br/>ledger, Decimal calculation,<br/>freeze, replay"]
        dossier["dossier.py<br/>timeline, dossier,<br/>offline verify"]
    end
    subgraph MODEL["Model access"]
        llm["llm.py<br/>gateway clients, error mapping"]
    end
    subgraph REC["Records"]
        evstore["evidence_store.py<br/>evidence, coverage,<br/>artifacts, traces"]
        store["store.py<br/>assessments, events,<br/>reviews, FTS5"]
        tracing["tracing.py<br/>spans with<br/>OpenTelemetry IDs"]
    end
    subgraph CONF["Configuration, used throughout"]
        settings["settings.py<br/>.env settings"]
        policies["policies.py<br/>versioned SC policies"]
    end

    app --> runtime --> workflow
    workflow -- "runs each node" --> STAGES
    app -- "ledger, calculations,<br/>dossier, evidence" --> STAGES
    coverage & investigation & verification --> llm
    STAGES -- "read and write" --> REC
    evstore --> store
```

| Module | Responsibility |
| --- | --- |
| `app.py` | HTTP API: upload, run, review, evidence search, ledger, calculations, timeline, dossier, traces, artifacts, health. |
| `runtime.py` | Runs one assessment at a time on a single background thread. Publishes each run's outcome only after its trace is closed. |
| `workflow.py` | The six-node LangGraph graph, the investigation subgraph, and the human-review interrupt. |
| `extraction.py` | Two-pass PDF extraction, page statuses and evidence elements. |
| `coverage.py` | Scope, batching, model review of every unit, splitting and caching. |
| `investigation.py` | The investigator's turn loop, its 21 tools, the evidence checks and the provisional calculation. |
| `verification.py` | The independent second check of classifications and group total income parts. |
| `review.py` | The append-only review ledger, the snapshot, the `Decimal` calculation, freezing and replay. |
| `dossier.py` | Run timeline, dossier JSON and HTML, and `python -m bursa.dossier verify`. |
| `llm.py` | Clients for the gateway (Anthropic SDK for Haiku, OpenAI SDK for Ollama), local request building and error mapping. |
| `store.py`, `evidence_store.py` | SQLite schema and access, hashed JSON artifacts. |
| `tracing.py` | Persistent spans with input, process steps and output; key redaction. |
| `settings.py`, `policies.py` | Configuration from `.env`; the versioned policy set `sc-business-income-2026-12-11`. |

## 4. The workflow graph

The workflow is a LangGraph `StateGraph` with six nodes. It is checkpointed to `data/checkpoints.sqlite3`, using the assessment ID as the thread ID, so a stopped backend resumes where it left off. Node 4 is a subgraph of its own.

```mermaid
flowchart LR
    S((start)) --> N1["1. ingest_report"]
    N1 --> N2["2. prepare_evidence<br/>extraction"]
    N2 --> N3["3. map_and_review_coverage<br/>model, in batches"]
    N3 --> N4
    subgraph N4["4. investigate_income (subgraph)"]
        direction TB
        A["agent<br/>one model turn"] -->|"tool calls"| T["tools<br/>validate and run"]
        T --> A
        A -->|"session closed"| VF["verify<br/>second check"]
    end
    N4 --> N5["5. human_review<br/>interrupt: waits for a person"]
    N5 -->|"investigate again,<br/>with a note"| N4
    N5 -->|"accept"| N6["6. calculate_and_report<br/>freeze, no model"]
    N6 --> E((end))
```

| Node | Uses a model? | What it stores |
| --- | --- | --- |
| 1. Ingest report | No | The original PDF, its SHA-256 and metadata (at upload). |
| 2. Prepare evidence | No (Docling's layout models are not generative) | Extraction run, page manifest, evidence elements, full-text index. |
| 3. Map and review coverage | Yes | Coverage run, batches, a label for every reviewed unit, a section map. |
| 4. Investigate income | Yes, through tools | Session, every tool call, every proposal, the second check's verdicts. |
| 5. Human review | A person | The review decision; the reviewer's ledger decisions are recorded separately. |
| 6. Calculate and report | No | A frozen, hashed calculation version. |

In **mock mode** (`BURSA_WORKFLOW_MODE=mock`) the same graph runs with placeholders and no model, to demonstrate restart and review behaviour.

## 5. Assessment lifecycle

An assessment's `status` is what the interface shows. Only one assessment runs at a time; starting another while one runs returns HTTP 409.

```mermaid
flowchart TB
    UP(["uploaded"]) -- "Run" --> RUN(["running"])
    RUN --> RFR(["ready_for_review<br/><small>paused at human review</small>"])
    RUN --> DONE(["completed<br/><small>result frozen</small>"])
    RUN --> NC(["needs_configuration<br/><small>fixable problem</small>"])
    RUN --> FAIL(["failed<br/><small>unexpected error</small>"])
    RUN --> INT(["interrupted<br/><small>backend restarted</small>"])
    RFR -. "review submitted" .-> RUN
    NC -. "Resume" .-> RUN
    FAIL -. "Resume" .-> RUN
    INT -. "Resume" .-> RUN
```

| Status | Meaning | What a person does |
| --- | --- | --- |
| `uploaded` | The PDF is saved and hashed; nothing has run. | Reads the report, then presses Run. |
| `running` | The worker is running the graph. | Waits; the stage and events update every second. |
| `ready_for_review` | The graph is paused at node 5. | Decides on each figure and treatment, then accepts or sends it back with a note. |
| `completed` | A calculation version is frozen. | Reads the result, downloads the dossier, or changes a decision (which freezes a new version). |
| `needs_configuration` | Something a person can fix: gateway stopped, key refused, Ollama stopped, model not listed or not pulled. | Fixes it as the message says, then presses Resume. |
| `failed` | An unexpected error. | Reads the error, then presses Resume. |
| `interrupted` | The backend stopped mid-run. | Presses Resume. |

- **Restart recovery:** at startup, any assessment still marked `running` becomes `interrupted`, unfinished traces are closed as interrupted, and nothing is restarted on its own. Resume continues from the last checkpoint: extraction and finished coverage batches are reused, and saved tool calls run again without asking the model.
- **Review safety:** each review submission has a request ID and a round. A retry with the same ID is idempotent; the same ID with a different decision is refused. Accepting also carries the ledger revision the reviewer saw, and is refused if the ledger has moved on since.

## 6. Upload, run and review: the request flow

```mermaid
sequenceDiagram
    autonumber
    actor P as Person
    participant UI as Web interface
    participant API as FastAPI (app.py)
    participant RT as Runtime (1 worker)
    participant G as LangGraph + checkpoints
    participant DB as SQLite + files

    P->>UI: Upload PDF, company, year end
    UI->>API: POST /assessments (multipart)
    API->>DB: save original.pdf, SHA-256, status uploaded
    P->>UI: Read the report
    UI->>API: POST /assessments/{id}/run
    API->>RT: start(id)
    RT->>DB: status running
    RT-)G: invoke(thread_id = id), on the worker thread
    API-->>UI: 202 Accepted
    loop every second
        UI->>API: GET /assessments/{id}
        API-->>UI: status, stage, pending review
    end
    G->>DB: nodes 1 to 4: evidence, coverage, investigation
    G-->>RT: interrupt at human_review
    RT->>DB: close trace, then status ready_for_review
    P->>UI: decide on figures (Agree / Change / Not used)
    UI->>API: POST /assessments/{id}/ledger (based_on_revision)
    P->>UI: Finish and save result
    UI->>API: POST /assessments/{id}/review (accept, ledger_revision)
    API->>RT: review(decision)
    RT-)G: Command(resume = decision)
    G->>DB: node 6: freeze calculation version 1
    RT->>DB: status completed, result summary
```

## 7. Node 2: extracting evidence

Each page is read twice. **pdfplumber** reads the text layer and gives exact positions. **Docling** reads layout and tables. Every page gets a status, and every piece of text becomes an addressable evidence element with its page and bounding box.

```mermaid
flowchart TB
    PDF["original.pdf<br/>(hash checked on read)"] --> FP{"Same document hash<br/>and extraction settings<br/>as an existing run?"}
    FP -- yes --> REUSE["Reuse that extraction run"]
    FP -- no --> P1["Pass 1: pdfplumber<br/>text layer, words, positions,<br/>tables, CropBox and rotation"]
    P1 --> FLAGS["Page manifest<br/>digital / blank / partial / scan / failed,<br/>undecodable fonts: 5+ (cid:N) codes"]
    P1 --> P2["Pass 2: Docling<br/>layout, headings, table structure<br/>(timeout keeps finished pages)"]
    P2 -- "fails or times out" --> WARN["Native fallback, kept with<br/>an explicit warning and partial status"]
    P2 --> MERGE["Evidence elements<br/>heading, paragraph, table, cell, value,<br/>each with page, box and context"]
    WARN --> MERGE
    FLAGS --> RUN
    MERGE --> RUN[("extraction_runs, pages, evidence<br/>+ raw output as a hashed artifact")]
    RUN --> FTS[("evidence_search<br/>SQLite FTS5 index")]
```

A figure in the result can be traced back to the exact place it came from:

```mermaid
flowchart LR
    A["Original PDF<br/>SHA-256, version"] --> B["Extraction run<br/>parser versions, settings,<br/>raw output artifact"]
    B --> C["Page<br/>size, rotation, CropBox,<br/>status and reasons"]
    C --> D["Evidence element<br/>e.g. a table cell"]
    D --> E["Bounding box<br/>+ row and column labels, units"]
    E --> F["Income figure<br/>value_evidence_id"]
    F --> G["Reviewer decision"]
    G --> H["Frozen calculation<br/>and dossier line"]
```

**Re-extract document** creates a new run and keeps the old one readable. It invalidates the current coverage and result, and moves the graph back to coverage. Earlier review approvals are never reused for new evidence.

## 8. Node 3: reviewing every part of the report

Search alone can miss things. So before any investigation, a model reviews **every** coverable unit of the report in bounded batches and labels each one *relevant*, *context*, *uncertain* or *apparently unrelated*. A unit with no answer stays *unreviewed*. It also proposes a map of sections and notes.

```mermaid
flowchart TB
    EL["All evidence elements<br/>of the current extraction"] --> SC{"Scope (scope-v2)"}
    SC -- "duplicate of Docling text,<br/>or page furniture: short text without figures,<br/>same place on 5+ pages" --> EX["Excluded, with the reason recorded"]
    SC -- "coverable" --> UN["Review units<br/>up to 7,000 characters;<br/>large tables split by rows,<br/>headers repeated"]
    UN --> PK["Pack into batches<br/>36,000 characters (Haiku)<br/>12,000 (local model)<br/>parts of one element stay together"]
    PK --> CACHE{"Batch already done<br/>with the same input, prompt<br/>and model?"}
    CACHE -- yes --> KEEP["Reuse the stored result"]
    CACHE -- no --> SIZE{"Input tokens over the limit?<br/>Haiku: count_tokens<br/>Local: estimate + backstop"}
    SIZE -- yes --> SPLIT["Split the batch in half<br/>at an element boundary"]
    SPLIT --> SIZE
    SIZE -- no --> CALL["Model call<br/>one strict tool (Haiku)<br/>or JSON schema (local)"]
    CALL --> CUT{"Answer cut off<br/>at the output limit?"}
    CUT -- yes --> SPLIT
    CUT -- no --> VAL["Validate<br/>known IDs only, no duplicates,<br/>missing units stay unreviewed"]
    VAL --> OUT[("coverage_items: a label and reason per unit<br/>sections: the document map")]
    KEEP --> OUT
```

- **What "complete" means:** a first pass is complete only when every review unit has a label and no page has an unresolved extraction gap. Even then, it is never a screening result.
- **Fingerprint:** a coverage run is identified by the extraction run, prompt version, scope version, model, batch size and input limit. Changing any of them starts a new run; otherwise completed batches are reused. Switching back to Haiku reuses all earlier Haiku work.
- **On Heineken Malaysia's FY2025 report (152 pages):** 12,221 text units, of which 3,041 were reviewed in 47 Haiku batches for about US$0.20. The rest were set aside as duplicates or page furniture, with no income lines among them.

## 9. Node 4: the investigator

The investigator is an agent loop. On each turn the model gets a summary of the case and chooses up to five tool calls. Python validates and runs each call. A call that breaks a rule is refused, and the reason goes back to the model on its next turn. The model never writes to the case directly: everything goes through a tool.

```mermaid
sequenceDiagram
    autonumber
    participant W as Workflow (agent node)
    participant M as Model (Haiku or local)
    participant T as Tools (Python)
    participant DB as inv_sessions / inv_calls / inv_records

    W->>DB: start or continue session (round n)
    loop until finish, a pause, or the turn limit (60)
        W->>M: case summary: open questions, proposals,<br/>provisional result, last refusals, turns left
        M-->>W: tool calls
        W->>DB: store each call before running it<br/>(only the first 5 run, the rest are not_run)
        W->>T: run each call
        alt the call passes every check
            T->>DB: record proposal / question / link
            T-->>W: result
        else a rule is broken
            T-->>W: refused, with the reason
        end
    end
    W->>DB: session status: ready_for_review, needs_evidence,<br/>paused_turn_limit, paused_no_action or paused_refused
```

The 21 tools, by purpose:

| Group | Tools |
| --- | --- |
| Read and search | `search_evidence`, `read_evidence`, `read_page`, `list_coverage`, `find_note`, `get_policies`, `reextract_page` |
| Case notes | `record_question`, `update_question`, `record_contradiction`, `resolve_contradiction`, `link_reference`, `draft_clarification` |
| Proposals | `propose_income_fact`, `propose_classification`, `propose_denominator`, `withdraw_proposal` |
| Checks | `reconcile`, `compare_with_disclosure`, `calculate_provisional` |
| Control | `finish` |

**What stops an invented figure.** Here is what `propose_income_fact` checks, in order, before a figure is recorded. A failed check refuses the call with a reason the model reads on its next turn:

```mermaid
flowchart TD
    IN["propose_income_fact<br/>label, amount, currency, unit, period,<br/>scope, source_kind, value_evidence_id"]
    IN --> S{{"1. Arguments match the schema?"}}
    S -- yes --> E{{"2. Cited evidence is in<br/>the current extraction?"}}
    E -- yes --> D{{"3. Not already recorded<br/>from the same evidence?"}}
    D -- yes --> A{{"4. Amount printed in<br/>the cited element?"}}
    A -- yes --> C{{"5. Currency shown on the page<br/>or in the cited evidence?"}}
    C -- yes --> Q{{"6. Disclosure page figures<br/>marked as the company's own?"}}
    Q -- yes --> OK["Recorded as proposed,<br/>with row labels and pages"]
    S & E & D & A & C & Q -- no --> R["Refused, with the reason"]
```

| Check | What the refusal tells the model |
| --- | --- |
| 1. Schema | Which argument is invalid. "RM" is accepted and recorded as MYR. |
| 2. Evidence exists | The evidence ID is unknown in the current extraction. |
| 3. Not a duplicate | Which figure already records this amount: reuse it, or withdraw it first. |
| 4. Amount printed | The cited element's text, and to cite the element that shows the figure. |
| 5. Currency shown | Which currencies the page does show. |
| 6. Disclosure page | The company's own Shariah disclosure is a cross-check only: record it as `company_shariah_disclosure`, and take the figure itself from the audited accounts. |

Classifications have checks of their own. A *permissible* label is sent back for confirmation when the cited text contains words such as "beer", "casino" or "conventional interest", or when the company itself lists the same amount as non-compliant.

A session ends in one of these states, and the review screen explains each:

```mermaid
stateDiagram-v2
    [*] --> running
    running --> ready_for_review: finish, proposals ready
    running --> needs_evidence: finish, waiting for evidence<br/>the report does not contain
    running --> paused_turn_limit: 60 turns used
    running --> paused_no_action: 3 turns without a tool call
    running --> paused_refused: every call refused<br/>for 3 turns in a row
    ready_for_review --> [*]
    needs_evidence --> [*]
    paused_turn_limit --> [*]
    paused_no_action --> [*]
    paused_refused --> [*]
```

## 10. The second check

After a session closes, a separate model call reviews every classification and every group-total-income part. Its packet holds the evidence, the policy text and the code's own total-income reconciliation. It runs once per session, and it is optional: if it fails, that failure is recorded and the workflow continues to review.

```mermaid
flowchart TD
    CL["Session closed"] --> PKT["Packet: classifications, group total income parts,<br/>cited evidence (tables compacted), policy text,<br/>group_total_income_check"]
    PKT --> MV["Verifier model call<br/>(verifier-v4, effort high for Haiku)"]
    MV -- "error" --> FAIL["verification_run failed<br/>proposals unchanged; workflow continues"]
    MV --> VER{"Verdict per item"}
    VER -- agree --> NONE["No change"]
    VER -- "disagree, with a<br/>suggested policy" --> CH{"Suggestion passes the same<br/>checks as the investigator?"}
    CH -- yes --> NEW["New classification recorded,<br/>old one withdrawn and kept"]
    CH -- no --> NR["Marked needs_review,<br/>with why it was not applied"]
    VER -- "disagree without a suggestion,<br/>or cannot_tell" --> NR
    VER -- "no answer for an item" --> NC["not_checked"]
```

Checked live through the gateway on 16 December 2026: one seeded classification was checked and changed, for about US$0.0007.

## 11. Nodes 5 and 6: human review and the calculation

The reviewer decides on each figure and treatment. Every decision is an **append-only** row in `review_ledger`: nothing is updated or deleted, and **Undo** is a `reopen` row. Each item's current state is its latest row. The ledger's revision is the ID of its latest row. A batch of decisions based on an older revision is refused (HTTP 409).

| Subject | Actions |
| --- | --- |
| Figure (`fact`) | accept, correct, reject, reopen |
| Treatment | accept, correct (including splitting by percent across policies), reject, reopen |
| Part of group total income (`component`) | confirm_absent, reopen |
| Policy whose applicability is open | applies, does_not_apply, reopen |
| Question, contradiction | close, reopen |
| Check (coverage gap, company declares more, total differs) | acknowledge, reopen |

```mermaid
flowchart LR
    DEC["Reviewer decisions<br/>(based_on_revision)"] --> LED[("review_ledger<br/>append-only")]
    LED --> SNAP["Snapshot<br/>reviewed figures, treatments,<br/>policies, coverage, checks"]
    SNAP --> CALC["calculate()<br/>Python Decimal, no model"]
    CALC --> PREV["Preview<br/>shown while reviewing"]
    CALC -- "accept" --> FRZ[("calculations<br/>version n, ledger revision,<br/>snapshot + SHA-256,<br/>result + SHA-256")]
    FRZ --> REP["Replay<br/>recalculate from the stored snapshot,<br/>compare hashes, model_calls: 0"]
    FRZ --> DOS["Dossier"]
```

**The formula.** Assessed non-compliant income ÷ group total income × 100, where:

- group total income = revenue + other income + share of profit of associates and joint ventures, built from reviewed audited figures;
- assessed non-compliant income = each figure × its policy's factor, with split treatments allocated by percent;
- the result must be **strictly below** 5%: exactly 5% fails.

```mermaid
flowchart TD
    START["Snapshot of reviewed inputs"] --> B{"Anything blocking?<br/>an undecided figure, a missing part of<br/>group total income, double counting,<br/>mixed currencies or periods, an open<br/>contradiction or unacknowledged check"}
    B -- yes --> INS1["Insufficient evidence<br/>with the list of what blocks it"]
    B -- no --> U{"Anything undecided?<br/>a treatment, whether a policy applies,<br/>a question about a figure"}
    U -- yes --> SET{"Settled items alone<br/>already at or above 5%?"}
    SET -- yes --> FAIL1["Fails"]
    SET -- no --> INS2["Insufficient evidence<br/>settled ratio and the ratio if every<br/>undecided item were non-compliant"]
    U -- no --> R{"ratio < 5%?"}
    R -- yes --> PASS["Passes"]
    R -- no --> FAIL2["Fails"]
```

Changing a decision after completion freezes a **new** version. Earlier versions never change.

## 12. The dossier and offline re-checking

The dossier lists:

- the result and the formula;
- every numerator item and part of group total income, with its evidence;
- the policy set and coverage;
- unresolved issues, the reviewer's decisions and the run record.

It carries the frozen snapshot, so anyone can recompute it without the app, the database or a model.

```mermaid
sequenceDiagram
    autonumber
    actor R as Reviewer
    participant API as Backend
    participant DB as calculations + evidence
    participant F as dossier.json
    participant CLI as python -m bursa.dossier verify

    R->>API: GET /assessments/{id}/dossier?download=true
    API->>DB: frozen version, evidence for each line
    API->>API: replay the version, check hashes
    API-->>F: dossier with snapshot, result,<br/>result_sha256, content_sha256
    Note over F: later, anywhere, offline
    R->>CLI: verify dossier.json
    CLI->>CLI: recompute the result from the snapshot (Decimal)
    CLI-->>R: result_sha256 matches, content_sha256 matches,<br/>or the fields that differ
```

## 13. The model gateway: Haiku or a local model

Every model call goes through a **LiteLLM gateway**, and one `.env` setting chooses the model. The gateway does what it is built for: retries, timeouts, the cost of each call, token counting, the backend's key with its budget and limits, budget alerts, and a request log with a portal. The app keeps what LiteLLM cannot do: workflow state, evidence traces, tool checks and the calculation.

The Anthropic token-count endpoint bypasses LiteLLM's completion router. Those count requests alone use two SDK retries; completions retain zero SDK retries. Admin refreshes health five seconds after each response so new budget alerts appear without a reload, while model probes only repeat when relevant model/readiness settings or the Admin view change. Non-finite alert amounts are rejected, and malformed saved alerts are ignored so they cannot break health reporting.

```mermaid
flowchart LR
    subgraph Backend
        COV["coverage.py"]
        INV["investigation.py"]
        VER["verification.py"]
        LLM["llm.py<br/>one send per request,<br/>tags, cost from the answer"]
    end
    subgraph GW["LiteLLM gateway :4000 (LiteLLM 1.113.5)"]
        MSG["/v1/messages<br/>Anthropic format"]
        CC["/v1/chat/completions"]
        TC["/v1/messages/count_tokens<br/>/utils/token_counter"]
        RT["router<br/>models.yaml: timeouts,<br/>2 retries on 429 / 5xx"]
        KEY["key bursa-backend<br/>US$5 per 30 days,<br/>120 rpm, 4 models"]
    end
    COV & INV & VER --> LLM
    LLM -- "haiku: Anthropic SDK,<br/>requests unchanged" --> MSG
    LLM -- "ollama: OpenAI SDK,<br/>JSON schema / function tools,<br/>num_ctx, think: false" --> CC
    LLM -- "size check before each call" --> TC
    MSG & CC --> KEY --> RT
    RT -- "adds ANTHROPIC_API_KEY" --> ANT["Anthropic<br/>claude-haiku-5-5"]
    RT -- "ollama_chat/..." --> OLL["Ollama :11434<br/>qwen3.5:4b, gemma4:12b, qwen3.8:27b"]
    RT -. "spend log, prompts" .-> DB[("Postgres :5442")]
```

Each call carries headers that the gateway uses, and the answer brings back what it measured:

```mermaid
sequenceDiagram
    participant A as llm.py
    participant G as LiteLLM gateway
    participant M as Anthropic or Ollama
    participant D as Gateway database
    A->>G: Authorization: BURSA_GATEWAY_KEY<br/>x-litellm-session-id: report ID<br/>x-litellm-tags: assessment:ID, step:NAME, prompt:VERSION
    G->>G: key allowed this model? budget left? rate limit?
    alt refused
        G-->>A: 422 budget used up / 403 model not allowed / 429
    else allowed
        G->>M: the request (tried up to 3 times on 429 / 5xx)
        M-->>G: answer
        G->>D: spend log row: cost, tokens, tags, prompt and answer
        G-->>A: answer + x-litellm-response-cost + x-litellm-call-id
        A->>A: trace keeps the cost and call ID
    end
```

| | Haiku (`BURSA_LLM_PROVIDER=haiku`, default) | Local (`BURSA_LLM_PROVIDER=ollama`) |
| --- | --- | --- |
| Client and route | Anthropic SDK, `/v1/messages` | OpenAI SDK, `/v1/chat/completions` |
| Structured output | One strict tool (coverage), 21 tools (investigator), `output_config` (second check) | JSON schema with `$ref`s inlined (Ollama constrains output to it); 21 function tools with `tool_choice: required` |
| Size check | The gateway's `count_tokens` (Anthropic's count) before each call | The gateway's token counter before; Ollama's real count after, and an answer to an over-limit prompt is discarded |
| Context | Model default | `num_ctx` = `BURSA_OLLAMA_CONTEXT_TOKENS` (40,960), because Ollama's default silently cuts long prompts |
| Coverage batch | 36,000 characters | 12,000 characters, and the batch's exact IDs as a JSON-schema `enum` |
| Timeout (`models.yaml`) | 300 s | 1,800 s |
| Cost recorded | The gateway's cost for the call | US$0 |

Failures that a person can fix stop the run at **needs configuration**, with what to do. Resume continues it:

```mermaid
flowchart TD
    CALL["Model call through the gateway"] --> ERR{"Error?"}
    ERR -- none --> OK["Answer used"]
    ERR -- "5xx, 429" --> RETRY["The gateway tries twice more;<br/>still failing: the run fails"]
    ERR -- "408 timeout" --> TO["Not retried and not a stopped gateway:<br/>the run fails"]
    ERR -- "connection refused" --> NC1["needs configuration:<br/>start the gateway (start-gateway.ps1)"]
    ERR -- "401" --> NC2["needs configuration:<br/>check BURSA_GATEWAY_KEY / LITELLM_MASTER_KEY"]
    ERR -- "422 budget used up" --> NC6["needs configuration:<br/>raise BURSA_GATEWAY_BUDGET_USD, restart the gateway"]
    ERR -- "403 model not allowed for the key" --> NC7["needs configuration:<br/>add the model to gateway/models.yaml, restart"]
    ERR -- "local: cannot reach Ollama" --> NC3["needs configuration:<br/>start Ollama"]
    ERR -- "local: 400 Invalid model name" --> NC4["needs configuration:<br/>add the model to gateway/models.yaml"]
    ERR -- "local: 404 model not found" --> NC5["needs configuration:<br/>ollama pull the model"]
```

`scripts/start-gateway.ps1` installs the pinned LiteLLM into `.cache/gateway` on first use and reads `.env` the way the backend does. With Docker running it starts the database and registers the backend's key; without Docker the gateway still serves every model, without its log, portal, key or alerts:

```mermaid
flowchart TD
    S["start-gateway.ps1"] --> ENV["read .env<br/>(the environment wins)"]
    ENV --> INST{"LiteLLM 1.113.5 and<br/>prisma installed?"}
    INST -- no --> I["install into .cache/gateway"] --> D
    INST -- yes --> D{"Docker running?"}
    D -- yes --> DB["docker compose up: Postgres :5442,<br/>data in .cache/gateway-db"]
    DB --> FULL["litellm.config.yaml<br/>+ models.yaml"]
    FULL --> READY["wait for /health/readiness: db connected"]
    READY --> K{"BURSA_GATEWAY_KEY set?"}
    K -- yes --> REG["look up alias bursa-backend, compare the key's hash:<br/>same key: update budget and limits<br/>other key: delete it, register this one<br/>none: register"]
    K -- no --> WARN["warn: the backend uses the master key, no budget"]
    REG & WARN --> PORTAL["print the portal URL: /ui,<br/>user admin, password LITELLM_MASTER_KEY"]
    D -- no --> BASIC["litellm.basic.config.yaml<br/>+ models.yaml<br/>say what is off"]
```

## 14. Observability: traces, artifacts and the timeline

Every executed step is a persisted **span** with its input, its process steps and its output, correlated with OpenTelemetry trace and span IDs. Large payloads, such as model requests and responses, are JSON **artifacts** stored with their SHA-256, and every read checks the hash. API keys never reach a trace.

```mermaid
flowchart TB
    WE["workflow_execution<br/>(one per run)"] --> N2["prepare_evidence"]
    WE --> N3["map_and_review_coverage"]
    WE --> N4["investigate_income"]
    WE --> N5["human_review"]
    WE --> N6["calculate_and_report"]
    N2 --> X1["extract_document<br/>steps: native_page_processed, docling..."]
    N3 --> C1["haiku_coverage_batch x n<br/>steps: count_request_tokens,<br/>model_response_received"]
    N4 --> AG["investigator.agent"] --> MT["haiku_investigator_turn<br/>request + response artifacts"]
    N4 --> TL["investigator.tools"] --> TS["tool spans<br/>input, result or refusal"]
    N4 --> VF["investigator.verify"] --> VC["verifier_check"]
    N6 --> RC["reviewed_calculation<br/>snapshot in, version + hashes out"]
    ART[("artifacts<br/>JSON + SHA-256")]
    MT -.-> ART
    C1 -.-> ART
    VC -.-> ART
```

- **Timeline** is computed from these traces on request. For each run it shows the stages and their timings, tool calls and refusals, and errors. Model calls, tokens and cost are not repeated there: the LiteLLM portal shows them, and Timeline links to its request log.
- **The LiteLLM portal** (`/ui`, user `admin`, password `LITELLM_MASTER_KEY`) is the second view, for model calls only. Its **Logs** page lists every call with its prompt, answer, tokens, cost and time; searching for a report's ID finds its calls (the session ID). **Usage** shows spend by day, model and tag (`assessment:…`, `step:…`, `prompt:…`). The backend key's budget and spend are under **Virtual Keys**.
- **Budget alerts:** LiteLLM posts to `POST /gateway/alerts` at the key's soft budget (80%), at 85% and 95%, and when the budget is used up. Admin shows the latest as **Budget alert**, linked to the portal.

```mermaid
flowchart LR
    subgraph App["App: evidence and workflow"]
        TR["Traces and artifacts<br/>every step, tool and calculation,<br/>each model call's cost and call ID"]
        TLV["Timeline: runs, stages,<br/>tool calls, errors"]
        TRV["Trace view"]
        DOS["Dossier"]
    end
    subgraph LP["LiteLLM portal: model calls"]
        LOG["Logs: prompt, answer,<br/>tokens, cost, time"]
        USE["Usage: spend by model and tag"]
        VK["Virtual Keys: budget, spend, limits"]
    end
    TR --> TLV & TRV & DOS
    TLV -- "Open the request log" --> LOG
    LOG -. "search by report ID (session)" .- TR
```

- **Trace** shows any step's full input, process and output, with links to its artifacts.
- **What it measured on Heineken Malaysia:** about US$1.03 across 478 model calls, split into coverage about US$0.20 and 13 investigation rounds about US$0.83.

## 15. Data model

Two SQLite files live under `data/`. `application.sqlite3` holds everything below; `checkpoints.sqlite3` holds LangGraph's checkpoints. Original PDFs are under `data/documents/<assessment>/`, and artifacts under `data/artifacts/`.

The 19 tables fall into three groups. Every table also carries `assessment_id`, and most carry `created_at`; the diagrams show the main columns only.

**The report and its evidence:**

```mermaid
erDiagram
    assessments ||--o{ events : "logs"
    assessments ||--o{ reviews : "receives"
    assessments ||--o{ extraction_runs : "extracted by"
    extraction_runs ||--o{ pages : "reads"
    extraction_runs ||--o{ evidence : "produces"
    evidence ||--|| evidence_search : "indexed in"
    extraction_runs ||--o{ coverage_runs : "reviewed by"
    coverage_runs ||--o{ coverage_batches : "split into"
    coverage_runs ||--o{ coverage_items : "labels"
    coverage_runs ||--o{ sections : "maps"
    evidence ||--o{ coverage_items : "labelled in"

    assessments {
        string id PK
        string sha256
        string mode
        string status
        string stage
        int review_round
        string latest_extraction_id
        string latest_coverage_id
        string result
    }
    events {
        int id PK
        string operation_key
        string stage
        string message
    }
    reviews {
        string request_id PK
        int review_round
        string payload
        int applied
    }
    extraction_runs {
        string id PK
        string fingerprint
        string status
        string backend
        string artifact_id
    }
    pages {
        string run_id PK
        int page PK
        string data
    }
    evidence {
        string id PK
        string run_id FK
        int page
        string kind
        int coverable
    }
    evidence_search {
        string evidence_id
        string text
    }
    coverage_runs {
        string id PK
        string run_id FK
        string fingerprint
        string model
        string prompt_version
    }
    coverage_batches {
        string id PK
        int ordinal
        string input_hash
        string status
    }
    coverage_items {
        string coverage_id PK
        string evidence_id PK
        string classification
        string reason
    }
    sections {
        string coverage_id PK
        string evidence_id PK
        string data
    }
```

**The investigation, the review and the result:**

```mermaid
erDiagram
    assessments ||--o{ inv_sessions : "investigated in"
    inv_sessions ||--o{ inv_calls : "makes"
    inv_calls ||--o{ inv_records : "creates"
    assessments ||--o{ review_ledger : "decided in"
    review_ledger }o..o| inv_records : "decides on"
    assessments ||--o{ calculations : "frozen as"

    inv_sessions {
        string id PK
        int round
        string status
        string paused_reason
        int turns
        string instruction
    }
    inv_calls {
        string id PK
        string session_id FK
        int turn
        int ordinal
        string name
        string status
    }
    inv_records {
        string id PK
        string call_id FK
        string kind
        string status
        string data
    }
    review_ledger {
        int id PK
        string subject
        string action
        string rationale
        int review_round
    }
    calculations {
        string id PK
        int version
        int ledger_revision
        string screening_result
        string ratio_percent
        string snapshot_sha256
        string result_sha256
    }
```

**The run record:**

```mermaid
erDiagram
    assessments ||--o{ traces : "traced by"
    traces ||--o{ traces : "parent of"
    traces ||--o{ trace_steps : "records"
    traces }o--o| artifacts : "input"
    traces }o--o| artifacts : "output"

    traces {
        string id PK
        string parent_id FK
        string name
        string category
        string status
        int duration_ms
        string trace_id
        string span_id
    }
    trace_steps {
        int id PK
        string trace_id FK
        string name
        string data
    }
    artifacts {
        string id PK
        string kind
        string sha256
        string path
        int bytes
    }
```

`inv_records.kind` covers every proposal type, including:

- `income_fact`, `classification`, `denominator`;
- `question`, `reference_link`, `reconciliation`, `contradiction`, `clarification`;
- `disclosure_check`, `verification`, `verification_run`.

## 16. The web interface

React 19 and PDF.js, built with Vite. A switch at the top right chooses how much is shown. Both modes record decisions through the same API, so a person can switch at any time.

```mermaid
flowchart LR
    APP["App.tsx<br/>assessment list, mode switch,<br/>model check, gateway and budget-alert chips"] --> CON["Consumer: ConsumerCase.tsx<br/>plain words, one page per report"]
    APP --> ADM["Admin: everything"]
    CON --> C1["Result<br/>pass / fail / not enough information,<br/>how it is worked out"]
    CON --> C2["Check figures<br/>Agree / Change / Not used / Undo"]
    CON --> C3["Questions<br/>the AI's open questions and checks"]
    CON --> C4["Find in report<br/>search, highlight in the PDF"]
    ADM --> A1["Overview"]
    ADM --> A2["Pages and Search"]
    ADM --> A3["Model review (coverage)"]
    ADM --> A4["Investigation<br/>InvestigationView.tsx"]
    ADM --> A5["Review & result<br/>LedgerView.tsx"]
    ADM --> A6["Timeline<br/>TimelineView.tsx<br/>link to the LiteLLM request log"]
    ADM --> A7["Trace<br/>TraceInspector.tsx"]
    C4 & A2 & A5 --> PDFV["PdfSourceViewer.tsx<br/>value highlighted in amber,<br/>context in blue, rotate and zoom,<br/>reviewer-selected regions"]
```

The interface polls: the assessment list every second, the investigation every 2 seconds while it runs, and the timeline every 3 seconds while running (15 seconds otherwise). The PDF is served by `GET /assessments/{id}/document`, which checks the file's hash on every read.

## 17. Testing and verification

```mermaid
flowchart LR
    subgraph L1["pytest: 167 tests, no network, no API spend"]
        direction LR
        U1["Fake HTTP transport for the Anthropic and OpenAI SDKs<br/>request contract, gateway paths, keys, error mapping"]
        U2["Scripted reviewer and investigator<br/>the real LangGraph graph end to end"]
        U3["Synthetic PDFs (reportlab)<br/>an 8-page investigation report,<br/>rotated, cropped and image-only pages"]
        U4["Calculation cases<br/>5% threshold edges, splits, replay, dossier verify"]
        U5["start-gateway.ps1 functions in Windows PowerShell<br/>.env read as python-dotenv reads it,<br/>key registration against a fake gateway"]
    end
    subgraph L2["Playwright: 3 browser suites"]
        direction LR
        B1["test:e2e: mock workflow, restart, review"]
        B2["test:evidence: extraction, search, highlights,<br/>rotation, manual region, node IO"]
        B3["test:review: review, accept, freeze, replay,<br/>timeline, dossier and its offline check"]
    end
    subgraph L3["Live checks: real models, separate data folders"]
        direction LR
        V1["Heineken Malaysia FY2025: 13 investigation rounds"]
        V2["Bank Islam: coverage of 137 pages"]
        V3["Gateway: Haiku and qwen3.5:4b on the 8-page report,<br/>gateway down, Ollama down, budget used up, resume;<br/>portal log matches the traces"]
    end
    L1 --> L2 --> L3
```

- The browser suites start their own servers on separate ports and data folders, select Haiku and blank the API key, so they never call a model, whatever `.env` says.
- Live quality was measured on one real report end to end. The result was a **fail** at 99.77% on settled items. It also found that the company's own Shariah disclosure leaves RM1,010k of bank-deposit interest off its non-compliant list. A local model's quality on real reports is not measured.

## 18. Running it locally

```mermaid
flowchart LR
    subgraph T1["Terminal 1"]
        G[".\scripts\start-gateway.ps1<br/>LiteLLM :4000, portal /ui"]
    end
    subgraph T2["Terminal 2"]
        B[".\scripts\start-backend.ps1<br/>uvicorn :8000, one worker"]
    end
    subgraph T3["Terminal 3"]
        F[".\scripts\start-frontend.ps1<br/>Vite :5173"]
    end
    O["Ollama app :11434<br/>(only for the local model)"]
    DK["Docker Desktop<br/>gateway database :5442<br/>(optional)"]
    ENV[(".env<br/>BURSA_LLM_PROVIDER,<br/>ANTHROPIC_API_KEY,<br/>LITELLM_MASTER_KEY,<br/>BURSA_GATEWAY_KEY")]
    ENV -.-> G
    ENV -.-> B
    F -- "/api proxy" --> B
    B --> G
    G --> O
    G --> DK
```

The [README](../README.md) has the install steps, the settings and the known limitations.

## 19. Glossary

| Term | Meaning |
| --- | --- |
| Business-income screen | The SC Malaysia test: non-permissible business income below 5% of group total income. |
| Group total income | Revenue + other income + share of profit of associates and joint ventures, from audited figures. |
| Evidence element | One addressable piece of the extracted report (heading, paragraph, table, cell, value) with page and position. |
| Coverage | The first pass in which a model labels every coverable unit of the report. |
| Investigator | The agent in node 4 that proposes figures and treatments through validated tools. |
| Second check | An independent model review of the investigator's classifications. |
| Review ledger | The append-only record of the reviewer's decisions. |
| Frozen calculation | A numbered, hashed result calculated from one ledger revision; never changed. |
| Dossier | The exported result with its evidence and snapshot, re-checkable offline. |
| Needs configuration | A stopped run that a person can fix (start something, set a key) and resume. |
| Gateway | The LiteLLM proxy that every model call goes through. |
| Portal | LiteLLM's own web page (`/ui` on the gateway): the request log, spend by model and tag, and the backend key. |
| Backend key | `BURSA_GATEWAY_KEY`, the key the backend sends to the gateway, registered with a budget, limits and the models it may use. |
| Budget alert | A message the gateway sends to the backend when the backend key passes 80%, 85%, 95% or 100% of its budget. |
