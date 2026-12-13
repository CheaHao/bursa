# Business-income screening: design decisions

Recorded: 11 December 2026. This document consolidates the target design. M1/M2 implement the persistent app, extraction and source viewing; M3 implements search, mapping and coverage, with live-model validation pending configuration. Income investigation and financial calculation remain later milestones. See [progress](progress.md) for verification status and the [observability/evidence contract](observability-and-evidence.md) for per-node inputs, processing steps and outputs. [Section 10](#10-decisions-from-the-first-real-report-run) records the decisions made after the first real-report run on 12 December 2026.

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

Before selective investigation, an LLM first pass examines all extracted content in manageable batches and records relevant, context, uncertain and apparently unrelated sections (see [10.6](#106-coverage-scope-and-tiers)). An extraction manifest separately accounts for every physical page. The agent then searches and retrieves relevant evidence and opens adjacent or referenced pages as needed. It does not need the entire 200-page document in each model request. A full first pass and reconciliation reduce omissions but do not guarantee correct understanding; material gaps prevent a pass. See the [coverage design](six-node-workflow.md#5-coverage-prevents-search-only-investigation).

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

## 10. Decisions from the first real-report run

Recorded: 12 December 2026. These decisions came from running the 152-page Heineken Malaysia Berhad 2025 annual report end to end for the first time. Each entry gives the problem observed, the decision and its consequences. Code references are to `backend/bursa` and `frontend/src`.

### 10.1 Extraction

**Two passes over the PDF.** Extraction reads every page twice: first pdfplumber (fast, text layer, word-level geometry), then Docling (slow, layout, paragraphs, tables, reading order). Both outputs are kept. pdfplumber supplies fine number positions; Docling supplies paragraphs that follow column layout. The trace labels these *Pass 1* and *Pass 2* so the restart from page 1 is not mistaken for a loop. Why neither reader is enough on its own, and what this stage outputs, is explained in [10.8](#108-how-extraction-feeds-the-model-review).

**Docling time limit is configurable and defaults to one hour.** Problem: the limit was hard-coded at 600 s. Docling processed about 100 pages in that time, stopped, and returned `PARTIAL_SUCCESS`; pages 101–152 had no structured content and nothing reported it. Decision: `BURSA_DOCLING_TIMEOUT_SECONDS` (default 3600) in `settings.py`. Consequence: a large report can take 15–20 minutes on CPU; the UI shows progress (10.4).

**A partial Docling result is a warning, not a silent success.** Decision: when Docling returns `PARTIAL_SUCCESS`, the run records a warning naming the time limit and the page ranges without structured content, and each affected page gets the reason *"Docling did not finish this page…"*. If Docling succeeds but still misses pages, a separate warning lists them. Docling's own error messages go into the `docling_conversion` trace event. Consequence: the extraction status is `partial` and the warning is shown in red in the evidence workspace.

**Text nested inside pictures is collected.** Problem: Docling classified the whole of a designed page (page 37) as one picture and nested its 30 text items inside it. The adapter skipped pictures and, by default, Docling's `iterate_items` also skips their children, so the page's text was lost. Decision: `iterate_items(traverse_pictures=True)`. Consequence: text inside genuine figures and infographics is now also included as evidence.

**pdfplumber "tables" that are page layout are discarded.** Problem: pdfplumber reported 348 tables against Docling's 84. 221 had one row or one column, 7 were empty, and many had boxes outside the page (two-page spreads stored as one page), for example a navigation strip. Decision: `is_layout_table` rejects candidates with fewer than two rows or two columns containing text, and candidates whose box falls outside the page. Their text is still kept as lines. Consequence: 111 tables kept on the same report, no false *missing geometry* flags; the trace records `skipped_layout_tables` per page.

**Page reasons accumulate.** Problem: the *missing geometry* check ran last and overwrote whatever reason a page already had, hiding image warnings on 28 pages and Docling gaps on others. Decision: `flag_page` appends a reason (separated by ` | `) and only downgrades a successful page; it never replaces an earlier reason.

**"Intentionally left blank" pages are blank.** Print layouts insert such pages so sections start on a right-hand page. Decision: a page whose only text matches `BLANK_PAGE` is status `blank`, so it no longer triggers the Docling-coverage warning. The page keeps its number, so page references stay correct.

**Extraction results are reused only for identical input and settings.** The fingerprint is the PDF hash plus `extraction_config(settings)`: backend, library and model versions, Docling time limit, and version tags for adapter behaviour (`native_table_filter`, `docling_traverse_pictures`, `blank_page_text`). Changing adapter behaviour requires changing a tag (`undecodable_text` was added on 13 December 2026), otherwise old results are silently reused. Consequence: after an extractor change the UI says the extraction is outdated (10.4).

**Pages with undecodable text are flagged.** Problem: on the Heineken report, pages 134–139 contain text that both readers return as codes such as `(cid:7)(cid:8)…`, because the PDF's font has no character map; the pages were reported as read successfully. Decision: a page with 5 or more such codes (counted in lines and paragraphs, not again in their cells and values) is `partial` with the reason *"Some text could not be decoded…"*, and the run records a warning with the page ranges. Tag `undecodable_text: v1` in the extraction config, so earlier extractions show as outdated. Measured on existing data: Heineken pages 134–139 flagged; none in the Bank Islam report.

**Per-page content summaries in the trace, not full text.** Each *Pass 1* page event records element counts, up to five headings, the first eight lines and table sizes. Full text stays in the `raw_extraction` artifact to avoid storing the report twice in the trace.

**Readable text export.** The raw artifact (about 31 MB for 152 pages) is not readable. `GET /extraction/text` returns plain text page by page: Docling paragraphs, headings and tables where Docling covered the page, otherwise pdfplumber lines with a note that columns may be joined. Page status and run warnings are included so gaps are visible.

### 10.2 Coverage model calls

**One tool call per answer, merged if not.** Problem: batch 6 was answered correctly but as two `record_coverage` calls (the second empty). The code required exactly one call and rejected the batch, failing the run. Decision: the request sets `disable_parallel_tool_use: true`; if a reply still has several calls, their items and sections are merged and a `merged_tool_calls` event is recorded. Missing, duplicate and unknown unit checks apply to the merged result (unknown units are handled as described below).

**A cut-off answer splits the batch.** Problem: batch 11 hit the 12,000-token output limit (`stop_reason: max_tokens`). Batches are packed by text size, but answer length grows with the number of units, so a batch of many short units needs a long answer. Decision: `max_tokens` raises `OutputTooLong`, a kind of `RequestTooLarge`; the batch is halved recursively until each part fits, the same path used for requests that are too big to send. Each split is a `split_oversized_request` event with its reason. Consequence: a few extra model calls for dense batches; completed batches are still reused on resume.

**An answer for a unit not in the batch is discarded, not fatal.** Problem: batch 33 of the second Heineken run held part 1 of a two-part table (page 129); part 2 had been packed into the next batch. The model, seeing "part 1 of 2", also answered for part 2, and the batch was rejected for an unknown unit ID, failing the run. Decision: answers for unit IDs that were not sent are dropped and recorded as an `ignored_unknown_units` event; they are never stored. Duplicate IDs within the batch still reject it. Units the model did not answer stay unreviewed, so coverage cannot be over-claimed; their batch is marked partial and is sent again on resume. This rule is a safety net; the cause is fixed by the next decision.

**The parts of one element stay in one batch.** Problem: batch 33 failed because the packer filled batches unit by unit and started a new batch in the middle of a table that `review_units` had cut into parts. The model saw "part 1 of 2" without part 2, so it answered for a unit it could not see, and it labelled a fragment without the rest of its table. Decision: `pack_batches` packs whole elements: all parts of an element go into the same batch. An element larger than a whole batch gets batches of its own, cut at the size limit, with no other element mixed in. When a request is halved (too large to send, or answer cut off), `split_point` cuts at the element boundary nearest the middle and separates parts only when the batch is a single element. Measured on the Heineken report: 3 tables were split across batches before, none after; still 45 batches. Consequence: batch inputs change, so the next run re-reviews batches whose contents moved (at most one full review, about US$0.70 for this report). On the failed Heineken run, all 32 completed batches were unchanged and are reused. The prompt was not changed. Restricting the answer schema to the batch's own unit IDs was considered and deferred: with up to about 125 IDs a batch it needs testing first.

### 10.3 Upload form

**Currency and reported units are no longer asked at upload.** They were stored but unused, and a single report-wide value is wrong for reports that mix scales. Section 7 already requires unit and currency to be taken from each figure's own context. Decision: the form asks only for company, financial year end and the PDF. The API still accepts and validates `currency` and `unit` as optional fields, defaulting to empty rather than an invented `MYR`/`units`.

### 10.4 Interface

**The PDF stays beside every view.** The app is a full-height workspace: a top bar (assessment, status, main action, show/hide PDF), a left rail (assessments, *New assessment*, and the views Overview, Pages, Search, Model review, Trace), the selected view in the middle, and the original PDF on the right. Selecting anything that has a source location (a page cell, search result, review item, document-map section, or a page event in the trace) moves the PDF to it and highlights it. Reason: the tool's purpose is tracing every claim back to the report, and the earlier single scrolling page put the PDF in one card far from the review results and trace. Each pane scrolls independently; below about 1180 px wide the PDF moves under the view, and on phones everything stacks.

**Readability rules.** Body text 15 px and nothing under 12 px; facts are labelled values rather than dot-joined strings; tabular figures for counts; the decision needed from the reviewer is the first thing in the overview. The page map (one cell per page, coloured by status, reasons grouped by page range), the coverage bar (tiers in proportion with exact counts) and the batch strip summarise large lists without dropping any item; the review ledger is filterable by tier and every row stays reachable.


**Processing trace is shown as a tree.** The trace list indents child steps under their parent, uses plain step names and status text (*Completed · 37 ms*, *Running… 12 s so far*), and shows each process event as one summary line that expands to the JSON. Docling progress events are described in words (phase, *page 37 of 152*). Technical IDs are collapsed.

**The workspace says when to re-extract.** `GET /extraction/status` reports whether the current extraction's fingerprint differs from the current settings (`outdated`) and the progress of a running extraction (pass, pages done, total). The evidence workspace shows a *re-extract* notice with a button when outdated, and a progress bar while running, noting that Docling finishes pages in batches. The button is named **Re-extract document**.

### 10.5 Configuration

**`.env` lives in the project root**, next to `.env.example`. The startup script runs the backend from the root and settings read `.env` relative to the working directory. The missing-key message names this location.

### 10.6 Coverage scope and tiers

Problem: the first live coverage run on the 152-page report found every core income disclosure, and none of the income-keyword items it excluded were real misses. But it was noisy. In a random sample of 30 *relevant* items, only about 3–6 would help an income investigation, the rest being climate risk, biographies, navigation labels and liability notes. Most *uncertain* items were single sidebar words. 65% of the 11,702 review units were pdfplumber lines duplicating Docling's text, often with two columns run together. Estimated cost: about $0.69.

**Duplicates and page furniture are not sent for review.** `coverage_scope` runs before batching and excludes two kinds of coverable element:
- **Duplicates:** pdfplumber elements on a page Docling covered, when at least 90% of their words appear in Docling's text for that page. pdfplumber elements on pages Docling missed, and lines Docling did not capture, are still reviewed.
- **Page furniture:** text of up to 6 words (digits ignored) that repeats **in the same place** on 5 or more pages (centres within 6% of the page width and height): running headers, footers, page labels and sidebar navigation. Text containing a figure (`RM5.1`, `1,234`, `12.5`, `66.1%`, `3 million`) is never furniture; years, page numbers and unit labels such as `RM'000` are not figures. Elements without a position are never furniture. Scope `scope-v2` (13 December 2026); `scope-v1` matched on repetition alone and ignored digits, which excluded headline figures (see below).

**Figures and chart labels are never furniture (`scope-v2`).** Problem: the Bank Islam scoring (progress tracker, M3) missed total revenue on the key highlights page and the five-year chart. With digits ignored, *RM5.1 billion* became "rm billion", a key repeated on many pages, so about 50 money figures in that report (revenue, profit, non-fund-based income, gross financing) and about 137 money-like rows in the Heineken report were never sent to the model. Chart labels such as *Total Revenue* were excluded the same way because they repeat across chart pages. Decision: exclude a figure never; require repeated text to sit in the same place on each page, which running headers and sidebars do and chart labels do not. Measured without model calls: in the Bank Islam report furniture fell from 1,376 to 746 elements and the page 7 figures are now sent; in the Heineken report from 3,991 to 3,604, with the sidebar words still excluded. No excluded element contains a figure on either report. Cost: about 150 (Heineken) and 380 (Bank Islam) more elements sent, mostly section labels that repeat in different places. Because `SCOPE_VERSION` is part of the coverage fingerprint, the next run on each report starts a new coverage run.

Excluded elements are recorded in the ledger as `excluded_duplicate` or `excluded_furniture` with a reason, count as accounted for in the coverage summary (`excluded_elements`), and remain searchable and usable as source geometry. On the test report this reduces review units from 11,727 to 2,643. The scope rules are versioned (`SCOPE_VERSION`) in the coverage fingerprint, so changing them starts a new coverage run.

**Four tiers instead of three.** Prompt `coverage-map-v3` defines:

| Tier | Meaning |
| --- | --- |
| relevant | income itself or how it is earned: revenue, other/finance/investment/rental/dividend/royalty income, gains, income by segment or customer, subsidiaries and associates and what they do, income-generating related-party transactions, the statement of profit or loss |
| context *(new)* | not income, but needed to read income correctly: currency and units, revenue accounting policies, consolidation basis and group structure, segment definitions, reporting period |
| uncertain | might contain or affect income; the unit alone does not show it |
| apparently unrelated | everything else, including governance, sustainability, people, risk management, liabilities and expenses that do not include income, and meaningless fragments |

When an element is split into several units with different labels, the element takes the first of uncertain, relevant, context, apparently unrelated. There is no importance or priority tier: the first pass only decides what needs looking at; materiality and screening treatment belong to the investigator and reviewer.

Consequences: earlier coverage runs (v2) are not reused. Precision of the new prompt is not yet measured; it needs a re-run on the test report and the same sample check.

**Measured on the second run (13 December 2026).** Of 12,221 coverable elements, 5,340 (44%) were excluded as duplicates, 3,991 (33%) as page furniture, and 2,890 (24%) were sent for review: 101 relevant, 150 context, 60 uncertain, 2,579 apparently unrelated. The 3,991 furniture elements are 311 distinct texts, almost all sidebar navigation fragments (*Are* 341 times, *Our* 316, *ESG Review* 230, *Malaysia* 191) and running headers (*Heineken Malaysia Berhad Annual Report 2025*, *FY2025*, `RM'000` rows). None contains an income word (revenue, income, rental, dividend, interest, royalty, sales, gain, profit). Two near-misses are noted in 10.7.

### 10.7 Known issues not yet addressed

- pdfplumber text lines run across side-by-side columns. Docling paragraphs are the readable source; pdfplumber lines are kept for geometry and are mostly excluded from coverage as duplicates (10.6).
- `value` elements include page numbers and years (669 years on the test report), and repeated sidebar words are stored as separate paragraphs. Later numeric steps must filter these.
- The extraction job runs in a background thread that Ctrl+C does not stop; the backend waits for it to finish before exiting.
- One HTTP 500 was reported after **Resume workflow** and not reproduced; the backend log is needed.
- An element larger than one batch (over about 36,000 characters) is still reviewed in separate batches, part by part. Answers for parts outside a batch are discarded (10.2). None occurs on the Heineken report.
- **Near-duplicates are reviewed twice.** pdfplumber joins sidebar words to the line beside them (*"Annual 21.4 Credit risk (continued)"*), while Docling leaves the sidebar out. In a short line one extra word drops the overlap below 90%, so the line is sent although Docling's version is also sent. On the second Heineken run, 264 of the 265 pdfplumber elements reviewed were on pages Docling covered; they were labelled 253 apparently unrelated, 9 context and 3 uncertain. Effect: about 9% extra review units and some ledger noise, no misses. Possible fix: ignore page-furniture words when measuring overlap. Not done yet; it changes batch inputs (a few cents on this report).
- **Continuation headings can be excluded as furniture.** Headings repeated in the same place on 5+ pages, such as *"21. FINANCIAL INSTRUMENTS (CONTINUED)"*, are still excluded under `scope-v2`; *"for the year ended 31 December 2025"* no longer is, because it moves. The note text under them is still reviewed, but the model sees those passages without the heading that names the note.

### 10.8 How extraction feeds the model review

This section records, in plain terms, explanations worked through on 13 December 2026 while reading the second run's coverage summary. Figures are from the Heineken report.

**Neither reader is enough on its own.**

| | pdfplumber | Docling |
| --- | --- | --- |
| Exact position of each word and number | yes | rough boxes only |
| Single numbers as separate pieces | yes | no |
| Readable paragraphs on multi-column pages | no: reads straight across, joining columns | yes |
| Headings and tables as structures | weak (111 tables after filtering layout boxes) | yes |
| Speed on 152 pages | seconds | about 15 minutes |
| Can miss content | rarely | yes: time limit, text inside pictures (10.1) |

Without Docling, the model would judge jumbled lines such as *"disclosures aligned with the Securities · Further details on our sustainability journey · Their concerted actions have been"* (three columns of page 5 joined). Without pdfplumber, no figure could be highlighted exactly in the PDF, and pages Docling drops would vanish with no second copy to reveal the gap.

**What extraction outputs.** One extraction run of evidence elements, each with an ID, page, kind (heading, paragraph, table, cell, value), text, source reader and position, plus a status and reasons for every page, the search index, the raw artifact and the readable-text export. The Heineken report gave 26,166 elements:

| Kind | pdfplumber | Docling |
| --- | ---: | ---: |
| Paragraphs (lines) | 7,143 | 3,781 |
| Single numbers (`value`) | 6,081 | 0 |
| Table cells | 2,571 | 5,293 |
| Headings | 300 | 751 |
| Tables | 111 | 135 |

The two readers are linked. For example, the value *RM810,000* on page 141 comes from pdfplumber with its exact box, and its `context_ids` point to the Docling table cells it sits in. pdfplumber proves where the figure is; Docling says which table, row and column it belongs to.

**Why pdfplumber produces more elements but only 9% of what the model reads.**

| Step | pdfplumber | Docling |
| --- | ---: | ---: |
| Elements extracted | 16,206 | 9,960 |
| Not coverable: single numbers and cells (reviewed as part of their table or paragraph) | −8,652 | −5,293 |
| Page furniture (10.6) | −1,949 | −2,042 |
| Duplicate of Docling's text for the page (10.6) | −5,340 | not applicable |
| **Sent for review** | **265** | **2,625** |

The duplicate check runs in one direction only: a pdfplumber line is compared with Docling's text for the same page, and Docling's version is the one the model reads. pdfplumber's remaining lines are mostly the same sentences in column-joined form. Its extra elements are positions of numbers and lines, used for highlighting and search, not for review. A pdfplumber line is reviewed when Docling did not cover its page (1 element on this run) or when its words are not in Docling's text; the second case also catches the near-duplicates listed in 10.7.

**Nothing excluded is deleted.** Excluded elements stay in the ledger with their reason, count as accounted for, remain searchable, and keep their geometry for highlighting.

