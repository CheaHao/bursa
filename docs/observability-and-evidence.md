# Observability and evidence traceability

Implemented for M2/M3, 11 December 2026. This is a local POC, not a production audit service. See [progress](progress.md) for live-model validation status.

## What every executed node records

Every node invocation creates a distinct persisted span; retries and resumed nodes are additional records, not replacements. A workflow-execution record groups a run, with child records for nodes, extraction, coverage batches, model calls, investigator tools and reviewer source annotations.

| Part | Recorded data |
| --- | --- |
| Input | Exact JSON or immutable record references; assessment/thread ID; original PDF hash/version/metadata; extraction or coverage run IDs |
| Process | Timestamped intermediate steps, page results, cache reuse, parser progress/fallbacks, token counting, retries, validation and persistence operations |
| Output | Exact returned JSON or versioned output references; failures and interruptions have explicit output records too |
| Execution | Name/category, parent record, status, start/end time, duration and OpenTelemetry trace/span IDs |
| Artifacts | Local JSON artifacts with SHA-256 and byte length; reads check integrity |

Open **Processing trace** in the assessment workspace, select a step, then inspect **Input**, **Process** (one summary line per event; click to see the full data), **Output** and the technical IDs & metadata. Referenced artifacts have inspection links. Inputs containing the PDF itself use its preserved document reference and hash rather than duplicating PDF bytes in JSON.

Model traces preserve the actual system prompt, messages, tool schema, model name, prompt version, token-count process, raw response artifact and validated output. API keys/authorization headers are excluded. Usage and estimated cost are recorded when returned; estimates are not invoices. If a process dies before usage is recorded, the interrupted output says actual usage may be unknown. Retention of local request/response artifacts means report content remains inspectable in the POC data directory.

Trace statuses include running, completed, paused, blocked, failed and interrupted. A blocked model call is not completed coverage. Startup recovery marks unfinished spans explicitly interrupted and preserves inputs and existing process steps. Persisted records are correlated with OpenTelemetry IDs; no external tracing service or collector is required or configured by this implementation.

## Document-to-value lineage

```text
Original PDF hash and document version
  -> extraction run (parser/model-package versions, configuration, raw output)
  -> physical page manifest (dimensions, rotation, CropBox/origin, extraction status)
  -> evidence ID (text/table/cell/value, native or Docling provenance)
  -> bounding box and contextual headers/units
  -> first-pass coverage result and document-map proposal
```

Fine numeric positions use native text geometry where available. Tables and their cells retain source relationships; source context includes row labels, column labels and nearby disclosures. One evidence item can have multiple page regions. Printed page labels remain null unless actually established; physical PDF pages are one-based. Coordinates are normalized in the original displayed-page orientation and account for CropBox offsets; viewer rotation/zoom is applied separately.

The PDF viewer highlights the selected value in amber and contextual evidence in blue. Missing/coarse geometry is labelled. A reviewer may drag a region and save text plus rationale; this becomes a distinct reviewer-supplied record, not an automatic extraction or completion of model coverage. The system does not infer financial classification merely from a highlighted number.

Original-PDF and artifact reads check hashes. This detects changed files; it does not provide production-grade immutable storage or protection against someone modifying the local database and files together.

## Extraction versions and coverage

**Re-extract document** creates a new run and preserves earlier evidence and raw artifacts. The workspace shows a notice when the current extraction was made with different settings, and a progress bar while extraction runs (pass 1 pdfplumber, pass 2 Docling). Search defaults to the latest extraction. Previous evidence IDs remain readable. New extraction invalidates current coverage/result references and moves the graph back to coverage; it does not reuse old review approval for a new evidence version.

Every physical page has a status. Digital text, blank pages (including *intentionally left blank* pages), partial extraction, image regions, unsupported scans and failures remain distinct. A page can carry several reasons, joined by ` | `; a later check never replaces an earlier reason. Docling failure produces an explicit native fallback warning and partial status rather than silently claiming full layout extraction. A partial Docling result, for example when `BURSA_DOCLING_TIMEOUT_SECONDS` is reached, produces a run warning that names the pages without structured content. Text the PDF font cannot decode (5 or more `(cid:N)` codes on a page) makes the page partial and adds a run warning.

Coverage accounts for every extracted coverable element. Elements that duplicate Docling's text for the same page, and short text without figures repeated in the same place on 5 or more pages (headers, footers, sidebars), are recorded as excluded with a reason; the rest are reviewed in bounded batches and labelled relevant, context, uncertain or apparently unrelated. Numeric tokens/cells are retained as source observations without duplicating them as independent first-pass obligations when their parent text/table is already reviewed. Large tables are divided into row-oriented units with repeated headers. All parts of one element are packed into the same batch; an element larger than a batch gets batches of its own, and halving a request cuts at an element boundary where one exists. Missing unit responses remain unreviewed; duplicate IDs reject the batch. Answers for unit IDs that were not in the batch are discarded and recorded as an `ignored_unknown_units` event, never stored. Model requests disable parallel tool calls; if an answer still arrives as several tool calls they are merged before these checks. An answer cut off at the output limit splits the batch in half, recursively, until each part fits. Successful batches are cached only for identical extraction, input, prompt and model configuration. Failure of a later batch does not erase earlier outputs.

The document map is an evidence-anchored LLM proposal. Existing IDs prove source anchoring, not correct interpretation. Relevant and uncertain content still needs the later investigator and human review. A complete first pass requires all review units and no unresolved page extraction gaps; it is never an overall screening result.

## Missing API configuration

Without ANTHROPIC_API_KEY, extraction and search work, but coverage records a blocked model span and the assessment shows **needs configuration**. Configure the key locally, restart the backend, then select **Resume workflow**. The graph resumes coverage using the preserved extraction and any completed batches. There is no automatic fallback to an unlabelled mock model.

The investigator (M4) needs the same key; without it the investigation node records a blocked model span and the assessment shows **needs configuration**. The reviewed business-income calculation (M5) needs no model and no key. Existing M1 mock assessments retain their mock mode; new assessments use evidence mode by default.

## Investigation records

Each investigation round is one session (`inv_sessions`: status, turns, paused reason, the reviewer's note). Each model turn is a `haiku_investigator_turn` model span holding the full request and the saved response artifact; each requested tool call is stored in `inv_calls` before it runs and traced as a `tool` span with its input and result or refusal. A restarted node runs saved calls without asking the model again. Proposals are rows in `inv_records`, tied to the extraction run and the call that made them; re-running a call does not create a second record. Proposals from an older extraction are kept but hidden from the agent and the view.

After a session closes, the second check runs once as the `investigator.verify` node. Its model call is a `verifier_check` model span with the full request and the saved response artifact. Each verdict is an `inv_records` row of kind `verification` (agree, disagree, cannot_tell, not_checked), and the run itself is a `verification_run` row (completed, failed or skipped, with the error or reason). Comparisons with the company's own Shariah disclosure are rows of kind `disclosure_check` (matched or differs). Every income figure records its `source_kind`: audited financial statements, notes, the company's Shariah disclosure, or elsewhere in the report. The provisional ratio counts audited figures only; anything resting on another source is listed under `not_counted` with its reason. A question can name parts of group total income the report does not show (`components`), and a withdrawal records the session that made it (`withdrawn_session`). The provisional calculation also lists audited income left out of group total income (`left_out_of_total`), differences between the company's stated total income and the audited parts (`total_income_differences`), and the company's disclosure pages and whether they have been compared (`company_disclosure_pages`, `compared_with_disclosure`). While any audited income figure is unclassified, `ratio_percent` is empty, `complete` is false and `ratio_bounds_percent` gives the range from classified items alone to every unsettled item counted in full. A session stopped after three turns of refused calls has the status `paused_refused`. Investigator searches that fall back to partial matches say so (`match: some words`, with `matched_words` per result). The reading log keeps tables compacted (separator rows and padding removed, up to 1,500 characters) so their figures are visible. A repeated `compare_with_disclosure` on the same pair returns the existing `disclosure_check` without recording a new one. The provisional calculation compares the company's declared non-compliant income with the non-compliant income found (`non_compliant_comparison`: declared, found, difference and direction `matches`, `company_declares_less` or `company_declares_more`). A figure taken from an extracted table records the labels of the rows where its amount appears (`row_labels`), read from the table's cells. Tool calls past the per-turn limit are stored with the status `not_run` and a reply naming which calls of the turn ran. The provisional calculation lists every company-stated total income with whether it matches the audited parts (`company_total_checks`), and the second check's request carries the same reconciliation as `group_total_income_check`. A figure whose currency is not shown on its page or in its cited evidence is refused, as is a question that only repeats what an open question asks; both refusals are kept as rejected tool calls with their reason. The second check's request carries tables compacted (up to 4,000 characters) and each figure's `row_labels`. The provisional calculation lists the company disclosure figures the report shows but no figure records (`disclosure_not_recorded`: its stated total income and its declared non-compliant income, with their pages); until both are recorded the disclosure is not compared. A figure's withdrawal also withdraws the records that rest on it, each with `withdrawn_with` naming the figure, and the tool's reply lists them (`also_withdrawn`). The non-compliant comparison also gives the settled figures apart from those awaiting a person's decision (`found_settled`, `difference_settled`, `awaiting_decision_fact_ids`).

## Review ledger and reviewed calculations

Every reviewer decision is an append-only row in `review_ledger`: subject, action, the reviewed values or allocations, evidence IDs, the reason, the review round and the time. Nothing is updated or deleted; an item's current state is its latest row, and **Undo** is a `reopen` row. Each batch of decisions is traced as a `review_ledger_decision` span with the decisions, the revision it was based on and the new revision; a batch based on an older revision is refused (HTTP 409) and records nothing. Accepting a review carries the ledger revision it was made on and is refused if the ledger has moved on.

Each frozen calculation is a row in `calculations`: version number, trigger (`workflow` or `recalculate`), the operation key that makes it repeat-safe, ledger revision, `calculation_version`, outcome and ratio, the canonical JSON of the snapshot and of the result, and the SHA-256 of each. Freezing is traced as a `reviewed_calculation` span (category `calculation`) whose input is the whole snapshot and whose output is the version and both hashes; in the workflow it runs inside the `calculate_and_report` node. Versions are never changed. Replay recalculates a version from its stored snapshot alone and reports whether the snapshot is intact, whether the result hash matches, the fields that differ and `model_calls: 0`. The assessment's `result` is the latest version's summary (outcome, ratio, settled ratio, numerator, denominator, version, ledger revision, result hash, explanation and scope note). The node 5 review request carries the ledger's revision and the preview outcome, so the paused review shows what accepting would freeze.

## Run timeline and dossier

The timeline is computed from the traces on request; it adds no records. A run's `workflow_execution` trace is closed before the run's outcome is published to the assessment (and before the runtime takes the next run), so an assessment that shows ready for review, completed or failed never has a run still marked running. Tokens and estimated cost come from each model call's recorded usage (`input_tokens`, `output_tokens`, cache fields, `estimated_usd`), and refusals from each tool call's recorded status. Each dossier export is a `export_dossier` span (category `report`) whose output holds the dossier version, `content_sha256`, the calculation's `result_sha256` and whether the replay at export matched. The dossier JSON carries the frozen snapshot and result, so `python -m bursa.dossier verify <file>` reproduces the calculation without the database or a model. General logs hold only diagnostics (an assessment ID and a traceback on failure); inputs, outputs and model responses stay in the hashed trace artifacts.

## Local inspection APIs

All resources are scoped to the assessment. Evidence, trace and artifact IDs from another assessment return 404.

| Endpoint under `/assessments/{id}` | Purpose |
| --- | --- |
| GET `/extraction` | Latest extraction and full page manifest; optional run_id reads an earlier version |
| GET `/extraction/status` | Whether the current extraction is outdated for the current settings, and progress of a running extraction |
| GET `/extraction/text` | Plain-text reading of an extraction, page by page, with page status and run warnings; optional run_id |
| POST `/extractions` | Create a new extraction version and invalidate downstream state |
| GET `/evidence` | Paginated/page-filtered evidence listing |
| GET `/evidence/search?q=...` | FTS5 search in current extraction; itself records a tool trace |
| GET `/evidence/{evidence_id}` | Evidence and contextual source records |
| POST `/evidence/manual` | Save a reviewer region, text and rationale |
| GET `/coverage` | Batch status, element ledger, page gaps and proposed document map |
| GET `/investigation` | Investigation sessions, the second check's latest run and verdicts, every tool call with its input and result, proposals for the current extraction (questions, facts, classifications, denominator parts, reference links, reconciliations, contradictions, clarification drafts, provisional calculations), a count of proposals from older extractions, and a fresh provisional calculation |
| GET `/ledger` | The reviewer's workspace: the snapshot as it stands, the preview result, the decision history, frozen versions, whether decisions changed since the latest version, and the policy choices |
| POST `/ledger` | Record a batch of decisions based on a stated ledger revision (409 if stale, 422 with the reason if a decision is invalid) |
| POST `/calculate` | After completion, freeze a new version from the current ledger revision |
| GET `/calculations` | Frozen versions with their hashes |
| GET `/calculations/{version}` | One version's snapshot and result |
| POST `/calculations/{version}/replay` | Recalculate from the stored snapshot without a model and compare the hashes |
| GET `/timeline` | Each workflow run's stages, statuses and timings, model calls with tokens, estimated cost and model/prompt versions, tool calls and refusals, and errors (each counted once, where it started); totals by model step; the latest round's refused calls with reasons and the second check's verdict counts |
| GET `/dossier` | The dossier for a frozen calculation version (`version`, default latest) as JSON; `download=true` sends it as a file. 404 before anything is frozen |
| GET `/dossier.html` | The same dossier as a self-contained printable page |
| GET `/traces` | Execution records with timing/status/parent relationships |
| GET `/traces/{trace_id}` | Input, process steps, output and usage metadata |
| GET `/artifacts/{artifact_id}` | Integrity-checked artifact metadata and JSON content |
| GET `/document` | Integrity-checked original PDF |

The coverage prompt/schema is versioned in code. Deterministic tests exercise schema violations, missing IDs, restarts, batch caching, a 200-page synthetic report and the actual Anthropic SDK request contract through a fake HTTP transport. Live model quality cannot be inferred from those tests; it needs a configured key and adjudicated report examples.
