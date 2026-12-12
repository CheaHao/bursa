# Six-node business-income screening workflow

Recorded: 11 December 2026. This is the current proposed POC workflow. The earlier 29-row explanation mixed workflow nodes, tool calls and implementation operations; it does not define 29 required workflow nodes.

Scope remains a local POC, no deployment, and business-income screening only. M1/M2 implement the persistent graph, extraction and source viewer; M3 implements mapping/coverage with controlled tests, while live-model validation needs an API key. Node 4's investigator and financial calculations remain placeholders. See [progress](progress.md) and the [per-node observability contract](observability-and-evidence.md).

Implementation selections: LangGraph, Haiku 5.5 through the Anthropic SDK, SQLite FTS5, and English digital PDFs first. See [implementation plan](implementation-plan.md) and [progress tracker](progress.md).

## 1. Main sequence and LLM usage

Here, LLM means a generative model call. OCR/layout models and optional embedding models are separate.

| # | Workflow node | Responsibility and output | Uses LLM? |
| --- | --- | --- | --- |
| 1 | Ingest report | Preserve original PDF, document version and hash; register the assessment | No |
| 2 | Prepare evidence | Extract every page, check extraction coverage, preserve text/tables/coordinates, assign IDs, store and index evidence | No generative LLM in the proposed standard parser pipeline |
| 3 | Map and review coverage | Build a document map and examine all extracted content in manageable batches; record relevant, apparently unrelated and uncertain sections | Yes |
| 4 | Investigate income | Adaptively search, inspect, follow references, request re-extraction, propose income ledgers/treatments and resolve discrepancies | Yes, using backend tools |
| 5 | Human review | Accept or correct material figures, classifications, allocations and evidence; reopen investigation where needed | Human |
| 6 | Calculate and report | Validate and freeze reviewed inputs/policy version, calculate the ratio, assemble the dossier and expose source links | No; use explanation templates initially |

```mermaid
flowchart TD
    N1[1. Ingest report] --> N2[2. Prepare evidence]
    N2 --> N3[3. Map and review coverage - LLM]
    N3 --> N4[4. Investigate income - LLM and tools]
    N4 --> N5[5. Human review]
    N5 -->|Further investigation| N4
    N5 -->|Reviewed inputs| N6[6. Calculate and report]
    N6 -->|Validation issue| N4
```

The six nodes are logical application stages, not six model calls or six services. Nodes 3 and 4 can involve many bounded model/tool calls. Node 2 has extraction retries internally. Re-extraction that changes evidence must update the map and coverage records for affected content. A human-input wait is a persisted state, not an additional top-level node.

Node 4 is a LangGraph subgraph with two internal nodes: **Agent** (Haiku chooses actions/interprets results) and **Tools** (Python validates/executes requested functions). Conditional routing repeats Agent -> Tools -> Agent or exits to human review. Individual tools do not require their own graph nodes. Use a SQLite checkpointer, the assessment ID as thread_id, interrupt() for review and Command(resume=...) on the same thread. Replayed writes must be idempotent.

Audit events and observability span all six nodes. Missing material evidence produces insufficient evidence, rather than a pass.

## 2. Preparing evidence from a large report

Do not give the entire raw JSON export to the model in one request. Preserve that export as an artifact, then store individually addressable elements such as headings, paragraphs, tables and cells. Each element retains the document version, page and available source geometry.

A 200-page PDF does not require 200 JSON files. One export may contain the entire document, while the database contains many searchable elements and page metadata records. A page can contain several elements and a logical table can span several pages.

Docling remains a candidate extraction foundation, not a guarantee of exact figure coordinates or correct financial interpretation. See [extraction responsibilities and XY provenance](design-decisions.md#5-what-docling-provides-and-what-we-build).

## 3. Logical splitting and document mapping

Split primarily using extracted structure, not vector similarity:

1. Preserve heading candidates, reading order, paragraph boundaries, table structure and page geometry.
2. Use those elements to create provisional sections and parent/child relationships.
3. At node 3, use the LLM to interpret heading candidates and the contents page in batches, identifying section names, note numbers and financial-statement scope.
4. Require the model to reference existing evidence IDs. Backend code obtains pages and coordinates from those records and rejects nonexistent IDs. This validates anchoring, not the semantic correctness of the proposed structure.
5. Keep small sections together. Split long sections at paragraph/table boundaries; split large tables by row groups with the relevant headers, units and footnotes attached.
6. Retain parent, neighbouring-element and continuation relationships. Where cross-page table continuation is uncertain, preserve separate fragments and flag the possible relationship.

Vector embeddings, if adopted, are created for these searchable representations afterwards. They help retrieval and candidate discovery; they do not establish section boundaries or accounting relationships.

Hand-written patterns can assist with clear headings and references, but cannot be the only solution across varied reports. The proposed design uses parser structure plus LLM interpretation and validation, rather than requiring a perfect regex-based note index.

## 4. Why evidence needs an index

An index allows the backend to find evidence without sending all report content to the model. It maps searchable terms, or optional semantic representations, to stable evidence IDs.

Illustrative keyword entries:

```text
"other income" -> evidence_150 -> page 60, paragraph 3
"note 28"      -> evidence_151 -> page 60, paragraph 4
"28. Other income" -> evidence_820 -> page 110, heading
```

The POC can begin with keyword/full-text search. A vector index is optional. Keyword search finds exact phrases and note numbers; semantic search can discover alternative wording. Neither proves that retrieved content is complete or financially applicable.

The separation of responsibilities is:

```text
LLM chooses a question and search terms
    -> backend searches the index
    -> backend retrieves evidence and context
    -> LLM interprets the returned evidence
```

Search execution does not need a generative LLM. The backend matches/ranks records and returns bounded results with IDs, text, table context and source locations. Optional vector search uses an embedding model, which is separate from generative investigation.

## 5. Coverage prevents search-only investigation

Selective search can miss material content. Before targeted investigation, node 3 examines all extracted elements in batches, preserving table/header context. Every element must belong to a recorded batch review or an explicit extraction failure; a model request finishing successfully is not itself proof that all its inputs were reviewed.

Maintain two kinds of coverage:

| Coverage type | Records | Limitation |
| --- | --- | --- |
| Extraction coverage | Successful, partial or failed extraction for every physical page; known unreadable regions | Successful extraction does not prove complete or correct reading |
| Review/investigation coverage | Relevant, apparently unrelated or uncertain classification; reviewed evidence IDs; remaining gaps and investigation state | A reviewed section can still be misunderstood |

Investigate relevant and uncertain sections. Initial review must include business descriptions, subsidiary/segment activities, investment and rental disclosures as well as financial statements. Do not silently discard uncertain content.

Reconcile the income map with reported group totals and record missing breakdowns. Reconciliation tests amounts, not the correctness of every activity classification. Material extraction, classification or income-coverage gaps prevent a pass. Evaluation on representative cases and human review remain necessary; this approach does not guarantee zero omissions.

## 6. Investigation questions and tools

An unanswered question is a specific missing fact, interpretation or reconciliation needed for the assessment. For a reported other-income balance of RM8m, examples include:

- What components make up the RM8m?
- Is interest income conventional, Islamic or not sufficiently explained?
- Are the figures for the consolidated group and correct fiscal year?
- Where is the supporting note, and does the breakdown reconcile?

Persist questions, evidence, tentative answers, contradictions and next actions in case state. The agent chooses actions adaptively; it does not run a predetermined query list once.

The following are operations/tools inside the six nodes, principally node 4. They are not separate required workflow nodes:

| Operation | Responsibility | Generative LLM usage |
| --- | --- | --- |
| Choose question/next action | Agent plans the investigation | Yes |
| Search evidence | Backend executes keyword or optional semantic retrieval | No |
| Fetch context | Backend returns selected elements, headers, units, parent/adjacent passages | No |
| Interpret results | Agent assesses meaning, scope and missing information | Yes |
| Find reference candidates | Backend searches map/index, optionally using simple reference patterns | No |
| Resolve uncertain reference | Agent inspects candidates and proposes an evidence-backed destination | Yes when ambiguous |
| Re-extract page/region | Parser/OCR tool executes a targeted request | No in the baseline; agent can choose to request it |
| Propose fact/treatment | Agent drafts structured financial facts and policy-linked classifications | Yes |
| Validate/reconcile | Backend checks explicit constraints and mapped amounts | No |
| Investigate discrepancy | Agent examines why a check failed and seeks evidence | Yes |
| Draft clarification | Agent prepares a targeted question for a person; no automatic external sending | Yes |
| Calculate | Deterministic tool evaluates saved inputs and policy | No |

Provisional calculations are permitted during investigation but remain separate from reviewed results. The final calculation uses frozen reviewed facts. The agent cannot invent evidence, source coordinates or missing amounts to complete a case.

## 7. Distant-page references

Page adjacency is not required for evidence relationships. For a paragraph on page 60 saying that income is analysed in Note 28:

1. The agent encounters the reference during investigation.
2. A backend lookup/search finds candidate note sections, potentially on page 110.
3. If a unique destination is established within the correct scope, code can store the link. If the destination/scope is uncertain, the agent inspects candidate headings and surrounding evidence.
4. Store the proposed or resolved relationship with source/destination IDs, evidence, basis and review state. Keep unresolved references explicit.
5. Retrieve the linked section when needed; do not merge pages 60 through 110 into one chunk.

Repeated note numbers in group and company accounts require scope checks. A destination existing in the database does not prove it is the right destination. If no explicit reference exists, search can suggest related disclosures; the agent must verify period, scope, units and supporting explanation before using them together. Similarity alone is not proof.

Resolve links on demand and cache verified relationships. The application need not build a complete reference graph before investigation can begin. SQLite relationship records are sufficient initially; no separate graph database is required.

## 8. Meaning and limits of backend validation

| Check | Example | What follows |
| --- | --- | --- |
| Schema | Required amount, period and evidence ID exist and have valid types | Reject incomplete/invalid structured proposals; valid shape does not prove the fact |
| Arithmetic | RM2m interest + RM6m rent equals RM8m | Compute using decimals; report mismatch |
| Totals | Reviewed components reconcile to the corresponding reported total | Compare mapped values; agent/reviewer investigates differences |
| Units/scope | Inputs use the intended year, group and scale | Detect explicit inconsistencies; uncertain mapping requires interpretation |
| Duplicates | A summary and a detailed note may repeat the same RM2m | Flag shared sources, repeated IDs and known overlap; ambiguous economic duplication needs investigation |
| Coverage | A page failed extraction or a relevant section remains unresolved | Block readiness/pass where the gap is material |

These checks run repeatedly during investigation and before final calculation. They do not mean ordinary code can independently understand every financial disclosure. The LLM investigates discrepancies and the reviewer resolves material uncertainties.

## 9. Result and audit requirements

Node 6 produces a business-income-screen pass, fail or insufficient-evidence result, with itemized numerator, group-total-income denominator, policy version, calculation, source links, coverage status and review history. It does not issue overall Shariah compliance status.

Clicking a figure should open the exact original PDF version and highlight its recorded value location plus contextual headers/units. Missing or coarse coordinates must be visible; see the [evidence schema](design-decisions.md#7-exact-xy-provenance-and-source-viewing).

Record extraction/model/prompt versions, tool calls, evidence links, review corrections, errors and timings across all nodes. Explanation means source-backed justification and reproducible arithmetic, not reliance on private model chain-of-thought.
