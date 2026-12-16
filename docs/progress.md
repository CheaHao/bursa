# POC implementation progress

Updated: 16 December 2026 (Asia/Kuala_Lumpur).

**Current state: M1–M5 completed. M6 is built (dossier, run timeline, browser flow) and waits for its live acceptance run: a person's review of a real report, and approval for live evaluation on more reports.** New assessments extract real evidence, expose exact source positions and record per-node input/process/output traces. M3 does not silently substitute mocked model coverage. The M4 investigator proposes income facts, classifications and a provisional ratio. In M5 the reviewer accepts, corrects or rejects each proposal with a reason on the **Review & result** screen; accepting the review freezes a Decimal calculation as a numbered version that replays without a model call. The result is a pass or fail of the business-income screen only, or insufficient evidence. Each frozen version exports as a printable dossier and a JSON file that re-checks without the database or a model; **Timeline** shows every run's stages, timings, refusals and errors, and links to the LiteLLM portal for model calls, tokens and cost. See [implementation plan](implementation-plan.md) and [observability/evidence contract](observability-and-evidence.md).

## Status and next action

Allowed milestone statuses: **Not started / In progress / Blocked / Done**. Mark Done only when the milestone acceptance checks pass; record commands/results and relevant artifacts. A checked implementation task is not proof that its entire milestone is complete.

**Next action:** the user reviews the Heineken reference run (round 13, still *ready for review*) on **Review & result**, accepts it, and checks its dossier. That is M6's real-report acceptance run. Then, if approved (it costs money), run live on more representative public reports and adjudicate their coverage.

| ID | Milestone | Status | Verification evidence |
| --- | --- | --- | --- |
| M1 | Local application and LangGraph skeleton | Done | 7 backend tests, frontend build and 1 real-browser test passed; details below |
| M2 | PDF extraction and source highlighting | Done | Real Docling smoke checks; geometry/integrity/versioning tests; evidence browser test |
| M3 | Search index, document mapping and coverage | Done | Controlled tests pass, including 200 pages. Live runs on two reports (152 and 137 pages) accounted for every element; furniture rule fixed (`scope-v2`) and undecodable pages flagged after the scoring. 37 backend tests and both browser suites passed (2026-12-13). Adjudicated evaluation deferred to M6 |
| M4 | Investigator subgraph and screening tools | Done | Scripted acceptance test passes: follows Note 28 from page 1 to page 7, finds and resolves a RM30k difference from the continuation page, and pauses for the undisclosed cinema share of rent. 44 backend tests, frontend type-check and build, and both browser suites passed (2026-12-13). No live Haiku run yet |
| M5 | Human review, ledgers and calculation | Done | Threshold (below, exactly 5%, just under 5% shown as 5.0000%, above), allocation, overlap, double-counting, insufficient-evidence and replay tests pass; a correction after completion freezes version 2 and leaves version 1 unchanged. 100 backend tests, TypeScript check and build passed (2026-12-14). Checked by hand in a browser on a copy of the Heineken data. Browser suites not run (ports in use by the user's servers) |
| M6 | Dossier, execution timeline and end-to-end validation | In progress | Built and tested: 103 backend tests, TypeScript check and build, and all three browser suites passed (2026-12-14), including a new browser test of the whole review-to-dossier flow. A dossier built on a copy of the Heineken data reproduced from its file. Remaining: a person's acceptance of a real report on the user's data, and live evaluation on more reports (needs approval) |

## M1. Local foundation and graph skeleton

- [x] Scaffold Python/FastAPI backend, React/Vite frontend and single local worker.
- [x] Create SQLite application storage, FTS5 search capability and separate checkpoint file.
- [x] Implement six main nodes and Agent/Tools investigation subgraph with mocked processing.
- [x] Add upload/status/run/review APIs and browser status polling.
- [x] Implement interrupt/resume, repeat-safe writes and dependency/environment/startup instructions.

Acceptance: assessment can pause, survive restart and resume the same thread without duplicate review records.

Blockers: none for M1. API access is not needed for the mock workflow.

Verification (2026-12-11):

- `.venv/Scripts/python.exe -m pytest -q --basetemp=.cache/pytest-m1-2 --tb=short`: **7 passed**. Includes a pause and resume in two separate Python processes using the same assessment/thread; pending submission recovery; stale/duplicate review protection; single-worker enforcement; and file/metadata validation.
- `npm.cmd run build` from `frontend`: **passed**, TypeScript check and Vite build.
- `npm.cmd run test:e2e` from `frontend`: **1 passed (9.2s)**. Real Chromium exercised upload, mock run, browser reload, a second review round and mock completion. Test servers shut down cleanly with normal local process permissions.
- [Browser smoke-test source](../frontend/e2e/workflow.spec.ts), [backend acceptance tests](../tests/test_m1.py), [local startup instructions](../README.md#run-locally-on-windows).
- Screenshot captured and visually inspected at `frontend/test-results/m1-workflow.png` (generated/ignored artifact).

An initial sandboxed browser run passed its assertions but required manual cleanup of its own test servers; the subsequent run with normal process permissions passed and exited cleanly. The default system pytest temp directory was inaccessible in this environment, so tests use disposable workspace-local `.cache/` paths.

Historical M1 boundary: PDF parsing/source viewing and populated search were not yet implemented at M1 completion; those are now supplied by M2/M3. The income investigator and numeric screening result remain deliberately unimplemented until M4/M5.

## M2. Extraction and source highlighting

- [x] Integrate Docling and preserve originals/raw exports with stable evidence IDs.
- [x] Account for all pages, partial failures and unreadable regions.
- [x] Normalize geometry, physical/printed pages and rotation; add pdfplumber fallback.
- [x] Build PDF.js value/context highlighting and labelled manual region selection.
- [x] Verify digital, cropped, rotated and continuation-table examples.

Acceptance: figures, labels, headers and units point to correct original locations; coarse/missing positions are explicit.

Verification (2026-12-11):

- Real Docling with downloaded local layout/table models extracted a two-page synthetic report including a 90-degree page: completed, no warnings, 36 Docling observations including table cells. Evidence/artifacts retained under `.cache/docling-verified-5edbj6xd` for this local verification.
- A separate real Docling CropBox check matched the normalized x-coordinates of the `2,000` cell against pdfplumber's fine numeric location. Geometry is tested in regression fixtures rather than assumed from parser output.
- Full backend suite: **22 passed** (`.venv/Scripts/python.exe -m pytest -q --basetemp=.cache/pytest-m23-trace-verified --tb=short`). Includes M1 regressions, crop/rotation, unsupported scan gaps, artifacts/source hashes, cross-assessment isolation, extraction-version retention/invalidation and reviewer-resume input artifacts.
- Frontend TypeScript/Vite build passed. Evidence Chromium acceptance passed: upload, search, value/context highlight, rotate/zoom, manual selection and inspection of input/process/output. Source: [evidence browser test](../frontend/e2e/evidence.spec.ts).
- M1 Chromium regression also passed (1 test), preserving the prior mock review/round-trip behavior. The evidence suite passed separately (1 test); both test servers exited cleanly.
- Generated browser artifacts are under `frontend/test-results/evidence/` and ignored by Git. Synthetic financial fixtures are generated by [pdf_fixtures.py](../tests/pdf_fixtures.py); they are not real issuer screening results.

Limitations: broader public-report accuracy benchmarking remains future evaluation. OCR is deferred. Image/text gaps and parser fallback are explicit partial statuses. Local hashes detect changes but are not production immutable storage.

## M3. Search, mapping and coverage

- [x] Implement SQLite FTS5 retrieval with bounded source context.
- [x] Implement evidence-anchored section/note mapping using Haiku's strict tool schema; verify the actual SDK request contract through a fake HTTP transport.
- [x] Review all extracted elements in bounded batches; persist explicit coverage states and versioned prompt/model inputs/outputs.
- [x] Handle omitted/unknown IDs, oversized tables, page gaps and uncertain continuations without claiming completeness.
- [x] Demonstrate page/element accounting for a 200-page synthetic report using controlled model responses.
- [x] Run live Haiku mapping/coverage validation with a configured backend API key. *Live runs on two reports (2026-12-13). Adjudicated report examples deferred to M6.*

Acceptance: all content is accounted for; missing/uncertain coverage remains visible; no full-report prompt is required.

Implementation verification (2026-12-11): the **22 passing backend tests** include complete 200-page accounting in bounded batches, omitted and invented model IDs, completed-batch reuse after later failure, request token-count/strict-schema contract, missing-key behavior and checkpoint resume without re-extracting. The SDK transforms unsupported strict-schema constraints for the provider while Pydantic retains local validation; this is checked in the fake HTTP transport test. A process killed inside a trace is recovered as interrupted with preserved input/process and an explicit interrupted output. No live model calls or API credits were used by these tests.

Blocker (resolved 2026-12-12): ANTHROPIC_API_KEY is now configured in the project-root `.env`.

Live verification (2026-12-13), Heineken Malaysia Berhad 2025 annual report, 152 pages, prompt `coverage-map-v3`:

- All 45 batches completed. 12,221 coverable elements accounted for: 5,340 excluded duplicates, 3,991 excluded page furniture, 101 relevant, 150 context, 60 uncertain, 2,579 apparently unrelated, 0 unreviewed. 148 document-map sections recorded.
- The coverage run is marked **partial**, by design: 34 pages contain images whose embedded text is not read (OCR deferred), so complete coverage cannot be claimed (design decisions §10.6).
- *Relevant* now holds the core income disclosures: revenue note 13 and 13.1, finance income note 14, segment information and major customers, net gains on financial instruments, subsidiaries and principal activities, significant related-party transactions, the statement of profit or loss, highlights and five-year figures, and the total-income table on pages 112–113. Noise remains: the brand list on page 3, and expense-breakdown fragments from a page 15 chart.
- A search of the context, uncertain and apparently unrelated tiers for income wording (other, rental, dividend, interest or finance income, royalties, gains, sale of goods, segment revenue) found only an IFRS S2 cross-reference table.
- Backend suite: 36 passed; frontend type-check and build passed. Browser suites not re-run (app servers were running on the test ports).

Second report (2026-12-13), Bank Islam Malaysia Berhad Integrated Annual Report 2025. The uploaded PDF is only its first 137 pages (to about printed page 135): it has the leadership statements, management discussion and business review, but not the financial statements, notes or Bursa's Shariah screening disclosure (printed pages 221–384). All 36 batches completed; 221 relevant, 170 context, 267 uncertain, 3,110 apparently unrelated, 6,820 excluded duplicates, 1,376 excluded furniture.

- **Draft answer list, not adjudicated.** 19 income disclosures were listed from the report text before the model's labels were read (key highlights, leadership statements, GCFO review, segment reviews, 5-year summary, value-added statement, quarterly table, Treasury & Markets). It was drafted by the assistant and has not been confirmed by a reviewer.
- **Recall 17 of 19.** Both misses are headline figures on chart-style pages (page 7 key highlights, page 103 five-year chart): the label *Total Revenue* and the figure *RM5.1 billion* were excluded as page furniture, so the model never saw them. Cause: the furniture rule ignores digits, so *RM5.1 billion* counts as "rm billion", which repeats on many pages. About 50 money figures were excluded this way in this report (for example RM557.2 million PAZT, RM638.4 million non-fund-based income) and about 137 money-like rows in the Heineken report. Recorded in design decisions §10.7.
- **Precision, by the assistant's reading of all 221 relevant items:** about 73 state income or income figures; about 62 describe the businesses and subsidiaries that earn it (the product list on page 11, business descriptions on page 123); about 86 are noise (contents-page entries, financing growth and financing mix, strategy goals, assets under management). About a third are income disclosures, about 60% including business descriptions. 32 of the income items are bare chart numbers (for example "3,168") that only make sense with their chart.

Follow-up (2026-12-13): the furniture rule was fixed (`scope-v2`: figures are never furniture; repeated text must sit in the same place on each page) and pages with undecodable font codes are now flagged (Heineken pages 134–139). Both reports were measured again without model calls: no excluded element contains a figure, and the page 7 and page 103 headline figures in the Bank Islam report are now sent for review. The two reports were not re-reviewed by the model, by decision; the recall and precision figures above are from `scope-v1`. 37 backend tests passed. Both browser suites passed afterwards (mock workflow 1/1; evidence: extract, search, highlight, rotate, annotate and trace inspection 1/1).

Adjudicated evaluation is deferred to M6, by decision (2026-12-13): no agreed answer list exists for either report. The recall (17 of 19) and precision (about a third) above come from the assistant's unreviewed draft list and must not be read as measured accuracy. M6 should evaluate against reviewer-confirmed answer lists, including a full report with its financial statements.

## M4. Investigator subgraph and tools

- [x] Connect Haiku to the Agent/Tools loop and persist case state (`inv_sessions`, `inv_calls`, `inv_records`).
- [x] Implement evidence, note lookup, policy, proposal, reconciliation and provisional-calculation tools (20 tools, `backend/bursa/investigation.py`; policies in `backend/bursa/policies.py`).
- [x] Add targeted native re-extraction and clarification drafts without external sending.
- [x] Validate schemas/source IDs; implement retries, bounded context and 60-turn session limit.
- [x] Demonstrate distant-note investigation, discrepancy resolution and missing-evidence pause (`tests/test_investigation.py`, fixture `investigation_pdf`).
- [x] Investigation view in the interface: status and paused reason, questions, facts with links to the PDF, classifications, denominator, references, reconciliations, contradictions, unsent drafts, provisional ratio and every tool call.

Acceptance: agent chooses investigation actions and records evidence-backed proposals; gaps remain unresolved rather than fabricated.

Dependencies: M3; policy definitions seeded from existing reference.

Verification (2026-12-13): `uv run pytest -q tests` 44 passed; `tsc --noEmit` and `vite build` passed. Tests cover the scripted acceptance run through the real graph and API; rejection of unknown, other-assessment and older-extraction evidence IDs, amounts not printed in the cited figure, invalid arguments, unknown policies and company-only denominator parts; review-required policies kept out of the provisional numerator; the turn-limit pause; restart without a repeat model call; two transient retries and the tool request through the real SDK with a fake HTTP transport; and stale proposals hidden after re-extraction. The model in these tests is scripted: live Haiku investigation quality and cost are not measured. Both browser suites passed afterwards (mock workflow 1/1, evidence 1/1). Decisions in design decisions §11.

## M5. Human review, ledgers and calculation

- [x] Build separate numerator/denominator ledgers with decimal values and overlap relationships (`backend/bursa/review.py`, table `review_ledger`; breakdowns from reconciliations, overlap and double counting blocked).
- [x] Seed policy versions and require unresolved applicability confirmation (`policy:<id>` applies / does not apply; policies from M4's `sc-business-income-2026-12-11`).
- [x] Support reviewed corrections, rejection and return to investigation with revision history (append-only ledger with reasons and Undo; sending the review back keeps the decisions; stale decisions refused).
- [x] Validate/freeze inputs and calculate strict benchmark results using Decimal (snapshot + pure `calculate`; table `calculations` with SHA-256; strict test before rounding).
- [x] Test threshold/allocation cases, unresolved evidence and calculation replay (`tests/test_review.py`, 8 tests).
- [x] **Review & result** screen (`frontend/src/LedgerView.tsx`): result preview with what is still needed, group total income parts, figures and treatments with editors, policies awaiting confirmation, questions and checks, company disclosure lines, frozen versions with replay, decision history.

Acceptance: reviewed values are traceable; boundary cases are correct; saved calculations reproduce without model calls.

Dependencies: M4. Accounting/policy uncertainty blocks affected cases, not the whole scaffold.

Verification (2026-12-14):

- `.venv/Scripts/python.exe -m pytest -q tests --basetemp=.cache/pytest-m5-all -p no:cacheprovider`: **100 passed**. `tests/test_review.py` covers:
  - **Thresholds:** exactly 5% fails; 2,624.99 / 52,500 passes although it is shown as 5.0000%; 5.7143% fails. Every correction is kept with its reason.
  - **Allocations:** rent split 0.4 cinema tenant / 0.6 permissible waits for the policy's confirmation, then passes at 1.2762%. Also treating the total it belongs to is blocked as overlap.
  - **Invalid decisions:** shares that do not add to 1, a non-classifying policy, a missing reason, a figure that is not live, a non-number and a stale revision. All are refused, and nothing is recorded.
  - **Insufficient evidence:** undecided figures (one task each, the parts of group total income shown as waiting for them), a missing part, mixed currency, group total income of zero or less, coverage gaps and a year before the benchmark.
  - **Fail on settled items:** it stands while other items are undecided; a permissible case gives insufficient evidence with the range.
  - **Questions, contradictions and double counting.**
  - **End to end, through the API and the real graph:**
    - 422 for a bad allocation and 409 for stale decisions or a stale accept;
    - accepting completes with a pass at 1.2762%, and replay matches;
    - a correction after completion freezes version 2 at 2.5143%, and version 1 is unchanged;
    - a tampered snapshot replays as not matching;
    - traces include `review_ledger_decision`, `reviewed_calculation` and `calculate_and_report`.
- `npm run build` from `frontend`: TypeScript check and Vite build **passed**.
- Heineken, on a copy of round 13's records:
  - Before any decision: insufficient evidence.
  - Figures accepted, the question closed, share of profit confirmed absent, coverage acknowledged and other income's treatment left undecided: **fails** at 99.7708% on settled items, with the RM1,010k under-declaration warning.
  - Other income accepted as alcohol: fails at 100%.
  - In a browser on the same copy: decisions recorded, accepting froze version 1, and **Replay** showed an identical result. The user's own assessment was not changed.
- Not run: both browser suites (ports 8000 and 5173 are used by the user's servers). No model calls were made. Decisions in design decisions §12.

## M6. Dossier and end-to-end demonstration

- [x] Export JSON and printable HTML dossier with evidence, coverage and review history (`backend/bursa/dossier.py`; `GET /dossier`, `GET /dossier.html`; `python -m bursa.dossier verify <file>` reproduces it offline).
- [x] Add local graph/model/tool timeline, token usage, estimated cost and diagnostic telemetry (`GET /timeline`; **Timeline & cost** view; errors counted once where they started).
- [x] Complete mocked backend/graph tests and browser smoke flow (`tests/test_dossier.py`; `frontend/e2e/review.spec.ts` seeded by `tests/e2e_seed.py`; browser test ports configurable).
- [ ] Run explicit live-model evaluation on representative public reports. *Costs money: waits for approval. Heineken (13 rounds) is measured; more reports and adjudicated coverage are not.*
- [x] Finish setup/usage instructions, measured results and known limitations (README: end-to-end walkthrough, tests, known limitations, measured results).
- [ ] A real report completes all six stages on the user's data. *Waits for the user's review of Heineken round 13.*

Acceptance: a real report completes the workflow and produces a traceable, reproducible business-income result or a justified insufficient-evidence result.

Dependencies: M1-M5; live API access and selected reports.

Verification (2026-12-14):

- `.venv/Scripts/python.exe -m pytest -q tests --basetemp=.cache/pytest-m6-all -p no:cacheprovider`: **103 passed**. `tests/test_dossier.py` (3 tests) covers:
  - **The dossier:** 404 before anything is frozen. The itemised numerator and group total income each cite evidence on the right page. The file holds the policy set and applicability, the ledger with reasons, the review rounds, coverage and the investigation.
  - **Reproduction:** the same content hash on a second export. The file reproduces with no database or model, and the command exits 0. An edited input or headline is caught, and the command exits 1.
  - **The printable page:** fixed wording, escaped company name, hashes and evidence anchors. Each export is traced.
  - **Versions:** an earlier version stays exportable and says a later one exists.
  - **Insufficient evidence:** it is explained in the dossier.
  - **The timeline:**
    - stages and timings per run;
    - tokens, cost, models and prompt versions by step and by run;
    - one error where it started;
    - refusals with reasons and the second check's verdicts;
    - records outside the runs.
- `npm run build` from `frontend`: TypeScript check and build **passed**.
- Browser suites, run on ports 8299 and 5299 beside the user's app (`BURSA_E2E_API_PORT`, `BURSA_E2E_UI_PORT`): mock workflow **1 passed**, evidence **1 passed**, and the new review flow **1 passed**. The review flow decides in the browser, accepts, sees "Passes the business-income screen: 1.2762%", replays, checks both runs on the timeline, opens the printable dossier, then downloads the JSON and verifies it offline. Screenshots and the printed dossier are under `frontend/test-results/review/`.
- **Heineken, on a copy of the data:** the dossier for version 1 (fails, 100%) reproduced from its file. Printed to A4, it is 4 pages. The timeline shows 18 runs, 478 model calls, about US$1.03 in all, 179 refused tool calls and 4 errors. The user's own assessment was not changed.
- No model calls were made. Decisions in design decisions §13.

## Documentation delivery

- [x] Record SC methodology and business-income-only scope.
- [x] Record six-node workflow, extraction, coverage and coordinate provenance.
- [x] Document selected LangGraph/Haiku/SQLite stack and node 4's Agent/Tools loop.
- [x] Create implementation reference and this progress tracker.
- [x] Verify local links, Markdown fences and consistency of active technology selections.

Verification evidence (2026-12-11): a read-only Python documentation check passed for 7 Markdown files, 28 local links/anchors, balanced code fences and M1-M6 plan/tracker consistency. A targeted search found no remaining PostgreSQL, unselected-model or custom-controller recommendations. These are documentation checks, not application tests.

## Locked decisions and scope changes

| Decision | Selected behavior |
| --- | --- |
| Delivery | Local POC, no deployment |
| Assessment | Business-income screen only; not overall Shariah classification |
| Reports | English digital PDFs first; scans/additional languages deferred |
| Model | Haiku 5.5 through Anthropic SDK; no automatic upgrades. Since 2026-12-16 every call goes through a LiteLLM gateway, and `BURSA_LLM_PROVIDER=ollama` selects a local Ollama model instead (default `qwen3.5:4b`). Reason: the user asked for a gateway and a self-hosted option. Impact: the gateway must run for any model call; Haiku requests are unchanged (design decisions §14) |
| Workflow | LangGraph, six main stages, Agent/Tools investigation subgraph |
| Persistence/search | SQLite application data, SQLite graph checkpoints, FTS5; no vector database |
| Verification | Mocked tests plus explicit live model evaluations; uncertainties stay visible |
| Upload metadata (2026-12-12) | Company and financial year end only; currency and scale come from each figure's context. Reason: one report-wide value was unused and wrong for mixed-scale reports. No milestone impact |
| Extraction limits (2026-12-12) | Docling time limit configurable, default 3600 s, partial results warned. Reason: 600 s silently dropped a third of a 152-page report. Impact: longer M2 runs on large reports |

Record future changes here with date, reason and impact on milestones. Keep application decisions separate from changes to regulatory interpretation.

## Activity log

| Date | Activity | Result |
| --- | --- | --- |
| 2026-12-16 | Completed fresh LiteLLM branch review; fixed live alert refresh, non-finite/persisted alert validation, and missing Anthropic count retries. Completion retries stay in LiteLLM. | 167 backend tests passed; frontend build passed; all 3 browser suites passed (4 tests). No further model calls. Deferred minor: numeric table alignment selector in system.css. |
| 2026-12-11 | Consolidated implementation plan and created progress tracker; aligned existing design docs | Documentation prepared; M1-M6 remain not started |
| 2026-12-11 | Checked document links/anchors, fences, milestone status and active stack consistency | Passed documentation checks; application tests not run because the application is not implemented |
| 2026-12-11 | Implemented M1 backend/frontend, graph/subgraph, SQLite persistence, review API, dependency locks and Windows startup scripts | M1 acceptance passed: 7 backend tests, frontend build and 1 Chromium smoke test |
| 2026-12-11 | Implemented M2 extraction/source viewer and M3 search, bounded coverage, live SDK integration and persistent input/process/output tracing | 22 backend tests passed; real Docling smoke checks and evidence Chromium acceptance passed; live Haiku validation blocked by missing key |
| 2026-12-11 | Verified node IO, reviewer resume inputs, provider-compatible strict schemas, hash integrity and documentation links | Frontend build, 22 backend tests, both browser suites and 42 local documentation links/anchors checked |
| 2026-12-12 | First real-report run (152 pages). Fixed: Docling time limit and partial-result warning, text inside pictures, layout boxes reported as tables, overwritten page reasons, blank-page warnings, multi-call and cut-off coverage answers. Added readable text export, extraction status/progress, trace tree view; removed currency/units from upload | 30 backend tests passed and frontend type-check passed. Browser suites not re-run. Decisions in design decisions §10 |
| 2026-12-12 | Checked live coverage results (v2 prompt): no income disclosures missed; relevant/uncertain mostly noise; 65% of units duplicated. Added coverage scope (duplicates, page furniture), context tier and prompt v3 | 32 backend tests and frontend type-check passed. Scope rules cut test-report units from 11,727 to 2,643 (measured without model calls). v3 precision not yet measured; needs re-run |
| 2026-12-13 | Second real-report run failed at batch 33: the model answered for part 2 of a table whose part 2 was in the next batch. Answers for units not in the batch are now discarded and traced instead of failing the run. Cause fixed: the packer keeps all parts of an element in one batch, and halved requests split at element boundaries | 36 backend tests passed. On the Heineken data, tables split across batches went from 3 to 0 (45 batches either way, measured without model calls). Decisions in design decisions §10.2 and §10.7 |
| 2026-12-13 | Reviewed the second run's coverage scope: 44% duplicates, 33% page furniture, 24% reviewed; no income words excluded. Documented why both readers are needed, what extraction outputs and how elements reach the model; recorded near-duplicate and continuation-heading issues | Figures measured read-only from the local database. Design decisions §10.6–§10.8 |
| 2026-12-13 | Live run failed with HTTP 404 "model: claude-haiku-5-5.": a full stop at the end of ANTHROPIC_MODEL in the local .env. Fixed the line; model names are now checked when settings load, so a typo stops the backend at startup with a clear message | 58 backend tests passed |
| 2026-12-13 | Eighth live investigation (Heineken): complete, right result (99.77%; 100% if other income is confirmed as alcohol); 37 turns, ~US$0.085. Problems: bank-deposit interest proposed as permissible (missed by the word check, changed to conventional interest by the second check), and company figures mislabelled (its other income line as its total, causing a false 2.8 billion gap; revenue from its total income table as non-compliant). Fixed: the word check recognises interest in its usual wordings and the prompt says interest is never permissible because it comes from deposits; company labels are checked against the company's own table (a total must be on a total row, non-compliant must be in a table that says so), with row labels read from the extracted cells; prompt investigator-v10. Heineken investigation records cleared | 78 backend tests passed; browser suites not run (ports in use by the user's servers). Not yet re-run live. Design decisions §11.16 |
| 2026-12-13 | Ninth live investigation (Heineken): best run so far. All company labels right, all comparisons matched, second check changed nothing; 31 turns, ~US$0.074. The ratio is shown as incomplete (99.77% to 100%, over 5% either way) because other income was honestly left to a question; the company declares RM1,010k less non-compliant income than found (bank interest). Problems: calls over the 5-per-turn limit dropped as "refused" and calls that had run re-sent; a bare heading ("14. FINANCE INCOME") accepted as describing the activity; the second check asked for the fourth time whether finance income was inside other income. Fixed: over-limit calls are `not_run` with a reply saying which calls ran, and the prompt states the limit; headings and paragraphs face the same word test as table lines, and the figure's own table counts when its row describes the income; the second check is given the code's group total income check (parts, sum, company totals matched or not); prompt investigator-v11, verifier-v3. Heineken investigation records cleared | 81 backend tests passed; frontend type check and build passed; browser suites not run (ports in use by the user's servers). Not yet re-run live. Design decisions §11.17 |
| 2026-12-13 | Tenth live investigation (Heineken): same result as round 9 (99.77% to 100%, other income open with a question; company leaves its RM1,010k bank interest off its non-compliant list); the 11.17 fixes held (no turn over five calls, finance income classified first time from Note 14's table, second check agreed with all five items). 41 turns, ~US$0.097. Problems: the to-do list asked for the company's total to be compared, which the tool refuses (24 wasted calls); every figure recorded in EUR although the report is in RM'000; the same questions asked repeatedly. Fixed: one rule (`compared_automatically`) for the tool and the to-do list; a figure's currency must be shown on its page or in its cited evidence; a question covering only what an open question already asks is refused; prompt investigator-v12. Heineken investigation records cleared | 84 backend tests passed; browser suites not run (ports in use by the user's servers). Not yet re-run live. Design decisions §11.18 |
| 2026-12-13 | Eleventh live investigation (Heineken): shortest and cheapest run (14 turns, ~US$0.032, 3 refused calls); right result (99.77%, 100% if other income is confirmed as alcohol); the 11.18 fixes held. Problems: a question about the disclosure, asked before reading it, skipped the comparison and lost the under-declared interest finding; the second check got page 74's table cut off before the finance income line; a false double-counting warning for two rows of one table. Fixed: a disclosure question needs its figures recorded first (unless the disclosure pages hold no readable figures); the second check gets compacted tables (up to 4,000 characters) and each figure's row; double counting means same evidence and same amount; prompt investigator-v13, verifier-v4. Heineken investigation records cleared | 87 backend tests passed; browser suites not run (ports in use by the user's servers). Not yet re-run live. Design decisions §11.19 |
| 2026-12-14 | Twelfth live investigation (Heineken): right result again (99.77%, 100% if other income is confirmed as alcohol); 14 turns, 50 calls (6 refused, 3 not run); the 11.19 fix held (disclosure figures recorded before any question about them). Problems: the company's non-compliant total on page 113 was never recorded (its call was over the per-turn limit and not sent again) and one matched line counted as comparing the disclosure, so the under-declared interest finding was lost; a withdrawn duplicate figure left its classification live. Fixed: the disclosure counts as compared only once its stated total income and its declared non-compliant income are both recorded (a question is the way out only if the pages have no figures or the tools refused the figure); withdrawing a figure withdraws its classification, part, comparisons and reconciliations; prompt investigator-v14. Heineken investigation records cleared | 91 backend tests passed; TypeScript check and build passed; browser suites not run (ports in use by the user's servers). Checked on a copy of round 12's records. Not yet re-run live. Design decisions §11.20 |
| 2026-12-14 | Thirteenth live investigation (Heineken): best run so far and the reference run for this report (records kept): right result (99.77%, 100% if other income is confirmed as alcohol); 11 turns, 34 calls, none refused or over the limit; both disclosure figures recorded in turn 4, and the under-declared bank interest found again. Misleading: the under-declaration was given as 7,440, mixing the settled 1,010 of interest with 6,430 of other income awaiting a decision. Fixed: the comparison and the review page show settled and pending amounts apart, as the ratio does | 92 backend tests passed; TypeScript check and build passed; browser suites not run (ports in use by the user's servers). Checked on round 13's records. Design decisions §11.21 |
| 2026-12-14 | Added the Consumer / Admin switch: Consumer (default) shows the result, the review decisions, search and the PDF; Admin shows everything as before (extraction, model review, investigation, timeline and cost, traces, versions, history, IDs and hashes). Display only; nothing removed | TypeScript check and build passed; all three browser suites passed on ports 8299/5299, now checking both modes. Design decisions §13.7 |
| 2026-12-14 | Redesigned Consumer at the user's request (still messy, hard sentences): one page per report with the answer at the top (Passes / Fails / Not enough information, a bar against the 5% limit, Finish or Save result, Open full report), then tabs: Result, Check figures (one card per figure: Agree, Change by amount or percent split, Not used, Undo), Questions, Find in report. Plain words throughout; Admin unchanged. Fixed: a finished review with no saved result had no save button (the user's Heineken round 13, accepted by a pre-M5 backend); now Save result / Freeze the result. Fixed a race: a run's trace is now closed before its status is shown | 103 backend tests passed (timeline test 3 more times); TypeScript check and build passed; all three browser suites passed on ports 8298/5298, the review suite now checking Consumer by clicking. Design decisions §13.8, §13.9 |
| 2026-12-15 | Gave the figure cards and the sums a clear order, in Consumer and Admin. Cards: the name and status, then the amount, then how it counts in a coloured box, then the buttons in a strip at the foot. Admin's 7-column figures table, which was cut off beside the PDF, is now the same card with every field kept. Sums: amounts in one right-aligned column and the total under a rule. A part not checked yet is labelled, and an incomplete total says "Not known yet" instead of RM 0 | TypeScript check and build passed; all three browser suites passed on ports 8298/5298. Design decisions §13.10 |
| 2026-12-16 | Used what LiteLLM provides (design decisions 14.5–14.7): Haiku on the gateway's own Anthropic-format endpoint (requests unchanged), so the gateway does retries, timeouts, each call's cost and token counting; the app's retry loops, price table and fallback models are gone. Gateway database in Docker (Postgres on 5442, data on D:), backend key `BURSA_GATEWAY_KEY` registered by the start script with US$5 per 30 days, limits and the listed models; budget alerts to Admin; model check before a run; calls tagged by report, step and prompt version and searchable in the portal. Timeline no longer repeats model calls and cost; it links to the portal. Not used: fallbacks (user's decision), request cache, cooldowns, prompt-injection check (reasons in 14.5) | `pytest -q tests` 146 passed; frontend build passed; the three browser suites passed on ports 8298/5298; live checks in design decisions 14.7 (Haiku US$0.0487, gateway log = traces) |
| 2026-12-16 | Routed every model call through a LiteLLM gateway with a Haiku / local Ollama switch (`BURSA_LLM_PROVIDER`). Haiku's requests are unchanged through the gateway's Anthropic pass-through; the local route uses JSON-schema answers, function tools, a set context window, size checks and the batch's exact IDs. Gateway or Ollama down, or a refused key, stop at needs configuration and resume. Admin shows the model and the gateway's state. `scripts/start-gateway.ps1` and `gateway/litellm.config.yaml` added | 126 backend tests passed (23 new: fake transport, and the start script's own functions in Windows PowerShell); TypeScript check and build passed; all three browser suites passed on ports 8298/5298. Live on the 8-page synthetic report: local qwen3.5:4b covered 38/38 at US$0, its figures were refused (invented evidence IDs); Haiku through the gateway covered 38/38 (about US$0.011), and its investigator was refused for currency "RM", the same as the pre-change code calling Anthropic directly (about US$0.013). Stopping the gateway gave needs configuration; Resume completed. The Heineken coverage fingerprint is unchanged. After the final review: the evidence and review browser suites select Haiku whatever `.env` says (with Ollama selected they had started real local calls); the start script recovers from an interrupted install in Windows PowerShell 5.1 and starts without an Anthropic key; Haiku's second check through the gateway completed live (about US$0.0007); with Ollama not reachable the backend asks to start Ollama. Then the review's remaining findings: "RM" is recorded as MYR (§11.18; not re-run live, to stay within the approved Haiku spend); a local model the gateway does not list, or Ollama has not pulled, stops at needs configuration; a local timeout is not retried; the start script reads `.env` as the backend does; traces never carry the gateway's key; `httpx` is a declared dependency. Design decisions §14 |
| 2026-12-15 | Made the pages calmer and more spacious. Investigation: one full-width block per figure instead of a 4-column table whose narrow "Used as" cells were very tall, and long model text split into one sentence per line. Everywhere: statuses and notices shown with a thin coloured line instead of filled rounded boxes, card buttons outlined (one filled main button per screen), 4px corners, more space between and inside sections | TypeScript check and build passed; all three browser suites passed on ports 8298/5298. Design decisions §13.11 |
| 2026-12-15 | One page system across Consumer and Admin: every section is a white sheet with a title on the grey page; inside a sheet, cards and sums are rows split by thin lines (no boxes within boxes); type uses 400 for reading, 600 for titles and labels, 700 only for page titles and large numbers; one table style with aligned headings and right-aligned numbers | TypeScript check and build passed; all three browser suites passed on ports 8298/5298. Design decisions §13.12 |
| 2026-12-14 | Built M6: the dossier for each frozen version (JSON and printable HTML, fixed wording, evidence quoted with pages, offline re-check with `python -m bursa.dossier verify`), **Timeline & cost** (runs, stages, timings, tokens, estimated cost, model and prompt versions, refusals, errors once where they started), dossier links on the result, a seeded browser test of the whole review-to-dossier flow, configurable browser-test ports, and README walkthrough, limitations and measured results | 103 backend tests passed (3 new); TypeScript check and build passed; all three browser suites passed on ports 8299/5299 beside the user's app. A Heineken dossier on a copy reproduced from its file. Awaiting: the user's acceptance of a real report, and approval for live evaluation. Design decisions §13 |
| 2026-12-14 | Implemented M5: append-only reviewer ledger (accept, correct, reject with reasons, allocations across policies, policy confirmation, closing questions, acknowledging checks), overlap and double-counting rules, a snapshot-based Decimal calculation with a strict 5% test before rounding, frozen versions with SHA-256 and model-free replay, the **Review & result** screen, and ledger, calculation and replay APIs | 100 backend tests passed (8 new); TypeScript check and build passed; checked by hand in a browser on a copy of the Heineken data (fails at 99.77% on settled items, 100% with other income accepted as alcohol; replay identical). Browser suites not run (ports in use by the user's servers). Design decisions §12 |
| 2026-12-13 | Seventh live investigation (Heineken): same complete result as round 6 (99.77%; 100% if other income is confirmed as alcohol), finance income from Note 14; 45 turns, ~US$0.10. Problems: the 11.12 evidence rule refused the note's own descriptive line five times, two nonsensical comparisons (revenue against the company's total; other income against its alcohol line) that would show false alarms, and finance income added to total income twice. Fixed: a table line that says what the income is (no figures, three or more non-generic words) counts as activity evidence on any page; comparisons are like for like, one audited line per company line; the company's declared non-compliant income is compared in code with what the audited figures show (less declared is a finding; more declared blocks finishing); a figure is in group total income once; prompt investigator-v9. Checked on round 7's data: Heineken declares RM7,440k less non-compliant income than found. Heineken investigation records cleared | 76 backend tests, type-check and build passed; browser suites not run (ports in use by the user's servers). Not yet re-run live. Design decisions §11.15 |
| 2026-12-13 | Sixth live investigation (Heineken): first complete result: ratio 99.77% (100% if other income is confirmed as alcohol), all three income lines from the audited statement matching the company's total, revenue classified alcohol with the business description cited, disclosure compared; 37 turns, ~US$0.08. Remaining: 19 refused re-reads of two tables (the log kept only table padding), the same comparison recorded three times, and a question naming classified figures. Fixed: tables kept in the reading log compacted with their figures, a repeated comparison returns the earlier result, questions may name only figures with something open, and the view shows which question leaves each figure open; prompt investigator-v8. Heineken investigation records cleared | 73 backend tests, type-check and build passed; browser suites not run (ports in use by the user's servers). Not yet re-run live. Design decisions §11.14 |
| 2026-12-13 | Fifth live investigation (Heineken): figures right (revenue, other income and finance income from the audited statement; total matches the company's 2,805,888; disclosure compared), but revenue was never classified, so the view showed a pass-like 0.036%; Haiku twice tried *permissible* for beer revenue (refused by the word check); 60-turn limit hit after 32 refused repeat reads; ~US$0.10. Fixed: no ratio while income is unclassified (a range from classified items to worst case instead), the reading log keeps the text read and search results, a turns-left notice, a stop after 3 turns of refused calls, a closest-match search fallback for the investigator, and a plain prompt rule that prohibited activities are never permissible, with each policy's rule in the policy list; prompt investigator-v7. Heineken investigation records cleared | 70 backend tests, type-check and build passed; browser suites not run (ports in use by the user's servers). Not yet re-run live. Design decisions §11.13 |
| 2026-12-13 | Fourth live investigation (Heineken): 16 turns, ~US$0.025, ratio 99.77% from the audited income statement (page 74); missing share of profit explained by a question; no loops. Gaps: revenue's classification cited only its own line, the company's disclosure was never compared, and finance income (1,010) was left out of total income silently. Fixed: classifications must cite text describing the activity, an uncompared company disclosure blocks finishing, every audited income line must be in the total, reconciled into it or explained, and the company's stated total income is checked against the audited parts; prompt investigator-v6 | 65 backend tests, type-check and build passed. Not yet re-run live. Design decisions §11.12 |
| 2026-12-13 | Third live investigation (Heineken): 48 turns, ~US$0.068, ratio 99.73% (right answer) but every figure from the company's own Shariah disclosure (page 112), not the audited statements (page 74); ~20 turns searching for a share of profit the report does not have; the same classification withdrawn and re-proposed five times; the second check passed the disclosure figures. Fixed: the ratio counts audited figures only and lists what it leaves out, only audited figures can be classified, a question can say a part of group total income is not shown, a withdrawn classification can be re-proposed once per session, and the second check is told each figure's source and whether its page is the company's disclosure; prompts investigator-v5, verifier-v2. Heineken investigation records cleared for a fresh run | 62 backend tests, type-check and build passed. Not yet re-run live. Design decisions §11.11 |
| 2026-12-13 | Layered checks against wrong classifications: word check on permissible labels, evidence required for every classification, audited figures first with the company's Shariah disclosure as a one-way cross-check (`compare_with_disclosure`), ratio range while decisions are pending, and a second independent check after each round (Claude Haiku 5.5, by decision; first built with Opus 5.5) that changes classifications it disagrees with, flagged for the reviewer and subject to the same rules; prompt v4 | 57 backend tests, type-check and build passed. Not yet run live. Design decisions §11.10 |
| 2026-12-13 | Second live investigation (Heineken): 4 figures, totals matched, ~US$0.06; but revenue classified twice (permissible, then alcohol) gave a wrong 0% ratio, and repeated reads continued. Added one classification per figure, no ratio while classifications conflict, a per-turn to-do list, refusal of a third identical read, and a finish check; prompt v3 | 49 backend tests, type-check and build passed. Not yet re-run live. Design decisions §11.9 |
| 2026-12-13 | First live investigation (Heineken): finished in 30 turns, ~US$0.05, provisional ratio 99.7% from the company's own disclosure; but 12 facts for 4 figures and repeated reads. Added one-fact-per-figure refusal, reading log, policy index, superseded calculations, prompt v2; rebuilt the Investigation view around a summary and one figures table | 46 backend tests, type-check and build passed. Not yet re-run live. Design decisions §11.8 |
| 2026-12-13 | First live run failed at the first investigator turn: HTTP 400 "compiled grammar is too large" with 20 strict tools. Investigator tools now sent without strict mode; Pydantic still validates every call | 7 investigator tests passed; live API not yet confirmed. Design decisions §11.7 |
| 2026-12-13 | Implemented M4: Haiku investigator subgraph with 20 validated tools, case state in SQLite, versioned SC policies, provisional ratio kept apart from results, investigation API and view | 44 backend tests, type-check and build passed; scripted acceptance passed; both browser suites passed. No live model run. Design decisions §11 |
| 2026-12-13 | Scored the Bank Islam report (first 137 pages) against a draft answer list: 17 of 19 found; both misses caused by the furniture rule excluding figures. Fixed the rule (`scope-v2`) and flagged pages with undecodable font codes. No model re-run, by decision. M3 marked done; adjudicated evaluation deferred to M6 | 37 backend tests passed; both reports re-measured without model calls; both browser suites passed (mock workflow 1/1, evidence 1/1). Design decisions §10.1, §10.6, §10.7 |

## Open inputs and limitations

- ANTHROPIC_API_KEY and LITELLM_MASTER_KEY are configured in the project-root .env (next to .env.example); never paste secrets into this tracker. Start the gateway (`scripts/start-gateway.ps1`) before any run that calls a model.
- Representative English digital reports beyond Heineken and Bank Islam, and adjudicated financial examples, have not yet been selected; running them costs money and waits for approval.
- Known limitations and measured results are summarised in the [README](../README.md#known-limitations).
- Known extraction limitations from the first real report are listed in design decisions §10.7.
- Synthetic geometry and real Docling smoke checks have been measured as above. Broader real-report accuracy and live model quality/cost remain unmeasured.
- Detailed accounting mappings and rule-specific applicability must be reviewed for affected cases; do not resolve them by guessing.
