# Bursa business-income screening POC

Local agentic proof of concept for business-income screening of Malaysian annual reports, with evidence traceability, documented reasoning and observability. It extracts a digital PDF with exact source positions, has Claude Haiku 5.5 review every part of the report and then investigate income, and lets a person decide on each proposed figure and treatment. The business-income ratio is then calculated from those decisions alone, with Decimal arithmetic, frozen as a numbered version, and exported as a dossier that can be re-checked without the app or a model. No deployment is included. A pass concerns the business-income screen only; it is not an overall Shariah classification.

Selected stack: LangGraph, Claude Haiku 5.5 (or a local model on Ollama) through a LiteLLM gateway, SQLite FTS5, FastAPI, React/PDF.js and Docling. Node 4 contains an Agent/Tools investigation loop. English digital PDFs are the first implementation target.

## Run locally on Windows

Prerequisites: Python 3.13, uv, Node.js 22.12+ (or a compatible newer version), and npm. Run the following from the repository root:

```powershell
uv sync --cache-dir .cache/uv --frozen
npm.cmd ci --prefix frontend
if (-not (Test-Path -LiteralPath .env)) { Copy-Item -LiteralPath .env.example -Destination .env }
.\scripts\download-docling-models.ps1
```

Open three PowerShell terminals at the repository root:

```powershell
# Terminal 1: the LiteLLM gateway that every model call goes through (first run installs it into .cache\gateway).
# Start Docker Desktop first to get its database: the request log and portal, the backend's budget and alerts.
.\scripts\start-gateway.ps1
```

```powershell
# Terminal 2: API and one background worker
.\scripts\start-backend.ps1
```

```powershell
# Terminal 3: web interface
.\scripts\start-frontend.ps1
```

Open **http://127.0.0.1:5173**. The API is at http://127.0.0.1:8000, with interactive API documentation at `/docs`. Keep one backend process; multiple API workers sharing the same local files are unsupported. Stop servers with Ctrl+C. Do not enable Uvicorn reload while demonstrating restart recovery.

The application defaults to **evidence mode**. Edit `.env` locally to configure `ANTHROPIC_API_KEY` for Haiku mapping/coverage, `LITELLM_MASTER_KEY` (any value starting with `sk-`) for the gateway, and `BURSA_GATEWAY_KEY` (another `sk-` value you make up) for the backend's own key on the gateway; never put keys in the frontend or repository. Relative data paths resolve from the repository root when using the startup scripts. `data/`, `.cache/` and secrets are ignored by Git.

### Choosing the model: Haiku or a local model

Every model call goes through the LiteLLM gateway; its models, timeouts and retries are in `gateway/models.yaml`. Choose the model in `.env`, then restart the backend:

- `BURSA_LLM_PROVIDER=haiku` (the default): Claude Haiku 5.5, as before. The requests reach Anthropic unchanged through the gateway's Anthropic-format endpoint, and only the gateway holds `ANTHROPIC_API_KEY`.
- `BURSA_LLM_PROVIDER=ollama`: a local model on [Ollama](https://ollama.com), with no API key and no charge. Start Ollama, pull the model (`ollama pull qwen3.5:4b`) and set `BURSA_OLLAMA_MODEL` to one of the models listed in `gateway/models.yaml`. `BURSA_OLLAMA_CONTEXT_TOKENS` (default 40960) is sent to Ollama with every request, because Ollama's own default is far smaller and cuts longer prompts without saying so.

Admin shows the model in use at the top, with a ✓ once the gateway has checked that the model answers (**Model not answering** otherwise), and **Gateway offline** when the gateway does not answer. If the gateway or Ollama is not running, the local model is not pulled or not listed in `gateway/models.yaml`, or the backend's budget is used up, a run stops at **needs configuration** with what to do; do it and select **Resume workflow**. The gateway reads `.env` the way the backend does: a variable already set in your environment wins over `.env`.

### The gateway's portal, budget and request log

LiteLLM is free and runs locally. With Docker Desktop running, the start script also starts the gateway's database (Postgres in Docker on port 5442, data in `.cache\gateway-db`) and registers `BURSA_GATEWAY_KEY` with a budget of `BURSA_GATEWAY_BUDGET_USD` (US$5 by default) per 30 days, an alert at 80%, request limits and the models in `gateway/models.yaml`. The gateway does the retries (twice on 429 and 5xx), applies each model's timeout, and works out the cost of each call.

- **Portal:** http://127.0.0.1:4000/ui, user name `admin`, password `LITELLM_MASTER_KEY`. **Logs** lists every model call with its prompt, answer, tokens, cost and time; search for a report's ID to find its calls. **Usage** shows spend by model and by tag (`assessment:<id>`, `step:<name>`, `prompt:<version>`). **Virtual Keys** shows the backend key's budget and spend.
- **Timeline** in Admin links to the portal's log rather than repeating it.
- **Budget alerts:** at 80%, 85%, 95% and 100% of the budget, the gateway tells the backend, and Admin shows **Budget alert** on its next health refresh (every five seconds after the previous response). Invalid or non-finite amounts are rejected. When the budget is used up, runs stop at **needs configuration**: raise `BURSA_GATEWAY_BUDGET_USD`, restart the gateway, then resume.
- **Without Docker** the gateway still serves every model, with retries, timeouts and cost, but without its log, portal, key, budget or alerts; leave `BURSA_GATEWAY_KEY` empty then. The start script says which features are off.

Docling uses the downloaded local layout/table models in `.cache/docling`. OCR is deferred. If Docling cannot process the document, native-text fallback is retained with explicit warnings and partial page coverage. To test native extraction without model downloads, set `BURSA_EXTRACTION_BACKEND=native` in `.env` and restart. This explicitly selects a different extraction configuration, not a hidden model fallback.

## Screening a report, end to end

The switch at the top right chooses how much is shown, and the browser remembers the choice.

- **Consumer** (the default) is for checking a report and reading its result, in plain words. Each report is one page with the PDF beside it:
  - **The answer at the top:** Passes, Fails or Not enough information. It shows the share of income from activities that are not allowed, against the 5% limit. Below it is **Open full report** (the printable dossier). While the report waits for you, the same place shows what is left to check, with **Finish and save result** and **Ask the AI to look again**.
  - **Result:** how the share is worked out, which income counts as not allowed, what total income is made of, things to note, and what is still to check.
  - **Check figures:** one card per audited figure, with its amount in ringgit, its page and what the AI says. **Agree**, **Change** (the amount, or how it counts, split by percent) or **Not used**, each with **Undo**. The parts of total income and the company's own Shariah figures are on the same tab.
  - **Questions:** the AI's open questions, rules to confirm, and checks to explain.
  - **Find in report:** search by word or number; a result is highlighted in the PDF.
- **Admin** shows everything, as the steps below describe:
  - the Overview, Pages, Search, Model review, Investigation, Review & result, Timeline and Trace views;
  - the extraction details and the JSON dossier;
  - frozen versions with replay, and the decision history;
  - ledger revisions, evidence IDs and hashes, and selecting a source region on the PDF.

Both modes record the same decisions through the same API, so you can switch at any time. Nothing is removed, only kept to Admin. The steps below use the Admin names.

1. **Upload** an English digital PDF with the company name and financial year end, then select **Extract and review report**. The original file and its SHA-256 are kept unchanged.
2. **Extraction** reads every page twice: pdfplumber for the text layer and exact positions, then Docling for layout and tables. Pages that cannot be read fully are flagged in **Pages**. **Search** finds a figure or note; selecting a match highlights it in the PDF.
3. **Model review** (coverage): Haiku reviews every extracted text unit in bounded batches and labels it relevant, context, uncertain or unrelated, building a map of sections and notes. Without an API key, the assessment stops here at **needs configuration**. Set the key in `.env`, restart the backend and select **Resume workflow**.
4. **Investigation**: Haiku follows the income lines through the statements and notes with validated tools. It proposes figures, which parts of group total income they belong to, and classifications under the versioned SC policies, citing evidence for each. A second check reviews the classifications. Nothing invented passes: every amount must appear in its cited evidence. Gaps become questions, not guesses.
5. **Review & result**: decide on each figure and treatment (accept, correct or reject, with a reason). Split a figure across policies if needed, confirm or rule out policies whose applicability is unresolved, answer open questions and acknowledge warnings. The preview shows what the result would be and what is still needed. Then select **Accept and freeze the result** on the Overview, or **Request another investigation** with a note.
6. **Result**: accepting freezes version 1 of the calculation. It is a pass, a fail, or *insufficient evidence* with the reasons listed. Changing a decision later freezes a new version; earlier versions never change. **Replay** recalculates any version from its stored inputs, without a model.
7. **Dossier**: **Open printable dossier** gives a page to print or save as PDF. **Download dossier (JSON)** gives the same content as a file. It lists the result and formula, every numerator item and part of group total income with the evidence it cites, the policy set, coverage, unresolved issues, the reviewer's decisions and the run record. Re-check a downloaded file without the database or a model:

   ```powershell
   $env:PYTHONPATH = "backend"; .venv\Scripts\python.exe -m bursa.dossier verify path\to\dossier.json
   ```

8. **Timeline** shows every workflow run: its stages and timings, investigator tool calls, refused tool calls, the second check's verdicts and errors, with a link to the model calls and their cost in the LiteLLM portal. **Trace** shows each step's full input, process and output.

Re-running is cheap where nothing changed: an unchanged extraction and completed coverage batches are reused, and a restarted investigation re-runs saved tool calls without asking the model again. **Re-extract document** keeps old records, invalidates the current coverage and result, and moves the graph back to coverage.

See the [observability and evidence contract](docs/observability-and-evidence.md) for trace fields, source lineage, API endpoints and recovery behavior.

## M1 demonstration

For the original mock workflow, set `BURSA_WORKFLOW_MODE=mock` before starting the backend. Existing M1 assessments retain their mock mode even when new uploads use evidence mode. Mock mode makes no model calls and requires no API key or Docling models.

1. Upload a PDF and enter the company and financial year end. The original bytes, SHA-256 and metadata are retained; duplicate uploads create separate assessments.
2. Select **Run mock workflow**. The six-stage LangGraph executes placeholders and pauses at human review. Node 4 runs its internal Agent/Tools loop without contacting Haiku.
3. At the review checkpoint, stop and restart the backend. Refresh the browser and select the saved assessment. The original thread and pending review survive.
4. Select **Request another investigation** to exercise another mock investigation/review round, or **Accept mock review** to finish.
5. Inspect the workflow timeline and original PDF link. Completion explicitly returns insufficient evidence with no ratio; this is not a financial assessment. Mock results have no dossier.

PDF uploads are limited to 50 MB and checked for a PDF header, then parsed in evidence mode. In mock mode the contents remain unread and no extracted facts are invented.

Two SQLite files are used: `data/application.sqlite3` for application/evidence/trace records and `data/checkpoints.sqlite3` for LangGraph persistence. Originals are under `data/documents/<assessment-id>/original.pdf`; hashed raw extraction and trace/model artifacts are under `data/artifacts/<assessment-id>/`. An interrupted job is not restarted automatically: select **Resume workflow**. Submitted reviews have request IDs and rounds; identical retries cannot apply them to newer checkpoints.

## Verify locally

```powershell
uv run --cache-dir .cache/uv --frozen pytest -q --basetemp=.cache/pytest-local
npm.cmd run build --prefix frontend
```

The backend tests use scripted model substitutes or a fake HTTP transport and spend no API credits. They cover:
- restart and review behavior;
- extraction geometry and evidence isolation;
- coverage on a 200-page synthetic report;
- a scripted investigation that follows a distant note;
- the review ledger and the 5% threshold cases;
- frozen calculations, replay, and the dossier and its offline check.
- model calls through the gateway: Haiku's requests unchanged on its Anthropic-format endpoint, the backend key, tags and cost, gateway-owned completion retries, SDK retries for Anthropic token counts (which bypass the gateway router), the budget and model-access errors, budget alerts and the model check, and the local route's JSON answers, tool calls, size limits and errors;
- the start script's key registration, against a fake gateway.

The pytest base directory is disposable test data, not application data.

Browser tests: install Playwright's Chromium once, then run from `frontend`:

```powershell
Set-Location frontend
npx.cmd playwright install chromium
npm.cmd run test:e2e        # M1 mock workflow
npm.cmd run test:evidence   # extraction, search, highlights, manual region, node IO
npm.cmd run test:review     # review, accept, freeze, replay, timeline, dossier and its offline check
```

Run the suites one at a time. Each starts its own servers with its own `data/e2e*` folder, selects Haiku and disables the API key, so no model is called whatever `.env` says. The review suite first runs `tests/e2e_seed.py`, which takes the scripted 8-page report through the real graph to the review, without a model. The suites use ports 8000 and 5173 by default. To run them while the app is open, move them, for example `$env:BURSA_E2E_API_PORT = "8299"; $env:BURSA_E2E_UI_PORT = "5299"`.

## Known limitations

- **Reports:** English digital PDFs only. There is no OCR: scanned pages and pages whose fonts cannot be decoded are flagged as not fully read. The reviewer must acknowledge them before a result.
- **Scope:** the business-income screen only, for financial years ending on or after 31 December 2025 (the single 5% benchmark). Earlier years are refused, because the historical method is not implemented. Financial-ratio screening and qualitative assessment are out of scope.
- **Policies:** paraphrased from SC publications (`sc-business-income-2026-12-11`), not SAC rulings. Some applicability questions cannot be settled by the system and are left to the reviewer: the cinema and food-and-beverage tenant treatments, and share dealing.
- **Group total income:** always built from reviewed audited parts. A company-stated screening total is only a cross-check.
- **Model quality:** measured on one real report end to end (Heineken Malaysia FY2025, 13 investigation rounds) and on the coverage of one more (Bank Islam, first 137 pages). The second check uses the same model family as the investigator. Coverage has not been adjudicated across representative reports.
- **Local models:** the local option is for running without an API key. It has only been checked on the 8-page synthetic report. There, `qwen3.5:4b` covered all 38 elements, but its proposed figures cited evidence that does not exist and were refused. Its quality on real reports is not measured. On this laptop (RTX 3060, 6 GB) a coverage batch takes about 2 minutes and an investigator turn about 30 seconds. A request larger than the context window (`BURSA_OLLAMA_CONTEXT_TOKENS`) is refused rather than cut.
- **Cost figures:** the gateway's figure for each call, from LiteLLM's model price list; check actual billing in the Anthropic Console. Calls recorded before the gateway worked out costs were estimated at list prices.
- **Gateway database:** needs Docker Desktop. Postgres listens on 127.0.0.1:5442 with a fixed local password; it is not exposed beyond this machine.
- **Deployment:** a local, single-user application with one background worker and SQLite. There are no accounts, no access control and no deployment. Local hashes detect changed files, but this is not tamper-proof storage.
- **Extraction issues:** design decisions §10.7 lists the known ones, such as near-duplicate lines and continuation headings.

## Measured results so far

- **Heineken Malaysia Berhad, FY2025 (152 pages):**
  - **Extraction:** 26,166 elements; 6 pages (134–139) had undecodable fonts.
  - **Coverage:** 47 Haiku batches, about US$0.20. 3,041 of 12,221 text units were reviewed; the rest were set aside as duplicates or page furniture, with no income lines among them.
  - **Investigation:** 13 rounds while the investigator was being developed, together about US$0.83. The reference round 13 used 11 turns and 34 tool calls. It found revenue, other income and finance income in the audited statements, matching the company's stated total income of RM2,805,888k. It also found that the company's own Shariah disclosure leaves RM1,010k of bank-deposit interest off its non-compliant list.
  - **Cost:** about US$1.03 in total across 478 model calls.
  - **Result:** on a copy, reviewed and frozen, it **fails the business-income screen** (99.77% on settled items, 100% with other income accepted as alcohol-related), and the replay is identical.
- **Bank Islam (first 137 pages):** coverage found 17 of 19 income items on a draft answer list. Both misses were caused by a page-furniture rule, which has since been fixed (`scope-v2`).

## Project documentation

- [How Bursa Screening works](docs/system-guide.md): the whole system in 25 diagrams, from upload to a frozen, re-checkable result, including the model gateway, the data model and the tests.
- [Implementation plan](docs/implementation-plan.md): selected stack, graph/checkpoint behavior, ordered milestones, APIs and acceptance checks.
- [Progress tracker](docs/progress.md): task checklists, milestone status, blockers, verification evidence and next action.
- [Observability and evidence](docs/observability-and-evidence.md): per-node input/process/output, artifact integrity, coordinate provenance, coverage and inspection APIs.
- [Six-node workflow](docs/six-node-workflow.md): current sequence with LLM usage, whole-report coverage, logical splitting, indexing, reference resolution, investigation tools and validation examples.
- [Design decisions](docs/design-decisions.md): consolidated discussion, agent responsibilities, extraction, JSON structure, exact XY provenance, tool boundaries and open decisions.
- [Application plan](docs/shariah-screening-plan.md): scoped workflow, proposed local stack, acceptance criteria and delivery sequence.
- [SC methodology reference](docs/sc-current-methodology.md): dated regulatory baseline, official citations, activity-specific treatments and interpretation questions.

Confirmed requirements and proposed technologies are distinguished in the decision record. An application pass concerns the business-income screen only; it is not an overall Shariah compliance classification.
