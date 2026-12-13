import hashlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from bursa.app import create_app
from bursa.coverage import BatchOutput, SectionEntry, UnitClassification, run_coverage, review_units
from bursa.extraction import extract, native_extract
from bursa.settings import Settings
from bursa.store import Store
from pdf_fixtures import financial_pdf


def setup_report(tmp_path, content=None, **options):
    store = Store(tmp_path)
    assessment_id = str(uuid.uuid4())
    content = content or financial_pdf()
    folder = store.documents / assessment_id
    folder.mkdir()
    (folder / "original.pdf").write_bytes(content)
    store.create(assessment_id, "report.pdf", hashlib.sha256(content).hexdigest(), {"issuer": "Fixture", "fiscal_year_end": "2026-12-31"}, "evidence")
    settings = Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", anthropic_api_key="", _env_file=None, **options)
    return store, settings, assessment_id


class Reviewer:
    def __init__(self, *, omit=False, unknown=False):
        self.calls = []
        self.omit = omit
        self.unknown = unknown

    def review(self, units):
        self.calls.append(units)
        items = [UnitClassification(unit_id=u["unit_id"], classification="relevant", reason="Income evidence.") for u in units]
        if self.omit:
            items = items[:-1]
        if self.unknown:
            items.append(UnitClassification(unit_id="invented", classification="relevant", reason="Invalid"))
        headings = [u for u in units if u["kind"] == "heading"]
        return BatchOutput(items=items, sections=[SectionEntry(evidence_id=u["evidence_id"], title=u["text"], note_number="28", scope="group") for u in headings])


def test_native_geometry_tables_rotations_and_unsupported_scan(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path, financial_pdf(rotated=True, image_page=True))
    run_id = extract(store, settings, assessment_id)
    run = store.evidence.extraction(assessment_id)
    assert len(run["pages"]) == 3
    assert run["pages"][1]["rotation"] == 90
    assert run["pages"][2]["status"] == "unsupported"
    elements = store.evidence.elements(run_id)
    values = [e for e in elements if e["kind"] == "value" and e["text"] == "2,000"]
    assert len(values) >= 1
    value = values[0]
    assert value["bbox"] and all(0 <= x <= 1 for x in value["bbox"])
    assert value["document_sha256"] == store.get(assessment_id)["sha256"]
    assert value["context_ids"]
    context = store.evidence.context(assessment_id, value["id"])
    assert any("Group 2026" in e["text"] for e in context["context"])
    assert any(e["kind"] == "table" and "Rental income" in e["text"] for e in elements)
    assert store.evidence.read_artifact(assessment_id, run["artifact_id"])["kind"] == "raw_extraction"
    assert store.evidence.search(assessment_id, '"bad query') == []
    assert store.evidence.search(assessment_id, "Other income")


def test_cropbox_origin_is_removed_from_display_coordinates(tmp_path):
    store,settings,assessment_id=setup_report(tmp_path,financial_pdf(cropped=True))
    run_id=extract(store,settings,assessment_id)
    run=store.evidence.extraction(assessment_id)
    assert run["pages"][0]["width"]==550
    assert run["pages"][0]["height"]==730
    value=next(e for e in store.evidence.elements(run_id) if e["kind"]=="value" and e["page"]==1 and e["text"]=="2,000")
    assert value["bbox"][0]==pytest.approx((260-30)/550)
    assert all(0<=v<=1 for v in value["bbox"])


def test_extraction_reuse_revisions_and_trace_io(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path)
    first = extract(store, settings, assessment_id)
    assert extract(store, settings, assessment_id) == first
    old_element = store.evidence.elements(first)[0]
    second = extract(store, settings, assessment_id, force=True)
    assert second != first
    assert store.evidence.evidence(assessment_id, old_element["id"])["run_id"] == first
    assert all(e["run_id"] == second for e in store.evidence.search(assessment_id, "income"))
    traces = store.evidence.traces(assessment_id)
    assert len(traces) == 3
    detail = store.evidence.trace(assessment_id, traces[-1]["id"])
    assert detail["input"]["force"] is True
    assert detail["output"]["run_id"] == second
    assert detail["steps"] and detail["duration_ms"] >= 0
    assert len(detail["trace_id"]) == 32


def test_missing_api_key_preserves_extraction_and_blocked_model_trace(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path)
    run_id = extract(store, settings, assessment_id)
    from bursa.coverage import ModelNotConfigured, coverage_summary
    with pytest.raises(ModelNotConfigured):
        run_coverage(store, settings, assessment_id, run_id)
    summary = coverage_summary(store, assessment_id)
    assert summary["run"]["status"] == "blocked"
    assert summary["pending_evidence_ids"]
    assert summary["complete_first_pass"] is False
    trace = next(t for t in store.evidence.traces(assessment_id) if t["name"] == "haiku_coverage_batch")
    detail = store.evidence.trace(assessment_id, trace["id"])
    assert detail["status"] == "blocked"
    assert detail["input"]["request"]["model"] == "claude-haiku-5-5"
    assert "error" in detail["output"]


def test_coverage_all_ids_batches_missing_outputs_and_resume(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path, bursa_coverage_batch_chars=1600)
    run_id = extract(store, settings, assessment_id)
    from bursa.coverage import coverage_summary
    reviewer = Reviewer(omit=True)
    coverage_id = run_coverage(store, settings, assessment_id, run_id, reviewer)
    summary = coverage_summary(store, assessment_id)
    assert len(reviewer.calls) > 1
    assert not summary["complete_first_pass"] and summary["pending_evidence_ids"]
    good = Reviewer()
    assert run_coverage(store, settings, assessment_id, run_id, good) == coverage_id
    summary = coverage_summary(store, assessment_id)
    assert summary["complete_first_pass"]
    assert summary["reviewed_elements"] == summary["total_elements"]
    cached = Reviewer()
    run_coverage(store, settings, assessment_id, run_id, cached)
    assert not cached.calls
    assert summary["sections"] and summary["screening_ready"] is False


def test_unknown_unit_answer_is_discarded_and_never_stored(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path)
    run_id = extract(store, settings, assessment_id)
    run_coverage(store, settings, assessment_id, run_id, Reviewer(unknown=True))
    from bursa.coverage import coverage_summary
    summary = coverage_summary(store, assessment_id)
    assert "invented" not in {i["evidence_id"] for i in summary["items"]}
    assert not summary["pending_evidence_ids"]


def test_long_table_splitting_retains_all_source_characters():
    text = "Income | Group | RM'000\n" + "Rental | 2000\n" * 200
    units = review_units([{"id": "table1", "text": text, "kind": "table", "page": 1}], chunk_chars=200)
    assert len(units) > 1
    assert ''.join(u["text"] for u in units) == text
    assert all("RM'000" in u["context_headers"] for u in units)


def test_api_evidence_traces_manual_selection_and_cross_assessment_isolation(tmp_path):
    settings = Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", anthropic_api_key="", _env_file=None)
    with TestClient(create_app(settings)) as client:
        record = client.post("/assessments", data={"issuer": "Fixture", "fiscal_year_end": "2026-12-31"}, files={"file": ("report.pdf", financial_pdf())}).json()
        assessment_id = record["id"]
        extract(client.app.state.store, settings, assessment_id)
        element = client.get(f"/assessments/{assessment_id}/evidence/search", params={"q": "2,000"}).json()[0]
        assert client.get(f"/assessments/{assessment_id}/evidence/{element['id']}").status_code == 200
        response = client.post(f"/assessments/{assessment_id}/evidence/manual", json={"page": 1, "bbox": [.1,.2,.3,.4], "text": "Manually selected amount", "rationale": "Refine source region."})
        assert response.status_code == 201
        assert response.json()["source"] == "reviewer"
        assert response.json()["coverable"] is False
        assert client.post(f"/assessments/{assessment_id}/evidence/manual", json={"page": 1,"bbox": [.4,.2,.1,.3],"text":"bad","rationale":"bad"}).status_code == 422
        traces = client.get(f"/assessments/{assessment_id}/traces").json()
        detail = client.get(f"/assessments/{assessment_id}/traces/{traces[-1]['id']}").json()
        assert detail["input"] and detail["steps"] and detail["output"]
        second = client.post("/assessments", data={"issuer":"Second","fiscal_year_end":"2026-12-31"},files={"file":("report.pdf",financial_pdf())}).json()["id"]
        assert client.get(f"/assessments/{second}/evidence/{element['id']}").status_code == 404
        assert client.get(f"/assessments/{second}/traces/{traces[-1]['id']}").status_code == 404
        assert client.get(f"/assessments/{second}/artifacts/{traces[-1]['input_artifact_id']}").status_code == 404


def test_integrity_checks_detect_changed_source_and_artifact(tmp_path):
    settings=Settings(bursa_data_dir=tmp_path,bursa_extraction_backend="native",_env_file=None)
    with TestClient(create_app(settings)) as client:
        record=client.post("/assessments",data={"issuer":"Integrity","fiscal_year_end":"2026-12-31"},files={"file":("report.pdf",financial_pdf())}).json()
        assessment_id=record["id"]
        store=client.app.state.store
        extract(store,settings,assessment_id)
        run=store.evidence.extraction(assessment_id)
        artifact=store.evidence.read_artifact(assessment_id,run["artifact_id"])
        (store.data_dir/artifact["path"]).write_text('{}',encoding='utf-8')
        assert client.get(f"/assessments/{assessment_id}/artifacts/{run['artifact_id']}").status_code==409
        (store.documents/assessment_id/'original.pdf').write_bytes(b'%PDF-1.4 changed')
        assert client.get(f"/assessments/{assessment_id}/document").status_code==409


def test_200_page_report_accounted_and_reviewed_in_bounded_batches(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path, financial_pdf(200))
    run_id = extract(store, settings, assessment_id)
    assert len(store.evidence.extraction(assessment_id)["pages"]) == 200
    reviewer = Reviewer()
    run_coverage(store, settings, assessment_id, run_id, reviewer)
    from bursa.coverage import coverage_summary
    summary = coverage_summary(store, assessment_id)
    assert summary["complete_first_pass"]
    assert len(reviewer.calls) > 1
    assert all(len(json.dumps(batch, ensure_ascii=False)) < settings.bursa_coverage_batch_chars + 8000 for batch in reviewer.calls)
    assert {u["page"] for batch in reviewer.calls for u in batch} == set(range(1,201))


def test_flag_page_keeps_earlier_reasons():
    from bursa.extraction import flag_page
    page = {"status": "partial", "reason": "Images present."}
    flag_page(page, "partial", "Missing geometry.")
    flag_page(page, "partial", "Missing geometry.")
    assert page == {"status": "partial", "reason": "Images present. | Missing geometry."}
    fresh = {"status": "successful", "reason": None}
    flag_page(fresh, "partial", "Docling stopped.")
    assert fresh == {"status": "partial", "reason": "Docling stopped."}


def test_layout_boxes_are_not_reported_as_tables():
    from bursa.extraction import is_layout_table
    page = {"width": 842, "height": 595, "origin_x": 0, "origin_y": 0}
    real = [["Income", "2026"], ["Rental", "2,000"]]
    assert not is_layout_table(real, (10, 10, 400, 200), page)
    assert is_layout_table([["In this report\nWho We Are"]], (10, 10, 400, 200), page)          # one cell
    assert is_layout_table([["Our", "Are", "Report"]], (10, 10, 400, 200), page)                  # one row
    assert is_layout_table([["Our"], ["Are"], ["Report"]], (10, 10, 400, 200), page)              # one column
    assert is_layout_table([["", ""], [None, ""]], (10, 10, 400, 200), page)                      # empty
    assert is_layout_table(real, (-850, -8, 850, 603), page)                                      # off the page (spread)


def test_partial_docling_result_warns_and_names_missing_pages(tmp_path, monkeypatch):
    import bursa.extraction as extraction
    store, settings, assessment_id = setup_report(tmp_path, financial_pdf(page_count=3))
    settings = settings.model_copy(update={"bursa_extraction_backend": "docling", "bursa_docling_timeout_seconds": 5})

    def fake_docling(path, pages, run_id, settings, observation):
        element = {"id": f"{run_id}:d1", "run_id": run_id, "page": 1, "kind": "paragraph", "text": "Docling paragraph for page one.",
                   "coverable": True, "bbox": [.1, .1, .5, .2], "regions": [{"page": 1, "bbox": [.1, .1, .5, .2]}], "source": "docling", "context_ids": []}
        return {"docling": "stub"}, [element], "partial_success"

    monkeypatch.setattr(extraction, "docling_extract", fake_docling)
    extract(store, settings, assessment_id)
    run = store.evidence.extraction(assessment_id)
    assert run["status"] == "partial"
    assert len(run["warnings"]) == 1
    assert "partial result" in run["warnings"][0] and "2-3" in run["warnings"][0] and "5 s" in run["warnings"][0]
    assert run["pages"][0]["status"] == "successful"
    assert all("Docling did not finish" in p["reason"] for p in run["pages"][1:])

    text = extraction.readable_text(store, assessment_id)
    page_one, page_two = text.split("## Page 1")[1].split("## Page 2")
    assert "Docling paragraph for page one." in page_one and "Docling content is not available" not in page_one
    assert "Docling content is not available" in page_two and "Other income (continued)" in page_two


def test_readable_text_endpoint(tmp_path):
    settings = Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", anthropic_api_key="", _env_file=None)
    with TestClient(create_app(settings)) as client:
        assessment_id = client.post("/assessments", data={"issuer": "Fixture", "fiscal_year_end": "2026-12-31"}, files={"file": ("report.pdf", financial_pdf())}).json()["id"]
        assert client.get(f"/assessments/{assessment_id}/extraction/text").status_code == 404
        run_id = extract(client.app.state.store, settings, assessment_id)
        response = client.get(f"/assessments/{assessment_id}/extraction/text", params={"run_id": run_id})
        assert response.status_code == 200 and response.headers["content-type"].startswith("text/plain")
        assert "## Page 1" in response.text and "## Page 2" in response.text
        assert "Revenue is analysed by operating segment in Note 28." in response.text


def test_extraction_status_flags_outdated_settings(tmp_path):
    from bursa.extraction import extraction_status
    store, settings, assessment_id = setup_report(tmp_path)
    assert extraction_status(store, settings, assessment_id) == {"has_extraction": False, "outdated": False, "progress": None}
    extract(store, settings, assessment_id)
    assert extraction_status(store, settings, assessment_id)["outdated"] is False
    changed = settings.model_copy(update={"bursa_docling_timeout_seconds": 7200})
    assert extraction_status(store, changed, assessment_id)["outdated"] is True


def test_intentionally_blank_pages_count_as_blank(tmp_path):
    from io import BytesIO
    from reportlab.pdfgen import canvas
    from bursa.extraction import BLANK_PAGE
    assert BLANK_PAGE.fullmatch("This page has been intentionally left blank.")
    assert BLANK_PAGE.fullmatch("[ Page intentionally left blank ]")
    assert not BLANK_PAGE.fullmatch("Revenue was intentionally left blank in the prior year table.")
    output = BytesIO()
    pdf = canvas.Canvas(output, pagesize=(612, 792))
    pdf.drawString(200, 400, "This page has been intentionally left blank.")
    pdf.showPage(); pdf.save()
    pages, _ = native_extract(BytesIO(output.getvalue()), "run")
    assert pages[0]["status"] == "blank" and pages[0]["reason"] == "Intentionally blank page."


def test_pages_with_undecodable_font_codes_are_flagged():
    from bursa.extraction import undecodable_pages
    codes = "".join(f"(cid:{n})" for n in range(7, 13))
    elements = [
        {"page": 1, "kind": "paragraph", "text": "Revenue grew 5%."},
        {"page": 2, "kind": "paragraph", "text": f"Heineken Malaysia Berhad {codes}"},
        {"page": 2, "kind": "value", "text": codes},                 # counted once, through its line
        {"page": 3, "kind": "paragraph", "text": "One stray (cid:3) code"},
    ]
    assert undecodable_pages(elements) == [2]
