import hashlib
import importlib.metadata
import json
import re
import uuid
from pathlib import Path

import pdfplumber

from bursa.store import now
from bursa.tracing import span, safe_error


def normalize_box(box, width, height):
    x0, y0, x1, y1 = map(float, box)
    if width <= 0 or height <= 0 or x1 < x0 or y1 < y0:
        return None
    values = [x0/width, y0/height, x1/width, y1/height]
    if any(v < -0.01 or v > 1.01 for v in values):
        return None
    return [max(0., min(1., v)) for v in values]


BLANK_PAGE = re.compile(r"\W*(this\s+)?page\s+(has\s+been\s+|is\s+)?(intentionally|deliberately)\s+(been\s+)?left\s+blank\W*", re.I)


def flag_page(page, status, reason):
    """Mark a page as having a problem without discarding reasons recorded earlier."""
    if page["status"] == "successful":
        page["status"] = status
    reasons = [r for r in (page.get("reason") or "").split(" | ") if r]
    if reason not in reasons:
        reasons.append(reason)
    page["reason"] = " | ".join(reasons)


CID_CODE = re.compile(r"\(cid:\d+\)")
CID_CODES_PER_PAGE = 5


def undecodable_pages(elements):
    """Pages whose text contains (cid:N) codes: glyphs the PDF font gives no character for.
    pdfplumber and Docling both return them verbatim, so the page reads as fine unless flagged."""
    counts = {}
    for element in elements:
        if element["kind"] in {"cell", "value"}:
            continue        # already counted in their table or line
        found = len(CID_CODE.findall(element.get("text") or ""))
        if found:
            counts[element["page"]] = counts.get(element["page"], 0) + found
    return sorted(page for page, count in counts.items() if count >= CID_CODES_PER_PAGE)


def is_layout_table(rows, box, page):
    """pdfplumber also reports page frames and navigation strips as 'tables'.
    Reject ones without at least two rows and two columns of text, and ones whose
    box falls outside the page (e.g. spreads). Their text is still kept as lines."""
    filled = [[str(c or "").strip() for c in row] for row in rows]
    rows_with_text = [r for r in filled if any(r)]
    columns_with_text = {i for r in filled for i, c in enumerate(r) if c}
    if len(rows_with_text) < 2 or len(columns_with_text) < 2:
        return True
    shifted = (box[0]-page.get("origin_x", 0), box[1]-page.get("origin_y", 0), box[2]-page.get("origin_x", 0), box[3]-page.get("origin_y", 0))
    return normalize_box(shifted, page["width"], page["height"]) is None


def native_extract(path, run_id, observation=None):
    pages, elements = [], []

    def add(page, kind, text, box, *, coverable=True, **extra):
        element = {
            "id": f"{run_id}:e{len(elements)+1}", "run_id": run_id,
            "page": page["page"], "kind": kind, "text": text,
            "coverable": coverable, "bbox": normalize_box((box[0]-page.get("origin_x",0),box[1]-page.get("origin_y",0),box[2]-page.get("origin_x",0),box[3]-page.get("origin_y",0)), page["width"], page["height"]) if box else None,
            "coordinate_system": "normalized_top_left_display", "original_geometry": list(box) if box else None,
            "granularity": "value" if kind == "value" else "cell" if kind == "cell" else "table" if kind == "table" else "paragraph",
            "source": "pdfplumber", "context_ids": [], **extra,
        }
        elements.append(element)
        return element

    with pdfplumber.open(path) as pdf:
        for index, page in enumerate(pdf.pages, 1):
            crop = page.cropbox or page.bbox
            # PDF.js displays the CropBox. Native text coordinates are absolute
            # in pdfplumber's rotated page space, so retain and subtract its origin.
            crop = (max(page.bbox[0],crop[0]),max(page.bbox[1],crop[1]),min(page.bbox[2],crop[2]),min(page.bbox[3],crop[3]))
            if crop != page.bbox:
                page = page.crop(crop)
            meta = {"page": index, "printed_page": None, "width": float(crop[2]-crop[0]), "height": float(crop[3]-crop[1]), "origin_x": crop[0], "origin_y": crop[1], "crop_bbox": list(crop), "rotation": page.rotation or 0, "status": "successful", "reason": None}
            pages.append(meta)
            try:
                words = page.extract_words()
                lines = page.extract_text_lines(return_chars=False)
                if words and BLANK_PAGE.fullmatch(" ".join(w["text"] for w in words)):
                    meta.update(status="blank", reason="Intentionally blank page.")
                elif not words:
                    meta.update(status="unsupported" if page.images else "blank", reason="No native text; OCR is deferred." if page.images else "Blank page; no native text or images.")
                elif page.images:
                    meta.update(status="partial", reason="Images present; embedded image text is not reviewed by the digital-PDF pipeline.")
                for line in lines:
                    text = line["text"]
                    heading = len(text) < 150 and (re.match(r"^(?:note\s+)?\d{1,3}[.\s]+[A-Z]", text, re.I) or text.isupper())
                    add(meta, "heading" if heading else "paragraph", text, (line["x0"], line["top"], line["x1"], line["bottom"]))
                skipped_tables = 0
                table_index = -1
                for table in page.find_tables():
                    extracted = table.extract()
                    if is_layout_table(extracted, table.bbox, meta):
                        skipped_tables += 1
                        continue
                    table_index += 1
                    table_element = add(meta, "table", "\n".join(" | ".join(str(c or "") for c in row) for row in extracted), table.bbox, rows=extracted, table_index=table_index)
                    cells = []
                    for row_number, row in enumerate(table.rows):
                        for column, box in enumerate(row.cells):
                            if box is None:
                                continue
                            text = str(extracted[row_number][column] or "")
                            cell = add(meta, "cell", text, box, coverable=False, parent_id=table_element["id"], row=row_number, column=column)
                            cells.append(cell)
                    for cell in cells:
                        cell["context_ids"] = [c["id"] for c in cells if c["row"] == 0 or c["column"] == 0 or c["row"] == cell["row"]]
                for word in words:
                    if re.search(r"\d", word["text"]):
                        value = add(meta, "value", word["text"], (word["x0"], word["top"], word["x1"], word["bottom"]), coverable=False)
                        if not value["bbox"]:
                            flag_page(meta, "partial", "A native value has invalid geometry.")
                            continue
                        containing = [e for e in elements if e["page"] == index and e["kind"] == "cell" and e["bbox"] and e["bbox"][0] <= value["bbox"][0]+.003 and e["bbox"][2] >= value["bbox"][2]-.003 and e["bbox"][1] <= value["bbox"][1]+.003 and e["bbox"][3] >= value["bbox"][3]-.003]
                        if containing:
                            value["parent_id"] = containing[0]["id"]
                            value["context_ids"] = [containing[0]["id"], *containing[0]["context_ids"]]
                page.close()
            except Exception as error:
                skipped_tables = 0
                meta.update(status="failed", reason=safe_error(error))
            if observation:
                found = [e for e in elements if e["page"] == index]
                text_lines = [e["text"] for e in found if e["kind"] in ("heading", "paragraph")]
                counts = {kind: sum(1 for e in found if e["kind"] == kind) for kind in ("heading", "paragraph", "table", "cell", "value")}
                content = {
                    "counts": counts,
                    "headings": [e["text"][:120] for e in found if e["kind"] == "heading"][:5],
                    "text_preview": [line[:160] for line in text_lines[:8]],
                    "more_lines": max(0, len(text_lines) - 8),
                    "tables": [{"rows": len(e.get("rows") or []), "columns": max((len(r) for r in e.get("rows") or []), default=0)} for e in found if e["kind"] == "table"],
                    "skipped_layout_tables": skipped_tables,
                }
                observation.step("native_page_processed", {**meta, "content": content})
    return pages, elements


def docling_extract(path, pages, run_id, settings, observation):
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    options = PdfPipelineOptions(do_ocr=False, do_table_structure=True, document_timeout=settings.bursa_docling_timeout_seconds)
    if settings.bursa_docling_artifacts_path:
        options.artifacts_path = settings.bursa_docling_artifacts_path
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    result = converter.convert(path, raises_on_error=False, progress_callback=lambda event: observation.step("docling_progress", event.model_dump(mode="json")))
    raw = result.document.export_to_dict()
    status = str(result.status).lower().split('.')[-1]
    errors = [safe_error(getattr(e, "error_message", e)) for e in (getattr(result, "errors", None) or [])]
    observation.step("docling_conversion", {"status": str(result.status), "page_count": len(result.document.pages), "errors": errors[:20]})
    if status not in {"success", "partial_success"}:
        raise ValueError(f"Docling conversion status: {result.status}")
    output = []
    # traverse_pictures: Docling sometimes treats a whole designed page as one
    # picture and nests the page's real text inside it. Without this, that text is lost.
    for item, _ in result.document.iterate_items(traverse_pictures=True):
        label = str(item.label).lower().split('.')[-1]
        if label in {"picture", "page_header", "page_footer"}:
            # Preserve text headers/footers too: they can include units, dates and
            # genuine disclosures, so only pictures are excluded from text items.
            if label == "picture":
                continue
        text = getattr(item, "text", "")
        is_table = hasattr(item, "data") and hasattr(item.data, "table_cells")
        if is_table:
            text = item.export_to_markdown(doc=result.document)
        if not text or not item.prov:
            continue
        regions = []
        for provenance in item.prov:
            page_no = provenance.page_no
            if not 1 <= page_no <= len(pages):
                continue
            page = pages[page_no-1]
            size = result.document.pages[page_no].size
            box = provenance.bbox.to_top_left_origin(size.height)
            normalized = normalize_box((box.l, box.t, box.r, box.b), size.width, size.height)
            regions.append({"page": page_no, "bbox": normalized, "original": provenance.bbox.model_dump(mode="json")})
        if not regions:
            continue
        element = {"id": f"{run_id}:d{len(output)+1}", "run_id": run_id,
                   "page": regions[0]["page"], "kind": "table" if is_table else "heading" if "header" in label or label == "title" else "paragraph",
                   "text": text, "coverable": True, "bbox": regions[0]["bbox"], "regions": regions,
                   "coordinate_system": "normalized_top_left_display", "original_geometry": regions[0]["original"],
                   "granularity": "table" if is_table else "paragraph", "source": "docling", "context_ids": []}
        if is_table:
            element["cells"] = [c.model_dump(mode="json") for c in item.data.table_cells]
        output.append(element)
        if is_table and len(regions) == 1:
            # Cell boxes have no independent page ID. Only assign a precise
            # page when the table has a single source region; otherwise retain
            # the coarser multi-page table provenance rather than guessing.
            cells = []
            size = result.document.pages[regions[0]["page"]].size
            for cell_index, cell in enumerate(item.data.table_cells):
                box = cell.bbox.to_top_left_origin(size.height) if cell.bbox else None
                normalized = normalize_box((box.l,box.t,box.r,box.b),size.width,size.height) if box else None
                cells.append({"id": f"{element['id']}:c{cell_index}", "run_id": run_id,
                    "page": element["page"], "kind": "cell", "text": cell.text, "coverable": False,
                    "bbox": normalized, "original_geometry": cell.bbox.model_dump(mode="json") if cell.bbox else None,
                    "coordinate_system": "normalized_top_left_display", "granularity": "cell", "source": "docling",
                    "parent_id": element["id"], "row": cell.start_row_offset_idx, "column": cell.start_col_offset_idx,
                    "context_ids": []})
            for cell in cells:
                cell["context_ids"] = [c["id"] for c in cells if c["row"] == 0 or c["column"] == 0 or c["row"] == cell["row"]]
            output.extend(cells)
    return raw, output, status


def extraction_config(settings):
    """Everything that changes extraction output. A change here makes earlier runs outdated."""
    return {"backend": settings.bursa_extraction_backend, "ocr": False, "tables": True,
              "adapter_version": "m2-v2", "docling": importlib.metadata.version("docling"), "docling_models": importlib.metadata.version("docling-ibm-models"), "pdfplumber": importlib.metadata.version("pdfplumber"), "artifacts_path": str(settings.bursa_docling_artifacts_path.resolve()) if settings.bursa_docling_artifacts_path else "automatic", "docling_timeout_seconds": settings.bursa_docling_timeout_seconds, "native_table_filter": "v1", "docling_traverse_pictures": True, "blank_page_text": "v1", "undecodable_text": "v1"}


def config_fingerprint(document_sha256, config):
    return hashlib.sha256((document_sha256+json.dumps(config, sort_keys=True)).encode()).hexdigest()


def extraction_status(store, settings, assessment_id):
    """What the UI needs to guide the user: is the current extraction outdated,
    and how far along is an extraction that is running now?"""
    record = store.get(assessment_id)
    with store.connect() as db:
        run = db.execute("SELECT fingerprint FROM extraction_runs WHERE id=?", (record["latest_extraction_id"],)).fetchone() if record["latest_extraction_id"] else None
        trace = db.execute("SELECT id FROM traces WHERE assessment_id=? AND name='extract_document' AND status='running' ORDER BY started_at DESC LIMIT 1", (assessment_id,)).fetchone() if record["status"] == "running" else None
        progress = None
        if trace:
            native_done = db.execute("SELECT count(*) FROM trace_steps WHERE trace_id=? AND name='native_page_processed'", (trace[0],)).fetchone()[0]
            total = db.execute("SELECT data FROM trace_steps WHERE trace_id=? AND name='native_text_and_geometry'", (trace[0],)).fetchone()
            docling = db.execute("SELECT data FROM trace_steps WHERE trace_id=? AND name='docling_progress' ORDER BY id DESC LIMIT 1", (trace[0],)).fetchone()
            if total is None:
                progress = {"phase": "Reading the text layer", "step": 1, "steps": 2, "done": native_done, "total": None}
            else:
                pages = json.loads(total[0])["pages"]
                data = json.loads(docling[0]) if docling else {}
                progress = {"phase": "Analysing page layout, paragraphs and tables", "step": 2, "steps": 2,
                            "done": data.get("completed_pages", 0), "total": data.get("total_pages") or pages}
    current = config_fingerprint(record["sha256"], extraction_config(settings))
    return {"has_extraction": run is not None, "outdated": bool(run and run[0] != current), "progress": progress}


def extract(store, settings, assessment_id, *, force=False):
    repository = store.evidence
    record = store.get(assessment_id)
    config = extraction_config(settings)
    fingerprint = config_fingerprint(record["sha256"], config)
    with span(repository, assessment_id, "extract_document", {"document_sha256": record["sha256"], "document_version": record["document_version"], "config": config, "force": force}, "extraction") as observation:
        if not force:
            with store.connect() as db:
                existing = db.execute("SELECT id FROM extraction_runs WHERE assessment_id=? AND fingerprint=? AND status IN ('completed','partial') ORDER BY created_at DESC LIMIT 1", (assessment_id, fingerprint)).fetchone()
            if existing:
                store.update(assessment_id, latest_extraction_id=existing[0])
                observation.step("reuse_existing_extraction", {"run_id": existing[0]})
                observation.finish({"run_id": existing[0], "reused": True})
                return existing[0]
        run_id = str(uuid.uuid4())
        with store.connect() as db:
            db.execute("INSERT INTO extraction_runs(id,assessment_id,fingerprint,status,backend,config,created_at) VALUES(?,?,?,'running',?,?,?)", (run_id, assessment_id, fingerprint, config["backend"], json.dumps(config), now()))
        try:
            path = store.documents / assessment_id / "original.pdf"
            if hashlib.sha256(path.read_bytes()).hexdigest() != record["sha256"]:
                raise ValueError("Original PDF integrity check failed")
            pages, native = native_extract(path, run_id, observation)
            observation.step("native_text_and_geometry", {"pages": len(pages), "elements": len(native)})
            warnings = []
            raw = {"backend": "pdfplumber", "pages": pages, "elements": native}
            elements = native
            if config["backend"] == "docling":
                try:
                    docling_raw, structured, docling_status = docling_extract(path, pages, run_id, settings, observation)
                    raw = {"docling": docling_raw, "native": raw}
                    # Keep the native observations too. They provide fine source
                    # geometry and prevent parser omissions from disappearing.
                    elements = [*structured, *native]
                    for value in native:
                        if value["kind"] != "value" or not value.get("bbox") or value.get("parent_id"):
                            continue
                        b = value["bbox"]
                        candidates = [c for c in structured if c["kind"] == "cell" and c["page"] == value["page"] and c.get("bbox") and c["bbox"][0] <= b[0]+.003 and c["bbox"][1] <= b[1]+.003 and c["bbox"][2] >= b[2]-.003 and c["bbox"][3] >= b[3]-.003]
                        if candidates:
                            value.update(parent_id=candidates[0]["id"], context_ids=[candidates[0]["id"],*candidates[0]["context_ids"]])
                    observed_pages = {r["page"] for e in structured for r in e.get("regions", [])}
                    missing = [p["page"] for p in pages if p["status"] not in {"blank", "unsupported", "failed"} and p["page"] not in observed_pages]
                    stopped = docling_status == "partial_success"
                    reason = ("Docling did not finish this page (conversion was partial, e.g. the time limit was reached); only native text lines are available."
                              if stopped else "Native text exists but Docling produced no structured content for this page.")
                    for number in missing:
                        flag_page(pages[number-1], "partial", reason)
                    if stopped:
                        warnings.append(f"Docling returned a partial result (time limit {settings.bursa_docling_timeout_seconds:g} s). "
                                        f"No structured content for {len(missing)} page(s): {page_ranges(missing) or 'none'}.")
                    elif missing:
                        warnings.append(f"Docling produced no structured content for {len(missing)} page(s): {page_ranges(missing)}.")
                except Exception as error:
                    warnings.append("Docling failed; retained native fallback: " + safe_error(error))
                    observation.step("docling_fallback", {"error": safe_error(error), "backend": "pdfplumber"})
                    for page in pages:
                        if page["status"] == "successful":
                            flag_page(page, "partial", "Docling unavailable; native fallback requires review.")
            for element in elements:
                element.update(document_sha256=record["sha256"], document_version=record["document_version"])
                if element.get("coverable") and not element.get("bbox"):
                    flag_page(pages[element["page"]-1], "partial", "An extracted element has missing geometry.")
            garbled = undecodable_pages(elements)
            for number in garbled:
                flag_page(pages[number-1], "partial", "Some text could not be decoded: the PDF font has no character map, so it reads as (cid:N) codes. Read this page in the PDF.")
            if garbled:
                warnings.append(f"Text could not be decoded on {len(garbled)} page(s): {page_ranges(garbled)}.")
            artifact_id = repository.artifact(assessment_id, "raw_extraction", raw)
            status = "partial" if any(p["status"] not in {"successful", "blank"} for p in pages) else "completed"
            with store.connect() as db:
                for page in pages:
                    db.execute("INSERT INTO pages VALUES(?,?,?)", (run_id, page["page"], json.dumps(page)))
                repository.insert_elements(db, assessment_id, run_id, elements)
                db.execute("UPDATE extraction_runs SET status=?,artifact_id=?,warnings=?,finished_at=? WHERE id=?", (status, artifact_id, json.dumps(warnings), now(), run_id))
                db.execute("UPDATE assessments SET latest_extraction_id=?,latest_coverage_id=NULL,result=NULL,updated_at=? WHERE id=?", (run_id, now(), assessment_id))
            observation.step("persist_versioned_evidence", {"run_id": run_id, "raw_artifact_id": artifact_id, "elements": len(elements)})
            observation.finish({"run_id": run_id, "status": status, "page_count": len(pages), "element_count": len(elements), "artifact_id": artifact_id, "warnings": warnings})
            return run_id
        except Exception as error:
            with store.connect() as db:
                db.execute("UPDATE extraction_runs SET status='failed',warnings=?,finished_at=? WHERE id=?", (json.dumps([safe_error(error)]), now(), run_id))
            raise


def page_ranges(numbers):
    """[1,2,3,7,9,10] -> '1-3, 7, 9-10'."""
    numbers = sorted(set(numbers))
    groups, start = [], None
    for i, n in enumerate(numbers):
        if start is None:
            start = n
        if i == len(numbers) - 1 or numbers[i+1] != n + 1:
            groups.append(f"{start}-{n}" if n != start else str(n))
            start = None
    return ", ".join(groups)


def readable_text(store, assessment_id, run_id=None):
    """The extraction as plain Markdown, page by page, in reading order.
    Uses Docling's paragraphs, headings and tables where Docling covered the page;
    otherwise falls back to pdfplumber's text lines and says so."""
    extraction = store.evidence.extraction(assessment_id, run_id)
    if not extraction:
        return None
    by_page = {}
    for element in store.evidence.elements(extraction["id"]):
        by_page.setdefault(element["page"], []).append(element)
    lines = [f"# Extracted text — run {extraction['id']}",
             f"Backend: {extraction['backend']} · status: {extraction['status']} · {len(extraction['pages'])} pages"]
    lines += [f"> Warning: {w}" for w in extraction["warnings"]]
    for page in extraction["pages"]:
        found = by_page.get(page["page"], [])
        structured = [e for e in found if e.get("source") == "docling" and e["kind"] in {"heading", "paragraph", "table"}]
        lines.append(f"\n\n---\n## Page {page['page']}")
        if page.get("reason"):
            lines.append(f"_{page['status']}: {page['reason']}_")
        if structured:
            for e in structured:
                lines.append(f"\n### {e['text']}" if e["kind"] == "heading" else f"\n{e['text']}")
            continue
        native = [e for e in found if e.get("source") == "pdfplumber" and e["kind"] in {"heading", "paragraph"}]
        if native:
            if extraction["backend"] == "docling":
                lines.append("_Docling content is not available for this page: these are raw text lines, and lines from side-by-side columns may be joined._")
            lines.append("")
            lines += [e["text"] for e in native]
        else:
            lines.append("_No text extracted._")
    return "\n".join(lines) + "\n"
