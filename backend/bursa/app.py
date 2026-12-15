import hashlib
import uuid
import time
from contextlib import asynccontextmanager
from datetime import date
from typing import Annotated
import json

import httpx
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import ValidationError

from bursa.models import CalculateRequest, LedgerDecisions, ReportMetadata, ReviewDecision, ManualEvidence
from bursa.runtime import Conflict, Runtime
from bursa.settings import Settings
from bursa.store import Store
from bursa.tracing import span
from bursa.coverage import coverage_summary
from bursa.extraction import extraction_status, readable_text

MAX_UPLOAD_BYTES = 50 * 1024 * 1024


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app):
        store = Store(settings.data_dir)
        app.state.store = store
        app.state.runtime = Runtime(store, settings)
        yield
        app.state.runtime.close()

    app = FastAPI(title="Bursa screening POC", version="0.1.0", lifespan=lifespan)

    def get_record(assessment_id):
        try:
            return app.state.store.get(assessment_id)
        except KeyError:
            raise HTTPException(404, "Assessment not found") from None

    def gateway_reachable():
        try:
            return httpx.get(f"{settings.gateway_url}/health/liveliness", timeout=1).is_success
        except httpx.HTTPError:
            return False

    @app.get("/health")
    def health():
        return {"status": "ok", "mode": settings.bursa_workflow_mode, "model_calls_enabled": settings.bursa_workflow_mode == "evidence" and settings.model_configured,
                "provider": settings.bursa_llm_provider, "model": settings.model, "model_label": settings.model_label,
                "gateway_url": settings.gateway_url, "gateway_reachable": gateway_reachable(),
                "fts5": True, "extraction_backend": settings.bursa_extraction_backend}

    @app.get("/assessments")
    def assessments():
        return app.state.store.list_assessments()

    @app.post("/assessments", status_code=201)
    async def upload(
        file: Annotated[UploadFile, File()],
        issuer: Annotated[str, Form()],
        fiscal_year_end: Annotated[date, Form()],
        currency: Annotated[str | None, Form()] = None,
        unit: Annotated[str | None, Form()] = None,
    ):
        upload_started=time.perf_counter()
        try:
            metadata = ReportMetadata(issuer=issuer.strip(), fiscal_year_end=fiscal_year_end, currency=currency, unit=unit)
        except ValidationError as error:
            raise HTTPException(422, str(error)) from None
        assessment_id = str(uuid.uuid4())
        folder = app.state.store.documents / assessment_id
        folder.mkdir()
        path = folder / "original.pdf"
        digest = hashlib.sha256()
        size = 0
        try:
            with path.open("xb") as output:
                while chunk := await file.read(1024 * 1024):
                    if size == 0 and not chunk.startswith(b"%PDF-"):
                        raise HTTPException(400, "Upload must begin with a PDF header.")
                    size += len(chunk)
                    if size > MAX_UPLOAD_BYTES:
                        raise HTTPException(413, "PDF must be at most 50 MB.")
                    digest.update(chunk)
                    output.write(chunk)
            if not size:
                raise HTTPException(400, "PDF is empty.")
            # Treat the browser filename as display metadata only, never a path.
            filename = (file.filename or "report.pdf").replace("\\", "/").split("/")[-1][:200]
            app.state.store.create(assessment_id, filename, digest.hexdigest(), metadata.model_dump(mode="json"), settings.bursa_workflow_mode)
        except Exception:
            path.unlink(missing_ok=True)
            folder.rmdir()
            raise
        finally:
            await file.close()
        with span(app.state.store.evidence,assessment_id,"upload_report",{"filename":filename,"metadata":metadata.model_dump(mode="json"),"document_sha256":digest.hexdigest()},"upload") as observation:
            observation.step("original_pdf_saved",{"bytes":size,"sha256":digest.hexdigest(),"version":1})
            observation.finish({"assessment_id":assessment_id,"document_version":1,"document_sha256":digest.hexdigest()},upload_duration_ms=(time.perf_counter()-upload_started)*1000)
        return get_record(assessment_id)

    @app.get("/assessments/{assessment_id}")
    def assessment(assessment_id: str):
        return get_record(assessment_id)

    @app.post("/assessments/{assessment_id}/run", status_code=202)
    def run(assessment_id: str):
        get_record(assessment_id)
        try:
            return app.state.runtime.start(assessment_id)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.get("/assessments/{assessment_id}/review")
    def review_status(assessment_id: str):
        record = get_record(assessment_id)
        return {"pending": record["pending_review"], "history": app.state.store.reviews(assessment_id)}

    @app.post("/assessments/{assessment_id}/review", status_code=202)
    def review(assessment_id: str, decision: ReviewDecision):
        get_record(assessment_id)
        try:
            return app.state.runtime.review(assessment_id, decision)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.get("/assessments/{assessment_id}/events")
    def events(assessment_id: str):
        get_record(assessment_id)
        return app.state.store.events(assessment_id)

    @app.get("/assessments/{assessment_id}/document")
    def document(assessment_id: str):
        record = get_record(assessment_id)
        path = app.state.store.documents / record["id"] / "original.pdf"
        if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
            raise HTTPException(409, "Original PDF integrity check failed; source highlights cannot be trusted.")
        return FileResponse(path, media_type="application/pdf", filename=record["filename"], content_disposition_type="inline")

    def lookup(function, *args):
        try:
            return function(*args)
        except KeyError:
            raise HTTPException(404, "Evidence or trace not found in this assessment") from None

    @app.get("/assessments/{assessment_id}/extraction")
    def extraction(assessment_id: str, run_id: str | None = None):
        get_record(assessment_id)
        return app.state.store.evidence.extraction(assessment_id, run_id)

    @app.get("/assessments/{assessment_id}/extraction/status")
    def extraction_state(assessment_id: str):
        get_record(assessment_id)
        return extraction_status(app.state.store, settings, assessment_id)

    @app.get("/assessments/{assessment_id}/extraction/text", response_class=PlainTextResponse)
    def extraction_text(assessment_id: str, run_id: str | None = None):
        get_record(assessment_id)
        text = readable_text(app.state.store, assessment_id, run_id)
        if text is None:
            raise HTTPException(404, "No extraction for this assessment yet")
        return PlainTextResponse(text, media_type="text/plain; charset=utf-8")

    @app.post("/assessments/{assessment_id}/extractions", status_code=202)
    def reextract(assessment_id: str):
        get_record(assessment_id)
        try:
            return app.state.runtime.reextract(assessment_id)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.get("/assessments/{assessment_id}/evidence/search")
    def search(assessment_id: str, q: str = "", limit: int = 20):
        record = get_record(assessment_id)
        repository=app.state.store.evidence
        with span(repository, assessment_id, "search_evidence", {"query":q[:1000],"limit":max(1,min(limit,50)),"extraction_run_id":record["latest_extraction_id"]}, "tool") as observation:
            observation.step("sqlite_fts5_search", {"scope":"current assessment and extraction version"})
            result=repository.search(assessment_id, q[:1000], max(1, min(limit, 50)))
            observation.finish({"matches":result})
            return result

    @app.get("/assessments/{assessment_id}/evidence")
    def evidence(assessment_id: str, page: int | None = None, limit: int = 50, offset: int = 0):
        record = get_record(assessment_id)
        if not record["latest_extraction_id"]:
            return []
        return app.state.store.evidence.elements(record["latest_extraction_id"], page=page, limit=max(1,min(limit,200)), offset=max(0,offset))

    @app.post("/assessments/{assessment_id}/evidence/manual", status_code=201)
    def manual_evidence(assessment_id: str, selection: ManualEvidence):
        record = get_record(assessment_id)
        if record["status"] == "running":
            raise HTTPException(409, "Wait for processing to finish before annotating evidence.")
        repository = app.state.store.evidence
        extraction = repository.extraction(assessment_id)
        if not extraction or selection.page > len(extraction["pages"]):
            raise HTTPException(422, "Selection page is not in the current extraction.")
        with span(repository, assessment_id, "manual_source_annotation", {"extraction_run_id": extraction["id"], "document_sha256": record["sha256"], "selection": selection.model_dump()}, "review") as observation:
            element = {"id": f"{extraction['id']}:manual:{uuid.uuid4()}", "run_id": extraction["id"], "page": selection.page, "kind": "manual", "text": selection.text, "bbox": selection.bbox, "coverable": False, "coordinate_system": "normalized_top_left_display", "source": "reviewer", "granularity": "manual_region", "rationale": selection.rationale, "document_sha256": record["sha256"], "document_version": record["document_version"], "context_ids": [], "warning": "Reviewer-supplied text/location; not automatically verified against PDF content."}
            with app.state.store.connect() as db:
                repository.insert_elements(db, assessment_id, extraction["id"], [element])
            observation.step("manual_annotation_saved", {"evidence_id": element["id"], "does_not_complete_model_coverage": True})
            observation.finish(element)
            return element

    @app.get("/assessments/{assessment_id}/evidence/{evidence_id}")
    def evidence_detail(assessment_id: str, evidence_id: str):
        get_record(assessment_id)
        return lookup(app.state.store.evidence.context, assessment_id, evidence_id)

    @app.get("/assessments/{assessment_id}/coverage")
    def coverage(assessment_id: str):
        get_record(assessment_id)
        return coverage_summary(app.state.store, assessment_id)

    @app.get("/assessments/{assessment_id}/investigation")
    def investigation_state(assessment_id: str):
        get_record(assessment_id)
        from bursa.investigation import summary
        return summary(app.state.store, assessment_id)

    @app.get("/assessments/{assessment_id}/ledger")
    def ledger(assessment_id: str):
        get_record(assessment_id)
        from bursa.review import ledger_view
        return ledger_view(app.state.store, assessment_id)

    @app.post("/assessments/{assessment_id}/ledger")
    def ledger_decisions(assessment_id: str, payload: LedgerDecisions):
        get_record(assessment_id)
        from bursa.review import LedgerRejected, ledger_view
        try:
            app.state.runtime.decide(assessment_id, payload)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None
        except LedgerRejected as error:
            raise HTTPException(422, str(error)) from None
        return ledger_view(app.state.store, assessment_id)

    @app.post("/assessments/{assessment_id}/calculate")
    def calculate(assessment_id: str, payload: CalculateRequest):
        get_record(assessment_id)
        try:
            return app.state.runtime.recalculate(assessment_id, payload.based_on_revision)
        except Conflict as error:
            raise HTTPException(409, str(error)) from None

    @app.get("/assessments/{assessment_id}/calculations")
    def calculation_list(assessment_id: str):
        get_record(assessment_id)
        from bursa.review import calculations
        return calculations(app.state.store, assessment_id)

    @app.get("/assessments/{assessment_id}/calculations/{version}")
    def calculation_detail(assessment_id: str, version: int):
        get_record(assessment_id)
        from bursa.review import calculation
        try:
            return calculation(app.state.store, assessment_id, version)
        except KeyError:
            raise HTTPException(404, "Calculation version not found") from None

    @app.post("/assessments/{assessment_id}/calculations/{version}/replay")
    def calculation_replay(assessment_id: str, version: int):
        get_record(assessment_id)
        from bursa.review import replay
        try:
            return replay(app.state.store, assessment_id, version)
        except KeyError:
            raise HTTPException(404, "Calculation version not found") from None

    @app.get("/assessments/{assessment_id}/timeline")
    def run_timeline(assessment_id: str):
        get_record(assessment_id)
        from bursa.dossier import timeline
        return timeline(app.state.store, assessment_id)

    def export_dossier(assessment_id, version, form):
        from bursa.dossier import NoCalculation, build
        record = get_record(assessment_id)
        try:
            dossier = build(app.state.store, assessment_id, version)
        except NoCalculation as error:
            raise HTTPException(404, str(error)) from None
        with span(app.state.store.evidence, assessment_id, "export_dossier", {"version": dossier["calculation"]["version"], "format": form}, "report") as observation:
            observation.finish({"dossier_version": dossier["dossier_version"], "content_sha256": dossier["content_sha256"],
                                "result_sha256": dossier["calculation"]["result_sha256"], "replay_matches": dossier["replay"]["matches"]})
        stem = "".join(ch if ch.isalnum() else "-" for ch in record["metadata"]["issuer"]).strip("-")[:60] or "assessment"
        return dossier, f"{stem}-dossier-v{dossier['calculation']['version']}"

    @app.get("/assessments/{assessment_id}/dossier")
    def dossier_json(assessment_id: str, version: int | None = None, download: bool = False):
        dossier, name = export_dossier(assessment_id, version, "json")
        headers = {"Content-Disposition": f'attachment; filename="{name}.json"'} if download else {}
        return JSONResponse(dossier, headers=headers)

    @app.get("/assessments/{assessment_id}/dossier.html", response_class=HTMLResponse)
    def dossier_html(assessment_id: str, version: int | None = None):
        from bursa.dossier import render_html
        dossier, _ = export_dossier(assessment_id, version, "html")
        return HTMLResponse(render_html(dossier))

    @app.get("/assessments/{assessment_id}/traces")
    def traces(assessment_id: str):
        get_record(assessment_id)
        return app.state.store.evidence.traces(assessment_id)

    @app.get("/assessments/{assessment_id}/traces/{trace_id}")
    def trace_detail(assessment_id: str, trace_id: str):
        get_record(assessment_id)
        return lookup(app.state.store.evidence.trace, assessment_id, trace_id)

    @app.get("/assessments/{assessment_id}/artifacts/{artifact_id}")
    def artifact(assessment_id: str, artifact_id: str):
        get_record(assessment_id)
        try:
            return lookup(app.state.store.evidence.read_artifact, assessment_id, artifact_id)
        except ValueError as error:
            raise HTTPException(409, str(error)) from None

    return app


app = create_app()
