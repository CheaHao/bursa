# Business-income screening POC: implementation plan

Baseline: 11 December 2026. Status (14 December 2026): M1–M5 completed; M6 built (dossier, timeline, browser flow), with its live acceptance run awaiting the user's review and approval. Track verification and blockers in [progress.md](progress.md). The implemented [observability/evidence contract](observability-and-evidence.md) includes input, process and output records for every executed node and child operation.

This is the implementation reference. The [six-node workflow](six-node-workflow.md) explains processing behavior; [design decisions](design-decisions.md) explains evidence and provenance; the [SC methodology reference](sc-current-methodology.md) records policy sources and unresolved interpretations.

## 1. Goal, scope and selected stack

Demonstrate a public English digital annual report moving from upload through an evidence-backed agent investigation, human review and reproducible business-income calculation. Preserve exact source locations where available and expose coverage gaps, reasoning and execution history.

| Layer | Selection |
| --- | --- |
| Workflow | Python LangGraph StateGraph |
| Checkpoints | langgraph-checkpoint-sqlite, SqliteSaver |
| Model | Anthropic Messages API, claude-haiku-5-5, official Python SDK |
| Backend | Python 3.13, FastAPI, Pydantic, uv |
| Interface | React, TypeScript, Vite, PDF.js |
| Extraction | Docling standard PDF pipeline; pdfplumber for finer native-text coordinates |
| Data/search | SQLite and FTS5; separate application and checkpoint database files |
| Artifacts | Local original PDFs, extraction exports and dossier files, with SHA-256 references |
| Calculation | Python Decimal, versioned policy definitions |
| Observability | Assessment timeline, structured local logs, OpenTelemetry console output |

Use one local user, one active assessment and one background worker. No deployment, authentication, multiple agents, vector database, financial-position screening or overall Shariah classification. Scans and additional languages are deferred; unsupported/unreadable regions remain visible and cannot silently count as reviewed. Model API access is supplied through ANTHROPIC_API_KEY on the backend, never in the browser or repository.

Select and lock compatible dependency versions during M1. No separate LangChain agent framework, LangGraph server or hosted tracing service is required. LangGraph's own transitive dependencies are permitted.

## 2. Six nodes and the investigation subgraph

| # | Node | Responsibility | Generative LLM? |
| --- | --- | --- | --- |
| 1 | Ingest report | Preserve original PDF, version, hash and reporting metadata | No |
| 2 | Prepare evidence | Extract all pages, record failures, normalize evidence/geometry and build keyword index | No |
| 3 | Map and review coverage | Interpret document structure and review all extracted elements in batches | Yes |
| 4 | Investigate income | Follow questions, retrieve evidence, propose ledgers/treatments and resolve discrepancies | Yes, using tools |
| 5 | Human review | Pause for acceptance, corrections, clarification or further investigation | Human |
| 6 | Calculate and report | Validate/freeze reviewed inputs, calculate ratio and assemble evidence dossier | No |

```mermaid
flowchart TD
    N1[1. Ingest report] --> N2[2. Prepare evidence]
    N2 --> N3[3. Map and review coverage]
    N3 --> N4[4. Investigate income]
    N4 --> N5[5. Human review]
    N5 -->|Further investigation| N4
    N5 -->|Reviewed inputs| N6[6. Calculate and report]
    N6 -->|Validation issue| N4
```

Node 4 is a small LangGraph subgraph containing **Agent** and **Tools**. Agent calls Haiku, reads prior results, chooses the next tool or proposes readiness for review. Tools validates and dispatches requested Python functions, then returns results to Agent. Conditional edges repeat the loop or exit to node 5. Search, reference lookup, re-extraction and reconciliation are tools, not separate required graph nodes.

Use the assessment ID as thread_id. Keep graph state compact: document/assessment version IDs, stage, question summaries, relevant record IDs, counters and review status. Large documents, ledgers and execution artifacts remain in application storage. Compile the parent graph with SQLite checkpointing and let the nested subgraph inherit persistence. Use interrupt() in human review and Command(resume=...) on the same thread.

Interrupted nodes may restart from their beginning. Make writes idempotent using stable operation IDs, preserve accepted tool results and completed coverage batches, and keep side effects before interrupts repeat-safe. Do not assume exactly-once model billing after a crash. Resume explicitly after interruption rather than launching duplicate workers.

## 3. Implementation milestones

### M1. Local foundation and graph skeleton

- Scaffold Python backend, React/Vite frontend and a single local worker.
- Establish SQLite application records, FTS5 capability and separate graph checkpoint database.
- Implement six graph nodes initially using placeholder processing and the two-node investigator subgraph.
- Add upload, status, start/resume and human-review endpoints; use browser polling.
- Add environment template, dependency locks and Windows local startup instructions.
- Implement persistent review interrupt/resume and restart-safe writes before extraction work.

Acceptance: an assessment can be created, paused, restarted and resumed under the same thread without duplicate review records. No live model is needed for this scaffold test.

### M2. Extraction and source highlighting

- Save immutable original bytes and raw Docling JSON; normalize paragraphs, tables/cells, headings and page records with stable IDs.
- Record successful/partial/failed extraction per physical page; retain known unreadable regions.
- Preserve original geometry and normalized top-left boxes, dimensions, page rotation and physical versus printed page labels.
- Use pdfplumber for finer native-text positions when Docling only supplies broad locations. No fabricated number-level boxes.
- Build PDF.js source navigation and highlights for values plus year/group/unit context.
- Allow manual evidence-region selection, explicitly identified as reviewer supplied.

Acceptance: figures and their contextual headers/units highlight correctly on digital pages, including rotated and multi-page table examples. Coarse/missing locations are labelled. This milestone precedes reliance on automatic financial interpretation.

### M3. Search, navigation map and full-report coverage

- Index extracted text, headings and table representations in SQLite FTS5. Use keyword search initially.
- Preserve parent sections, neighbouring elements and proposed table continuations; keep ambiguous fragments separate.
- Use Haiku structured output to interpret contents/headings into a document map, anchored to existing evidence IDs.
- Review all extracted elements in batches as relevant, apparently unrelated or uncertain. Require explicit IDs for every element supplied; missing responses remain unreviewed.
- Target roughly 12,000 input tokens per batch; count full requests and cap at 50,000 input tokens including instructions/tools. Split long text at paragraph boundaries and tables by rows with relevant context repeated.
- Persist completed batch outputs and a coverage ledger. Successful model calls alone do not establish reviewed coverage.

Acceptance: a report around 200 pages has complete page/element accounting and bounded requests. Failed extraction and omitted/uncertain content cannot disappear from the ledger.

### M4. Investigator subgraph and screening tools

- Add tools for evidence search/context, page/table inspection, note candidates, policy retrieval, native-PDF re-extraction, fact/classification proposals, reconciliation, provisional calculation and clarification drafts.
- Persist unanswered questions, findings, contradictions, classifications and evidence links. The agent chooses actions adaptively.
- Resolve clear references through scoped lookup; have the agent inspect ambiguous destinations. Store source/destination links without merging intervening pages. Similarity alone does not establish financial relevance.
- Seed versioned business-income policies from the SC reference. Require review of unresolved applicability/interpretation instead of inventing a rule.
- Validate tools with Pydantic; reject missing or cross-assessment evidence IDs. Documents are evidence, not executable agent instructions.
- Limit sessions to 60 model turns, retry transient API failures twice, and persist a visible paused reason at limits. Keep context bounded using case summaries and selected evidence; retain full call artifacts separately.
- Do not automatically send clarification requests, upgrade models or approve findings.

Acceptance: a scripted investigation follows a distant note, resolves a discrepancy and pauses for missing evidence. Its tool calls and proposals are inspectable. Provisional calculations remain distinct from reviewed results.

### M5. Reviewer workspace, ledgers and deterministic calculation

- Show numerator items and denominator components separately, alongside their source PDF evidence.
- Store decimal strings, raw amounts, scale, currency, year, group scope, policy references, allocation factors and assessed amounts.
- Distinguish aggregate totals from components and preserve overlap relationships to prevent double counting.
- Let users accept/correct/reject proposals or request investigation, preserving each version and rationale.
- Prefer a supported explicit screening-income denominator; otherwise require reviewed component mappings. Do not substitute revenue automatically or invent treatment of undefined components.
- Require applicability confirmation where the policy reference identifies unresolved dates or wording.
- Validate/freeze accepted facts and policy versions; calculate with Decimal and compare before display rounding.
- Return insufficient evidence for unresolved relevant coverage, required inputs, classifications/applicability or nonpositive denominators. A technical failure remains a processing status.

Acceptance: below/equal/above-threshold and allocation fixtures calculate correctly; reviewer corrections are preserved; stored calculations reproduce without another model call. A pass concerns only the business-income screen.

### M6. Dossier, observability and end-to-end demonstration

- Export JSON and printable HTML with itemized numerator, denominator, policy version, formula/result, evidence references, coverage, unresolved issues and review history.
- Use deterministic explanation templates initially; optional model-written final narrative is deferred.
- Display graph-stage transitions, extraction/model/tool runs, validation findings, errors, timings, token usage and estimated API cost in a local timeline.
- Keep audit artifacts complete; put only diagnostic metadata in general logs. Model chain-of-thought is not an audit dependency.
- Reuse saved extraction/coverage results for iteration; record model/prompt/extraction versions for each new run.
- Finish local run instructions and document known limitations and measured outcomes.

Acceptance: one real report completes all six stages, every material input can be inspected, and the exported calculation reproduces. Missing evidence produces an explainable insufficient-evidence result rather than a forced pass.

## 4. Minimum interfaces and data contracts

| API capability | Proposed endpoint |
| --- | --- |
| Upload/report registration | POST /assessments (multipart PDF plus issuer, fiscal period, currency/unit metadata) |
| Processing status and coverage summary | GET /assessments/{id} |
| Start or resume graph | POST /assessments/{id}/run |
| Read/write human review | GET/POST /assessments/{id}/review |
| Search evidence | GET /assessments/{id}/evidence/search?q=... |
| Read element and source locations | GET /assessments/{id}/evidence/{evidence_id} |
| Original PDF | GET /assessments/{id}/document |
| Ledgers and proposed items | GET /assessments/{id}/ledger |
| Calculate from reviewed snapshot | POST /assessments/{id}/calculate |
| Execution history | GET /assessments/{id}/events |
| Dossier export | GET /assessments/{id}/export?format=json or html |

Backend validation gates run/calculate transitions; a frontend action cannot bypass review. Review decisions have accepted/corrected item IDs, correction rationale and proceed/return-to-investigation intent; backend validates the payload before graph resume.

Core records: assessment/document versions; pages/evidence/table structures; sections/reference links; coverage batches; questions and agent/tool runs; income facts/classifications/allocations; denominator mappings; policies; review revisions; frozen calculations and events. Pydantic schemas define API/tool inputs and outputs. Source coordinates and ID existence come from extraction storage, never from model invention.

Re-extraction creates a new run and invalidates affected downstream interpretations and coverage for review. Reviewer changes after a frozen calculation create a new version rather than modifying the prior result.

## 5. Test strategy and completion criteria

Use pytest for backend/graph/calculation tests and a Playwright end-to-end smoke flow. Use mocked model responses in repeatable tests; live Haiku evaluations run explicitly and record actual usage. Use synthetic financial/table fixtures with known answers and a small set of public English digital reports, including one around 200 pages. Do not commit downloaded third-party reports or secrets by default.

Required scenarios:

- Correct location, scale and year/group interpretation; rotations and multi-page tables.
- Complete coverage accounting; failed extraction, omitted IDs and uncertainty remain visible.
- Distant and ambiguous note references, repeated note numbers, missing income breakdowns and contradictions.
- Overlapping totals, duplicate proposals, invalid tool arguments and nonexistent/cross-assessment evidence IDs.
- Strict 5% boundary, documented activity allocations, invalid denominators and unsupported policy applicability.
- Reviewer correction/rejection, human interrupt/resume, restart, repeat-safe writes and session limits.
- Model/API failure and document-embedded instructions; no invented facts to complete an assessment.
- End-to-end upload, investigation, review, source highlight, calculation, export and replay.

No production accuracy claim follows from a successful demo. Deterministic fixtures must match expected outputs; real-report uncertainty must be exposed. The progress tracker records verification evidence for each completed milestone.

Framework references: [LangGraph Graph API](https://docs.langchain.com/oss/python/langgraph/graph-api), [SQLite checkpointer](https://reference.langchain.com/python/langgraph.checkpoint.sqlite), [interrupt/resume semantics](https://docs.langchain.com/oss/python/langgraph/interrupts). Policy citations remain in the separate SC reference; this plan does not create new SC interpretations.
