# Bursa business-income screening POC

Updated: 11 December 2026. Confirmed scope: business-income screening only; local proof of concept; no deployment.

Use the [implementation plan](implementation-plan.md) for the selected LangGraph/Haiku/SQLite design and ordered milestones. Track actual completion in [progress](progress.md). English digital PDFs are the first implementation target; scanned-report support is deferred.

See [design decisions](design-decisions.md) for the consolidated discussion, adaptive agent loop, extraction responsibilities and exact-coordinate traceability requirements. It distinguishes confirmed scope from proposed technologies and validation work.

## 1. Purpose and boundary

Assess a listed company's non-compliant business income against the applicable SC business-income benchmark, with source evidence, documented reasoning and observable processing.

Application results are `passes_business_income_screen`, `fails_business_income_screen`, or `insufficient_evidence`. Keep processing status and review status separate. A technical failure is not a screening failure. A pass is not an overall Shariah-compliant classification.

Cash/asset and debt/asset screening, the broader qualitative assessment, official classification, publication, live Bursa integrations and production deployment are outside this application scope. Retain the full [SC methodology reference](sc-current-methodology.md) as regulatory context.

## 2. Applicable methodology

The dated SC reference contains official sources, policy changes, activity-specific treatments and unresolved interpretation questions. The application uses its business-income sections:

- Assessed non-compliant income divided by group total income must be below 5% under the current single-benchmark method.
- Group total income includes revenue, other income and share of profit. Confirm detailed accounting mappings before implementing them.
- The single benchmark applies to financial years ending on or after 31 December 2025. Begin the POC with those periods; earlier periods require historical policy support.
- Income classification must include applicable activity-specific treatments, including cinema revenue, cinema-tenant rent and rent from uncertified F&B tenants.
- Primary-business permissibility and unclear activity classifications must remain visible for reviewer interpretation. Do not invent an extra numeric rule or silently ignore a policy applicability concern.

Interest receipts remain within business-income screening even though financial-position ratios are excluded. Distinguish an income item from a financing balance.

The reference records differences between the general methodology page and the November 2026 list for securities trading and brokerage. Preserve the source terminology and require an explicit mapping. Unresolved effective-date questions for activity-specific resolutions block affected cases until a reviewer resolves applicability.

## 3. Workflow

Use six top-level nodes. See the [six-node workflow](six-node-workflow.md) for LLM boundaries, indexing, coverage, tools and validation details. Earlier detailed step lists describe internal operations, not additional workflow nodes.

| # | Node | Responsibility | Uses generative LLM? |
| --- | --- | --- | --- |
| 1 | Ingest report | Preserve PDF, version, hash and reporting metadata | No |
| 2 | Prepare evidence | Extract all pages, check coverage, store evidence/coordinates and build search index | No in the standard parser baseline |
| 3 | Map and review coverage | Interpret document structure and review all extracted content in manageable batches | Yes |
| 4 | Investigate income | Adaptively search, follow references, propose income facts/treatments and reconcile discrepancies | Yes, using tools |
| 5 | Human review | Accept/correct facts, allocations, classifications and evidence; reopen investigation as needed | Human |
| 6 | Calculate and report | Validate/freeze reviewed inputs, compute the ratio and export the evidence dossier | No; explanation templates initially |

Node 4 contains the search, inspection, re-extraction, classification, allocation, reconciliation and clarification-drafting operations. Missing disclosure is not zero income. Material coverage gaps prevent a pass. Every proposed treatment needs evidence and an applicable policy; preserve gross amounts, allocation factors and assessed amounts without double counting.

## 4. Agentic design

Use one investigator agent with controlled tools and persistent case state. It owns an adaptive investigation: plan, choose an action, inspect the result, update evidence and gaps, and repeat until it can propose a defensible result or needs human input. Its state includes the income map, hypotheses, contradictions, coverage and proposed assessment. It can reopen the investigation after reviewer challenges. The six nodes above are logical stages; the investigation stage has its own adaptive loop.

Tools: search report; inspect page/table; retrieve policy; propose income fact; propose classification; reconcile totals; calculate screen; draft clarification; assemble dossier.

Validated backend tools perform arithmetic and enforce schemas. The agent cannot change approved policies, overwrite reviewed facts, approve its own assessment or send external requests. Bound its steps, retries and cost; checkpoint progress in the database. Treat document content as untrusted data rather than agent instructions.

```mermaid
flowchart LR
    A[1. Ingest report] --> B[2. Prepare evidence]
    B --> C[3. Map and review coverage - LLM]
    C --> D[4. Investigate income - LLM and tools]
    D --> E[5. Human review]
    E -->|Further investigation| D
    E -->|Reviewed inputs| F[6. Calculate and report]
    F -->|Validation issue| D
```

Audit and telemetry span all six nodes; they are supporting capabilities rather than extra workflow nodes.

## 5. Local technology stack

| Component | Choice | Purpose |
| --- | --- | --- |
| Interface | React, TypeScript, PDF.js | Upload, source highlights, income ledger, review and results |
| Backend | Python, FastAPI, Pydantic | Typed tools, validation and assessment APIs |
| Calculation | Python Decimal; versioned policy definitions | Reproducible allocations and threshold comparison |
| Data/search | SQLite and FTS5 | Evidence links, income items, assessment versions, review history and keyword search |
| Documents | Local files with SHA-256 manifests | Original reports and versioned extraction artifacts |
| Agent | Haiku 5.5 through the Anthropic Python SDK | Structured proposals and bounded investigation; no automatic model upgrades |
| Extraction | Docling standard PDF pipeline and pdfplumber native-text fallback | English digital PDFs first; exact figure locations require validation; scans deferred |
| Workflow | LangGraph StateGraph and SQLite checkpointer; single worker | Six main stages, Agent/Tools investigation subgraph, interrupt/resume and persistent checkpoints |
| Observability | OpenTelemetry with local output | Correlated tool calls, logs, timings and errors |

The selected model is claude-haiku-5-5 using the hosted Anthropic Messages API; the application itself remains local. Supply the API key through backend environment configuration. A mocked/reviewed-input mode supports early development; explicitly run live Haiku evaluations to measure quality and usage. Store application data and graph checkpoints in separate SQLite files. No separate LangChain agent framework or hosted LangGraph service is required.

## 6. Data and traceability

Minimum records: issuer, reporting period, document version, extraction observation, evidence reference, income item, classification proposal, allocation, denominator component, policy version, agent run, tool invocation, review correction, assessment and audit event.

Each assessed income item stores:

- Source amount, currency, unit, reporting period and group scope.
- Source document version/hash, physical PDF page, printed page label, and exact bounding boxes where available. Retain coordinate conventions, rotation/crop transforms, granularity and extraction run. Link row labels, year/group headers and units as evidence too; see the [target evidence schema](design-decisions.md#7-exact-xy-provenance-and-source-viewing).
- Activity category, proposed treatment, applicable policy and cited justification.
- Allocation factor and assessed non-compliant amount.
- Relationship to totals and other items to prevent duplicate counting.
- Reviewer status, changes and unresolved questions.

Link result -> calculation -> reviewed income items/denominator -> original evidence. Preserve model identifier, prompt version, structured responses and tool inputs/outputs. Replay calculations from saved reviewed facts; a new model extraction is a new run.

Illustrative example: assessed non-compliant income RM4m / group total income RM100m = 4%. This passes the business-income benchmark only. With the same denominator, RM5m equals 5% and does not meet a strict below-5% requirement.

## 7. Reasoning and observability

Explain each classification with the source fact, applicable policy and documented interpretation. Generate calculation explanations from deterministic templates. Review model-written narrative for unsupported claims; private chain-of-thought is not an audit record.

Track extraction errors, unresolved income, reconciliation differences, correction rates, missing citations, agent steps, retry counts, processing time and model cost where available. Propagate assessment and trace IDs. Keep complete audit events separate from sampled diagnostic traces. Keep source documents and sensitive prompt content out of general logs.

## 8. Acceptance and verification

Start with 10-15 representative public or synthetic cases. Include ordinary operating income, interest receipts, investment distributions, mixed activities, cinema income and rental scenarios, missing notes and inconsistent totals.

Required checks:

- Below, equal to and above 5%; compare decimals before display rounding.
- Revenue-only denominator errors and incorrect year/group/unit selection.
- Cinema allocations and all three uncertified F&B rental scenarios.
- Duplicate items, overlapping categories and consolidation differences.
- Missing, contradictory or unsupported evidence; absent activity breakdowns.
- Zero or negative denominators: unresolved pending approved treatment.
- Policy applicability, source wording differences and reviewer overrides.
- Agent step limits, document prompt injection and repeat tool calls.
- Reproduction of saved calculations and preservation of corrections.

A reviewed pass requires adequate evidence for both numerator and denominator, resolved material classifications and an applicable policy. Validated disqualifying evidence may support a fail, but must be explained; never use unresolved values as invented inputs. Initially return insufficient evidence whenever material input gaps prevent a defensible result.

Do not validate this partial screen by requiring agreement with the published overall SC classification: other screening dimensions are outside scope.

## 9. Delivery sequence

Indicative 3-5 weeks, subject to report quality and reviewer availability:

1. Agree the income taxonomy, denominator mapping and policy fixtures.
2. Build upload, income ledger, source viewer and versioned calculations.
3. Add the bounded screening agent and evidence tools.
4. Add reviewer corrections, reconciliation and clarification drafts.
5. Demonstrate exported dossiers, replay, exception cases and local telemetry.

First milestone: one company assessed end to end with a traceable numerator, defensible group-income denominator and reproducible business-income result. No deployment work is included.

Before relying on automatic extraction, validate exact figure and context highlights on representative digital reports, complex tables and rotated pages. Scans are deferred and unsupported regions must remain visible. Docling is not a guarantee of number-level coordinates or financial interpretation. The application must flag missing or coarse locations and support native-text fallback extraction or review.
