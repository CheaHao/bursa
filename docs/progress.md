# POC implementation progress

Updated: 12 December 2026 (Asia/Kuala_Lumpur).

**Current state: M1 and M2 completed; M3 in live validation on the first real report after fixes to extraction and coverage batching. M4-M6 not started.** New assessments extract real evidence, expose exact source positions and record per-node input/process/output traces. M3 does not silently substitute mocked model coverage. The income investigator and business-income calculation remain placeholders. See [implementation plan](implementation-plan.md) and [observability/evidence contract](observability-and-evidence.md).

## Status and next action

Allowed milestone statuses: **Not started / In progress / Blocked / Done**. Mark Done only when the milestone acceptance checks pass; record commands/results and relevant artifacts. A checked implementation task is not proof that its entire milestone is complete.

**Next action:** restart the backend, re-extract the 152-page test report (picks up the page 37/148 fixes) and run coverage with prompt v3; repeat the relevant/uncertain sample check against the v2 results. Do not begin M4/M5 automatically under this milestone request.

| ID | Milestone | Status | Verification evidence |
| --- | --- | --- | --- |
| M1 | Local application and LangGraph skeleton | Done | 7 backend tests, frontend build and 1 real-browser test passed; details below |
| M2 | PDF extraction and source highlighting | Done | Real Docling smoke checks; geometry/integrity/versioning tests; evidence browser test |
| M3 | Search index, document mapping and coverage | In progress | Controlled tests pass, including 200 pages. Live run on a 152-page report: batches 1–10 completed; failures at batches 6 and 11 fixed (see design decisions §10.2); completion not yet confirmed |
| M4 | Investigator subgraph and screening tools | Not started | None |
| M5 | Human review, ledgers and calculation | Not started | None |
| M6 | Dossier, execution timeline and end-to-end validation | Not started | None |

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
- [ ] Run live Haiku mapping/coverage validation with a configured backend API key and adjudicated report examples.

Acceptance: all content is accounted for; missing/uncertain coverage remains visible; no full-report prompt is required.

Implementation verification (2026-12-11): the **22 passing backend tests** include complete 200-page accounting in bounded batches, omitted and invented model IDs, completed-batch reuse after later failure, request token-count/strict-schema contract, missing-key behavior and checkpoint resume without re-extracting. The SDK transforms unsupported strict-schema constraints for the provider while Pydantic retains local validation; this is checked in the fake HTTP transport test. A process killed inside a trace is recovered as interrupted with preserved input/process and an explicit interrupted output. No live model calls or API credits were used by these tests.

Blocker: ANTHROPIC_API_KEY is not configured in this environment. The live path exists and records blocked model calls visibly, but live quality/cost has not been measured. This blocker does not prevent M2 or controlled M3 testing. The UI provides current batch status, element ledger, proposed navigation map and node/child-span input/process/output artifacts.

## M4. Investigator subgraph and tools

- [ ] Connect Haiku to the Agent/Tools loop and persist case state.
- [ ] Implement evidence, note lookup, policy, proposal, reconciliation and provisional-calculation tools.
- [ ] Add targeted native re-extraction and clarification drafts without external sending.
- [ ] Validate schemas/source IDs; implement retries, bounded context and 60-turn session limit.
- [ ] Demonstrate distant-note investigation, discrepancy resolution and missing-evidence pause.

Acceptance: agent chooses investigation actions and records evidence-backed proposals; gaps remain unresolved rather than fabricated.

Dependencies: M3; policy definitions seeded from existing reference. Verification: not run.

## M5. Human review, ledgers and calculation

- [ ] Build separate numerator/denominator ledgers with decimal values and overlap relationships.
- [ ] Seed policy versions and require unresolved applicability confirmation.
- [ ] Support reviewed corrections, rejection and return to investigation with revision history.
- [ ] Validate/freeze inputs and calculate strict benchmark results using Decimal.
- [ ] Test threshold/allocation cases, unresolved evidence and calculation replay.

Acceptance: reviewed values are traceable; boundary cases are correct; saved calculations reproduce without model calls.

Dependencies: M4. Accounting/policy uncertainty blocks affected cases, not the whole scaffold. Verification: not run.

## M6. Dossier and end-to-end demonstration

- [ ] Export JSON and printable HTML dossier with evidence, coverage and review history.
- [ ] Add local graph/model/tool timeline, token usage, estimated cost and diagnostic telemetry.
- [ ] Complete mocked backend/graph tests and browser smoke flow.
- [ ] Run explicit live-model evaluation on representative public reports.
- [ ] Finish setup/usage instructions, measured results and known limitations.

Acceptance: a real report completes the workflow and produces a traceable, reproducible business-income result or a justified insufficient-evidence result.

Dependencies: M1-M5; live API access and selected reports. Verification: not run.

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
| Model | Haiku 5.5 through Anthropic SDK; no automatic upgrades |
| Workflow | LangGraph, six main stages, Agent/Tools investigation subgraph |
| Persistence/search | SQLite application data, SQLite graph checkpoints, FTS5; no vector database |
| Verification | Mocked tests plus explicit live model evaluations; uncertainties stay visible |
| Upload metadata (2026-12-12) | Company and financial year end only; currency and scale come from each figure's context. Reason: one report-wide value was unused and wrong for mixed-scale reports. No milestone impact |
| Extraction limits (2026-12-12) | Docling time limit configurable, default 3600 s, partial results warned. Reason: 600 s silently dropped a third of a 152-page report. Impact: longer M2 runs on large reports |

Record future changes here with date, reason and impact on milestones. Keep application decisions separate from changes to regulatory interpretation.

## Activity log

| Date | Activity | Result |
| --- | --- | --- |
| 2026-12-11 | Consolidated implementation plan and created progress tracker; aligned existing design docs | Documentation prepared; M1-M6 remain not started |
| 2026-12-11 | Checked document links/anchors, fences, milestone status and active stack consistency | Passed documentation checks; application tests not run because the application is not implemented |
| 2026-12-11 | Implemented M1 backend/frontend, graph/subgraph, SQLite persistence, review API, dependency locks and Windows startup scripts | M1 acceptance passed: 7 backend tests, frontend build and 1 Chromium smoke test |
| 2026-12-11 | Implemented M2 extraction/source viewer and M3 search, bounded coverage, live SDK integration and persistent input/process/output tracing | 22 backend tests passed; real Docling smoke checks and evidence Chromium acceptance passed; live Haiku validation blocked by missing key |
| 2026-12-11 | Verified node IO, reviewer resume inputs, provider-compatible strict schemas, hash integrity and documentation links | Frontend build, 22 backend tests, both browser suites and 42 local documentation links/anchors checked |
| 2026-12-12 | First real-report run (152 pages). Fixed: Docling time limit and partial-result warning, text inside pictures, layout boxes reported as tables, overwritten page reasons, blank-page warnings, multi-call and cut-off coverage answers. Added readable text export, extraction status/progress, trace tree view; removed currency/units from upload | 30 backend tests passed and frontend type-check passed. Browser suites not re-run. Decisions in design decisions §10 |
| 2026-12-12 | Checked live coverage results (v2 prompt): no income disclosures missed; relevant/uncertain mostly noise; 65% of units duplicated. Added coverage scope (duplicates, page furniture), context tier and prompt v3 | 32 backend tests and frontend type-check passed. Scope rules cut test-report units from 11,727 to 2,643 (measured without model calls). v3 precision not yet measured; needs re-run |

## Open inputs and limitations

- Anthropic API access is needed to validate M3 live. Configure ANTHROPIC_API_KEY in the project-root .env (next to .env.example); never paste secrets into this tracker.
- Representative English digital reports and adjudicated financial examples have not yet been selected.
- Known extraction limitations from the first real report are listed in design decisions §10.7.
- Synthetic geometry and real Docling smoke checks have been measured as above. Broader real-report accuracy and live model quality/cost remain unmeasured.
- Detailed accounting mappings and rule-specific applicability must be reviewed for affected cases; do not resolve them by guessing.
