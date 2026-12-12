# Bursa business-income screening POC

Local agentic proof of concept for business-income screening, with evidence traceability, documented reasoning and observability. M1 provides the persistent workflow; M2 implements extraction and source highlighting; M3 implements search, document mapping and bounded whole-report coverage. Live Haiku validation requires a configured API key. Income investigation and financial calculation remain M4/M5. No deployment is included.

Selected stack: LangGraph, Claude Haiku 5.5 through the Anthropic SDK, SQLite FTS5, FastAPI, React/PDF.js and Docling. Node 4 contains an Agent/Tools investigation loop. English digital PDFs are the first implementation target.

## Run locally on Windows

Prerequisites: Python 3.13, uv, Node.js 22.12+ (or a compatible newer version), and npm. Run the following from the repository root:

```powershell
uv sync --cache-dir .cache/uv --frozen
npm.cmd ci --prefix frontend
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
.\scripts\download-docling-models.ps1
```

Open two PowerShell terminals at the repository root:

```powershell
# Terminal 1: API and one background worker
.\scripts\start-backend.ps1
```

```powershell
# Terminal 2: web interface
.\scripts\start-frontend.ps1
```

Open **http://127.0.0.1:5173**. The API is at http://127.0.0.1:8000, with interactive API documentation at `/docs`. Keep one backend process; multiple API workers sharing the same local files are unsupported. Stop servers with Ctrl+C. Do not enable Uvicorn reload while demonstrating restart recovery.

The application defaults to **evidence mode**. Edit `.env` locally to configure `ANTHROPIC_API_KEY` for Haiku mapping/coverage; never put the key in the frontend or repository. Relative data paths resolve from the repository root when using the startup scripts. `data/`, `.cache/` and secrets are ignored by Git.

Docling uses the downloaded local layout/table models in `.cache/docling`. OCR is deferred. If Docling cannot process the document, native-text fallback is retained with explicit warnings and partial page coverage. To test native extraction without model downloads, set `BURSA_EXTRACTION_BACKEND=native` in `.env` and restart. This explicitly selects a different extraction configuration, not a hidden model fallback.

## M2/M3 demonstration

1. Upload an English digital PDF and select **Extract and review report**.
2. Inspect **Page extraction coverage**, the preserved extraction JSON and source evidence. Search for a figure or note, then select a match to highlight its source value and contextual labels in the PDF.js viewer. Rotation, zoom and CropBox offsets are handled separately from stored original coordinates.
3. Use **Select source region** for a reviewer-supplied annotation. Enter text and rationale; it is labelled as manual and does not complete automatic coverage.
4. Open **Processing trace**, select any step (nested steps are indented under their parent) and inspect **Input / Process / Output**, timing, status, model usage and referenced artifacts. Failed, blocked and interrupted attempts remain visible.
5. Without an API key, the assessment stops at **needs configuration** after extraction. Search, source viewing and trace inspection still work. Set the key in `.env`, restart the backend and select **Resume workflow** to continue coverage from the checkpoint.
6. With Haiku configured, inspect batch results, the per-element review ledger and evidence-anchored navigation map. Completed batches are cached for identical inputs; missing model IDs or extraction gaps prevent a complete first pass.
7. **New extraction version** preserves old observations, invalidates current coverage/result references and moves the graph back to coverage. Resume explicitly. Previous review approval is not reused.

The first-pass document map/classification is not a business-income decision. Node 4's income investigator is still a placeholder and no ratio can be asserted until later milestones. No fallback model is silently substituted when Haiku is unavailable.

See [observability and evidence contract](docs/observability-and-evidence.md) for trace fields, source lineage, API endpoints and recovery behavior.

## M1 demonstration

For the original mock workflow, set `BURSA_WORKFLOW_MODE=mock` before starting the backend. Existing M1 assessments retain their mock mode even when new uploads use evidence mode. Mock mode makes no model calls and requires no API key or Docling models.

1. Upload a PDF and enter the company and financial year end. The original bytes, SHA-256 and metadata are retained; duplicate uploads create separate assessments.
2. Select **Run mock workflow**. The six-stage LangGraph executes placeholders and pauses at human review. Node 4 runs its internal Agent/Tools loop without contacting Haiku.
3. At the review checkpoint, stop and restart the backend. Refresh the browser and select the saved assessment. The original thread and pending review survive.
4. Select **Request another investigation** to exercise another mock investigation/review round, or **Accept mock review** to finish.
5. Inspect the workflow timeline and original PDF link. Completion explicitly returns insufficient evidence with no ratio; this is not a financial assessment.

PDF uploads are limited to 50 MB and checked for a PDF header, then parsed in evidence mode. In mock mode the contents remain unread and no extracted facts are invented.

Two SQLite files are used: `data/application.sqlite3` for application/evidence/trace records and `data/checkpoints.sqlite3` for LangGraph persistence. Originals are under `data/documents/<assessment-id>/original.pdf`; hashed raw extraction and trace/model artifacts are under `data/artifacts/<assessment-id>/`. An interrupted job is not restarted automatically: select **Resume workflow**. Submitted reviews have request IDs and rounds; identical retries cannot apply them to newer checkpoints.

## Verify locally

```powershell
uv run --cache-dir .cache/uv --frozen pytest -q --basetemp=.cache/pytest-local
npm.cmd run build --prefix frontend
```

Backend tests cover M1 restart/review behavior and M2/M3 geometry, crop/rotation, evidence isolation, artifact integrity, model request contracts, missing/invented coverage IDs, batch recovery, hard-stop traces and a 200-page synthetic report. They use explicit model substitutes or a fake HTTP transport; they do not spend API credits. The pytest base directory is disposable test data, not application data.

For the real-browser smoke test, install Playwright's Chromium once and run from `frontend`:

```powershell
Set-Location frontend
npx.cmd playwright install chromium
npm.cmd run test:e2e
npm.cmd run test:evidence
```

Run the two browser suites sequentially. They start their own servers and use separate `data/e2e/` and `data/e2e-evidence/` records. Stop existing servers on ports 8000 and 5173 first. The evidence suite generates a synthetic cropped/rotated PDF, selects a figure, checks highlights, saves a manual region and inspects node IO; it explicitly disables the API key. No live model calls or financial assertions are made.

## Project documentation

- [Implementation plan](docs/implementation-plan.md): selected stack, graph/checkpoint behavior, ordered milestones, APIs and acceptance checks.
- [Progress tracker](docs/progress.md): task checklists, milestone status, blockers, verification evidence and next action.
- [Observability and evidence](docs/observability-and-evidence.md): per-node input/process/output, artifact integrity, coordinate provenance, coverage and inspection APIs.
- [Six-node workflow](docs/six-node-workflow.md): current sequence with LLM usage, whole-report coverage, logical splitting, indexing, reference resolution, investigation tools and validation examples.
- [Design decisions](docs/design-decisions.md): consolidated discussion, agent responsibilities, extraction, JSON structure, exact XY provenance, tool boundaries and open decisions.
- [Application plan](docs/shariah-screening-plan.md): scoped workflow, proposed local stack, acceptance criteria and delivery sequence.
- [SC methodology reference](docs/sc-current-methodology.md): dated regulatory baseline, official citations, activity-specific treatments and interpretation questions.

Confirmed requirements and proposed technologies are distinguished in the decision record. An application pass concerns the business-income screen only; it is not an overall Shariah compliance classification.
