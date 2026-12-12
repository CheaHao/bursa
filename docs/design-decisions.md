# Business-income screening: design decisions

Recorded: 11 December 2026. This document consolidates the target design. M1/M2 implement the persistent app, extraction and source viewing; M3 implements search, mapping and coverage, with live-model validation pending configuration. Income investigation and financial calculation remain later milestones. See [progress](progress.md) for verification status and the [observability/evidence contract](observability-and-evidence.md) for per-node inputs, processing steps and outputs.

The [implementation plan](implementation-plan.md) records the selected implementation and [progress](progress.md) tracks execution. Current selections are LangGraph, Haiku 5.5, SQLite FTS5 and English digital PDFs first; model quality and extraction accuracy remain to be evaluated.

The current top-level flow has **six nodes**, detailed in [Six-node workflow](six-node-workflow.md). That document also records the later conclusions about whole-report coverage, LLM-assisted mapping, logical splitting, indexing, reference resolution and validation. Tool calls and internal operations are not separate top-level nodes.

## 1. Scope and decision status

| Topic | Conclusion | Status |
| --- | --- | --- |
| Delivery | Local proof of concept; no deployment | Confirmed by user |
| Screening scope | Business-income screening only | Confirmed by user |
| Core requirements | Traceability, documented reasoning and observability | Required by user |
| Agent architecture | One investigator agent owns an adaptive investigation loop | Proposed design following discussion |
| Calculation | Validated deterministic tools perform allocations and ratio arithmetic | Proposed design |
| Human review | Review material facts, classifications and proposed results | Proposed design |
| Extraction | Benchmark Docling as the primary parser, with fallback extraction tools | Candidate; not validated |
| Exact figure location | Preserve value-level coordinates and relevant contextual evidence | Traceability requirement discussed |
| Model/provider | Haiku 5.5 through Anthropic Messages API and Python SDK | Confirmed by user |
| Workflow framework | LangGraph, with an Agent/Tools investigation subgraph inside node 4 | Confirmed by user |
| Storage | SQLite application data and graph checkpoints; FTS5 search | Confirmed by user |
| Language/format | English; digital PDFs first, scans deferred | English confirmed; digital-first implementation default |

The application returns `passes_business_income_screen`, `fails_business_income_screen`, or `insufficient_evidence`. Processing and review status are separate. These outputs do not establish overall Shariah compliance.

The complete [SC methodology reference](sc-current-methodology.md) remains regulatory context. The [application plan](shariah-screening-plan.md) describes the scoped workflow and delivery sequence. Cash/asset ratios, debt/asset ratios and the broader qualitative assessment are outside this application. Interest receipts can still be relevant income items.

## 2. Architecture

Use one modular Python backend and a background worker, rather than separate microservices for every function. The web application provides report upload, an evidence viewer, an income ledger and assessment results.

```mermaid
flowchart TD
    UI[React application and PDF viewer] --> API[Backend API]
    API --> FILE[Original documents and extraction artifacts]
    API --> DB[(SQLite)]
    API --> W[Background worker]
    W --> EX[Extraction adapter]
    EX --> EV[Searchable evidence records]
    EV --> AG[Investigator agent]
    AG --> TOOLS[Validated tools]
    TOOLS --> EV
    TOOLS --> POLICY[Versioned policy registry]
    TOOLS --> FACTS[Proposed income facts and classifications]
    FACTS --> REVIEW[Human review]
    REVIEW --> CALC[Deterministic calculation]
    POLICY --> CALC
    CALC --> DOSSIER[Business-income result and dossier]
    AG -.-> AUDIT[Audit trail and telemetry]
    REVIEW -.-> AUDIT
    CALC -.-> AUDIT
```

Selected implementation: React/TypeScript and PDF.js; Python/FastAPI/Pydantic; SQLite FTS5; Python Decimal; local files with SHA-256 manifests; LangGraph with SQLite checkpointing; Haiku 5.5 through the Anthropic SDK; and local OpenTelemetry output. The application runs locally while model calls use the hosted Anthropic API. No cloud application deployment is included. SQLite, Haiku and LangGraph are user-selected; supporting libraries follow the implementation plan.

## 3. Agent owns the investigation

The earlier fixed extraction/classification workflow was too limited to express the desired agentic capability. The proposed agent now pursues this objective:

> Establish a defensible business-income screening result, resolving material evidence gaps or explaining why the assessment cannot be completed.

It maintains an investigation plan, income map, evidence references, classification hypotheses, contradictions, coverage and a proposed assessment. Coverage means accounting for relevant income streams and denominator components; finding a few matching passages is not proof of completeness.

```mermaid
flowchart TD
    A[Report and objective] --> B[Plan investigation]
    B --> C[Choose next action]
    C --> D[Search / inspect / extract / reconcile / calculate]
    D --> E[Update case state and evidence gaps]
    E --> F{Next step}
    F -->|More investigation| C
    F -->|Human input needed| G[Pause with targeted questions]
    G --> E
    F -->|Sufficient evidence| H[Propose result and dossier]
    H --> I[Human review]
    I -->|Challenge or correction| E
```

Example: the agent discovers an aggregate other-income balance, opens its note, separates interest, dividends and rent, follows tenant or investment references, resolves overlaps with segment disclosures, and drafts a targeted clarification for the remaining gap. It resumes when the reviewer supplies evidence.

Tools cover document search, page/table inspection, policy retrieval, targeted re-extraction, fact/classification proposals, reconciliation, calculation, clarification drafts and dossier assembly. The agent selects the sequence and can revise its plan.

It may request provisional calculations to understand the effect of unresolved amounts. These remain explicitly provisional and do not establish a reviewed result. Tools validate arithmetic and structured inputs. The agent cannot silently modify approved policies, replace reviewed facts, approve its own assessment or send external communications. Bound steps, retries and costs; checkpoint the investigation. Treat instructions embedded in reports as untrusted document content.

One investigator is sufficient. LangGraph is selected for six-stage orchestration, persistent checkpoints and human-review interrupts. Node 4 contains two internal nodes, Agent and Tools, with a conditional loop and an exit to review. Multiple agents and separate nodes per tool are unnecessary. Use the Anthropic SDK for model calls; no separate LangChain agent framework is required.

## 4. Two layers of extraction

### Document extraction

Read the physical document into text blocks and structured tables with source locations. The first implementation targets English digital PDFs using embedded text and layout/table extraction. Preserve reading order, headings, rows, columns, merged cells, headers and unit labels where obtainable. Uncertain extraction requires inspection. OCR/scanned-report support is deferred; unreadable or scanned regions remain explicit gaps rather than silently passing coverage.

### Financial interpretation

The agent and backend map observations to financial facts: income description, reporting group, fiscal year, currency, scale, amount and proposed screening treatment. Interpretation can require several pages or notes. Do not assign a non-compliant classification solely because a label contains the word interest without inspecting the supporting evidence.

Keep raw observations, proposed facts and reviewed facts as separate versioned records. A reviewer correction must not erase the original extraction.

## 5. What Docling provides, and what we build

Docling is the candidate parsing foundation. It supports document layout, table structure, OCR and local execution. Its structured document representation supports provenance and bounding boxes where available. These capabilities do not guarantee precise coordinates or correct interpretation for every report. [Docling documentation](https://docling-project.github.io/docling/), [document model](https://docling-project.github.io/docling/concepts/docling_document/).

| Responsibility | Owner |
| --- | --- |
| Read text, recognize tables and run configured OCR | Docling / extraction tools |
| Obtain available layout and provenance | Parser output, checked by our adapter |
| Standardize coordinates and retain source geometry | Our extraction adapter |
| Identify value, headers, year, group scope and unit relationships | Our interpretation layer, with validation |
| Convert reported units into financial amounts | Backend normalization logic |
| Apply SC income policies and propose treatment | Agent, policy tools and reviewer |
| Preserve versions, corrections and assessment lineage | Backend and database |
| Open source PDF and draw highlights | PDF.js interface |

A parser may locate an entire paragraph or table cell rather than the individual number. Number-level highlighting can require finer native-PDF or OCR coordinates from another tool. pdfplumber is a candidate secondary tool for digital PDFs because it exposes text geometry, table extraction and visual debugging; it is not an OCR replacement for scanned pages. [pdfplumber documentation](https://github.com/jsvine/pdfplumber).

The evidence JSON examples discussed are our target application schema, not an assertion that Docling supplies every field automatically. Do not accept LLM-invented coordinates as source geometry.

## 6. A 200-page report is not necessarily 200 JSON files

A parser may produce one document JSON containing many nested elements. In the application, a report has page metadata, many text/table records, and a smaller set of relevant financial facts. A page may contain several records; one table may span multiple pages.

Store the raw parser export as an artifact and index extracted elements individually. Preserve logical relationships across pages. Search results must retain the evidence IDs and provenance of their underlying elements, even when passages are chunked for retrieval.

Before selective investigation, an LLM first pass examines all extracted content in manageable batches and records relevant, apparently unrelated and uncertain sections. An extraction manifest separately accounts for every physical page. The agent then searches and retrieves relevant evidence and opens adjacent or referenced pages as needed. It does not need the entire 200-page document in each model request. A full first pass and reconciliation reduce omissions but do not guarantee correct understanding; material gaps prevent a pass. See the [coverage design](six-node-workflow.md#5-coverage-prevents-search-only-investigation).

## 7. Exact XY provenance and source viewing

Page number alone is insufficient for the desired traceability. Store the figure's bounding box alongside its document version, original hash and page. Retain the parser's original coordinates and a standardized representation. Use normalized coordinates from 0 to 1 with a top-left origin for the application; account for rotation, page dimensions and crop transformations.

Illustrative target schema, not actual extracted output:

```json
{
  "evidence_id": "ev_0142",
  "document_version_id": "report_v1",
  "document_sha256": "<actual-hash-at-ingestion>",
  "pdf_page": 87,
  "printed_page": "85",
  "raw_text": "2,000",
  "location": {
    "bbox": [0.62, 0.41, 0.70, 0.44],
    "coordinate_system": "normalized_top_left",
    "granularity": "value"
  },
  "context_evidence_ids": {
    "row_label": "ev_0143",
    "column_headers": ["ev_0144", "ev_0145"],
    "unit_label": "ev_0146"
  },
  "extraction_run_id": "extract_01",
  "review_status": "unreviewed"
}
```

PDF page is the physical page number, defined as one-based in our schema. Printed page labels are separate and may differ. A text span crossing lines can have multiple boxes; preserve all regions rather than inventing a single precise number box. Record location granularity honestly as value, cell, paragraph, table or page. Missing geometry remains explicitly missing.

Clicking **View source** opens the original document version at the page, highlights the value and offers its contextual labels. The viewer transforms normalized coordinates into its current zoom/rotation space.

A number does not establish its meaning alone. A reviewed fact must link the amount to its row description, group/company column, year and unit, each with evidence where available. Printed `2,000` under `RM` represents RM2,000; under `RM'000`, it represents RM2,000,000. The converted amount and the original text must both remain available.

## 8. Reasoning, auditability and observability

Decision lineage is result -> deterministic calculation -> reviewed numerator/denominator -> classifications and allocations -> source observations -> original document locations. Store the itemized numerator and the composition of group total income, including links that prevent overlapping totals and components from being counted twice.

Reasoning is a documented justification with cited facts, applicable policy, treatment, calculation and reviewer findings. It does not depend on private model chain-of-thought. Preserve model/prompt versions, tool inputs/outputs, extraction artifacts and reviewer corrections. Reproduce calculations from saved facts; re-extraction is a new run and may produce different observations.

Audit records are durable and complete within the POC's local storage limits. Diagnostic traces can be sampled. Correlate assessments, extraction runs, agent runs and tool calls. Track missing evidence, contradictions, correction rates, unsupported citations, processing failures, retries, steps, latency and cost. Local hashes and files do not provide production-grade tamper resistance.

## 9. First validation milestone and open decisions

Before relying on the extraction engine, demonstrate a figure and its context end to end on representative digital reports: native text, a multi-column financial table, a rotated page and a multi-page table. Verify that View source highlights the correct location after zoom/rotation and that year, group scope and unit are interpreted correctly. Scanned-report support remains deferred and unreadable regions must be flagged.

If only a cell or paragraph location is available, display that limitation and use fallback extraction or review for precise provenance. Never fabricate a tighter location. Parser confidence alone is not proof of accuracy.

Still open for validation: broader real-report parser accuracy; detailed accounting mappings; rule-specific applicability questions; live model quality/cost; and real-report reviewer outcomes. Synthetic geometry/coverage tests and real Docling smoke checks have passed as recorded in progress; they are not a production accuracy benchmark. The implementation does not resolve regulatory uncertainty by assumption. Affected cases require review or insufficient evidence.
