import json
import os
import subprocess
import sys
import time
from dataclasses import replace

import httpx
import pytest
from bursa import investigation
from fastapi.testclient import TestClient

from bursa.app import create_app
from bursa.coverage import HaikuReviewer, ModelNotConfigured, coverage_summary, run_coverage
from bursa.extraction import extract
from bursa.settings import Settings
from pdf_fixtures import financial_pdf
from test_evidence import Reviewer, setup_report


def wait(client, assessment_id, status):
    for _ in range(500):
        record = client.get(f"/assessments/{assessment_id}").json()
        if record["status"] == status and client.app.state.runtime.active_id is None:
            return record
        if record["status"] == "failed":
            pytest.fail(record["error"])
        time.sleep(.02)
    pytest.fail(f"Did not reach {status}: {record}")


def test_blocked_graph_resumes_with_extraction_cache_and_all_node_io(tmp_path, monkeypatch):
    settings = Settings(bursa_data_dir=tmp_path,bursa_extraction_backend="native",anthropic_api_key="",_env_file=None)
    with TestClient(create_app(settings)) as client:
        record = client.post("/assessments",data={"issuer":"Runtime fixture","fiscal_year_end":"2026-12-31"},files={"file":("report.pdf",financial_pdf())}).json()
        assessment_id = record["id"]
        client.post(f"/assessments/{assessment_id}/run")
        blocked = wait(client,assessment_id,"needs_configuration")
        run_id = blocked["latest_extraction_id"]
        assert run_id
        traces = client.get(f"/assessments/{assessment_id}/traces").json()
        assert any(t["name"] == "map_and_review_coverage" and t["status"] == "blocked" for t in traces)
    # No real inference: replace only the model call, then resume the persisted
    # failed graph node in a completely new application.
    reviewer = Reviewer()
    monkeypatch.setattr(HaikuReviewer,"review",lambda self,units: reviewer.review(units))
    monkeypatch.setattr(investigation.HaikuInvestigator,"turn",lambda self,content: [{"name":"finish","input":{"outcome":"ready_for_review","summary":"Fixture has no further income to check."}}])
    with TestClient(create_app(settings)) as client:
        assert client.post(f"/assessments/{assessment_id}/run").status_code == 202
        paused = wait(client,assessment_id,"ready_for_review")
        assert paused["latest_extraction_id"] == run_id
        assert client.get(f"/assessments/{assessment_id}/coverage").json()["complete_first_pass"]
        client.post(f"/assessments/{assessment_id}/review",json={"request_id":"review","review_round":1,"decision":"accept","note":"Checked evidence"})
        wait(client,assessment_id,"completed")
        traces = client.get(f"/assessments/{assessment_id}/traces").json()
        for name in ("ingest_report","prepare_evidence","map_and_review_coverage","investigate_income","human_review","calculate_and_report"):
            rows = [t for t in traces if t["name"]==name]
            assert rows
            for row in rows:
                detail = client.get(f"/assessments/{assessment_id}/traces/{row['id']}").json()
                assert detail["input"] is not None and detail["output"] is not None and detail["steps"]
        assert any(t["parent_id"] for t in traces)
        review_trace=next(t for t in traces if t["name"]=='human_review' and t['status']=='completed')
        review_detail=client.get(f"/assessments/{assessment_id}/traces/{review_trace['id']}").json()
        resume_step=next(step for step in review_detail['steps'] if step['name']=='review_resume_input_validated')
        review_artifact=client.get(f"/assessments/{assessment_id}/artifacts/{resume_step['data']['input_artifact_id']}").json()
        assert review_artifact['content']['note']=='Checked evidence'
        old = client.get(f"/assessments/{assessment_id}/evidence").json()[0]
        client.post(f"/assessments/{assessment_id}/extractions")
        refreshed = wait(client,assessment_id,"interrupted")
        assert refreshed["latest_extraction_id"] != run_id
        assert refreshed["latest_coverage_id"] is None and refreshed["result"] is None
        assert client.get(f"/assessments/{assessment_id}/evidence/{old['id']}").status_code == 200
        client.post(f"/assessments/{assessment_id}/run")
        next_review = wait(client,assessment_id,"ready_for_review")
        assert next_review["review_round"] == 2


def test_completed_batches_survive_later_failure(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path,bursa_coverage_batch_chars=1600)
    run_id = extract(store,settings,assessment_id)
    class FailSecond(Reviewer):
        def review(self,units):
            if len(self.calls)==1:
                raise RuntimeError("Simulated second-batch failure")
            return super().review(units)
    first = FailSecond()
    with pytest.raises(RuntimeError):
        run_coverage(store,settings,assessment_id,run_id,first)
    summary = coverage_summary(store,assessment_id)
    assert summary["batches"][0]["status"] == "completed"
    good = Reviewer()
    run_coverage(store,settings,assessment_id,run_id,good)
    assert coverage_summary(store,assessment_id)["complete_first_pass"]
    assert good.calls[0][0]["unit_id"] != first.calls[0][0]["unit_id"]


def test_real_anthropic_sdk_contract_without_network_and_no_secrets_in_artifacts(tmp_path,monkeypatch):
    import anthropic
    store, settings, assessment_id = setup_report(tmp_path)
    settings.anthropic_api_key = "test-secret-not-to-persist"
    run_id = extract(store,settings,assessment_id)
    requests = []
    def respond(request):
        payload = json.loads(request.content)
        requests.append((request.url.path,payload))
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200,json={"input_tokens":1000})
        units = json.loads(payload["messages"][0]["content"])["units"]
        output = Reviewer().review(units).model_dump()
        # The gateway adds its cost for the call (x-litellm-response-cost); the app records it as it is.
        return httpx.Response(200,headers={"x-litellm-response-cost":"0.00035"},json={"id":"msg_test","type":"message","role":"assistant","model":"claude-haiku-5-5","content":[{"type":"tool_use","id":"tool_test","name":"record_coverage","input":output}],"stop_reason":"tool_use","stop_sequence":None,"usage":{"input_tokens":1000,"output_tokens":500}})
    real_client = anthropic.Anthropic
    monkeypatch.setattr(anthropic,"Anthropic",lambda **kwargs: real_client(**kwargs,http_client=httpx.Client(transport=httpx.MockTransport(respond))))
    run_coverage(store,settings,assessment_id,run_id)
    assert requests[0][0].endswith("count_tokens")
    assert requests[1][1]["tools"][0]["strict"] is True
    assert '"maxLength":' not in json.dumps(requests[1][1]["tools"][0]["input_schema"])
    trace = next(t for t in store.evidence.traces(assessment_id) if t["category"]=="model")
    assert trace["metadata"]["input_tokens"] == 1000
    assert trace["metadata"]["estimated_usd"] == 0.00035
    assert "test-secret-not-to-persist" not in ''.join(p.read_text(encoding='utf-8') for p in store.evidence.artifacts.rglob('*.json'))


def test_partial_page_coverage_cannot_claim_full_review(tmp_path):
    store,settings,assessment_id = setup_report(tmp_path,financial_pdf(image_page=True))
    run_id=extract(store,settings,assessment_id)
    run_coverage(store,settings,assessment_id,run_id,Reviewer())
    summary=coverage_summary(store,assessment_id)
    assert summary["page_gaps"] and not summary["complete_first_pass"]
    assert summary["run"]["status"]=="partial"


def test_hard_stop_leaves_an_explicit_interrupted_trace_output(tmp_path):
    store,settings,assessment_id=setup_report(tmp_path)
    script="""
import os
from pathlib import Path
from bursa.store import Store
from bursa.tracing import span
store=Store(Path(os.environ['TRACE_TEST_DIR']))
with span(store.evidence,os.environ['TRACE_TEST_ID'],'hard_stop',{'input':'preserved'},'node') as observation:
    observation.step('before_hard_stop',{'checkpoint':'not finished'})
    os._exit(0)
"""
    result=subprocess.run([sys.executable,'-c',script],env={**os.environ,'TRACE_TEST_DIR':str(tmp_path),'TRACE_TEST_ID':assessment_id},capture_output=True,text=True,timeout=20)
    assert result.returncode==0,result.stderr
    with TestClient(create_app(settings)) as client:
        row=next(t for t in client.get(f'/assessments/{assessment_id}/traces').json() if t['name']=='hard_stop')
        detail=client.get(f'/assessments/{assessment_id}/traces/{row["id"]}').json()
        assert detail['status']=='interrupted'
        assert detail['input']['input']=='preserved'
        assert detail['steps'][0]['name']=='before_hard_stop'
        assert detail['output']['status']=='interrupted'


def test_answer_split_over_two_tool_calls_is_merged_not_rejected(tmp_path, monkeypatch):
    import anthropic
    store, settings, assessment_id = setup_report(tmp_path)
    settings.anthropic_api_key = "test-key"
    run_id = extract(store, settings, assessment_id)
    requests = []
    def respond(request):
        payload = json.loads(request.content)
        requests.append(payload)
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 1000})
        units = json.loads(payload["messages"][0]["content"])["units"]
        output = Reviewer().review(units).model_dump()
        half = len(output["items"]) // 2
        calls = [{"items": output["items"][:half], "sections": output["sections"]},   # first part of the answer
                 {"items": output["items"][half:], "sections": []},                   # the rest
                 {"items": [], "sections": []}]                                       # a stray empty call
        content = [{"type": "tool_use", "id": f"tool_{i}", "name": "record_coverage", "input": c} for i, c in enumerate(calls)]
        return httpx.Response(200, json={"id": "msg_test", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": content, "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 500}})
    real_client = anthropic.Anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kwargs: real_client(**kwargs, http_client=httpx.Client(transport=httpx.MockTransport(respond))))
    run_coverage(store, settings, assessment_id, run_id)
    assert requests[1]["tool_choice"]["disable_parallel_tool_use"] is True
    assert coverage_summary(store, assessment_id)["run"]["status"] in {"completed", "partial"}
    assert not coverage_summary(store, assessment_id)["pending_evidence_ids"]
    trace = next(t for t in store.evidence.traces(assessment_id) if t["name"] == "haiku_coverage_batch")
    assert any(s["name"] == "merged_tool_calls" for s in store.evidence.trace(assessment_id, trace["id"])["steps"])


def test_answer_cut_off_at_output_limit_splits_batch_until_it_fits(tmp_path):
    from bursa.coverage import OutputTooLong
    store, settings, assessment_id = setup_report(tmp_path)
    run_id = extract(store, settings, assessment_id)

    class ShortOutput(Reviewer):
        def review(self, units):
            if len(units) > 2:
                self.calls.append(units)
                raise OutputTooLong("cut off")
            return super().review(units)

    reviewer = ShortOutput()
    run_coverage(store, settings, assessment_id, run_id, reviewer)
    summary = coverage_summary(store, assessment_id)
    assert summary["batches"] and all(b["status"] == "completed" for b in summary["batches"])
    assert not summary["pending_evidence_ids"]
    assert max(len(c) for c in reviewer.calls if len(c) <= 2) <= 2


def test_coverage_scope_skips_docling_duplicates_and_repeated_headers():
    from bursa.coverage import coverage_scope
    def el(i, page, source, text, kind="paragraph", at=(0.5, 0.5), **extra):
        x, y = at
        return {"id": i, "page": page, "source": source, "text": text, "kind": kind, "bbox": [x - .05, y - .01, x + .05, y + .01], **extra}
    elements = [
        el("d1", 1, "docling", "Revenue from the sale of beer and stout grew by 5% to RM2.8 billion."),
        el("n1", 1, "pdfplumber", "Revenue from the sale of beer"),                        # Docling has it
        el("n2", 1, "pdfplumber", "Rental income from the Petaling Jaya warehouse"),       # Docling missed it
        el("n3", 2, "pdfplumber", "Revenue on a page Docling did not cover"),              # no Docling on page 2
        *[el(f"h{p}", p, "pdfplumber", f"ESG Review {p}", at=(.95, .1)) for p in range(3, 8)],   # sidebar, same place on 5 pages
        *[el(f"r{p}", p, "docling", "Revenue") for p in range(3, 6)],                     # only 3 pages: kept
        *[el(f"m{p}", p, "docling", f"RM{p}.1 billion", at=(.2, .2)) for p in range(3, 9)],      # figures: never furniture
        *[el(f"t{p}", p, "docling", "Total Revenue", at=(.1 * p - .2, .3)) for p in range(3, 9)],  # chart label in different places
        *[{"id": f"x{p}", "page": p, "source": "docling", "text": "Our Business", "kind": "paragraph"} for p in range(3, 9)],  # no position: kept
    ]
    in_scope, excluded = coverage_scope(elements)
    kept = {e["id"] for e in in_scope}
    assert excluded["n1"][0] == "excluded_duplicate"
    assert {"d1", "n2", "n3", "r3", "r4", "r5"} <= kept
    assert all(excluded[f"h{p}"][0] == "excluded_furniture" for p in range(3, 8))
    assert all(f"m{p}" in kept and f"t{p}" in kept and f"x{p}" in kept for p in range(3, 9))


def test_excluded_elements_count_as_accounted_for_and_context_is_a_tier(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path, financial_pdf(page_count=6))
    run_id = extract(store, settings, assessment_id)

    class ContextReviewer(Reviewer):
        def review(self, units):
            out = super().review(units)
            for item in out.items[::2]:
                item.classification = "context"
            return out

    run_coverage(store, settings, assessment_id, run_id, ContextReviewer())
    summary = coverage_summary(store, assessment_id)
    classes = {i["classification"] for i in summary["items"]}
    assert "context" in classes and "excluded_furniture" in classes   # "Financial year 2026. Physical page N." repeats on 6 pages
    assert summary["excluded_elements"] > 0 and not summary["pending_evidence_ids"]
    assert summary["reviewed_elements"] + summary["excluded_elements"] == summary["total_elements"]


def test_answer_for_a_unit_outside_the_batch_is_discarded_not_fatal(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path)
    run_id = extract(store, settings, assessment_id)

    class Overeager(Reviewer):
        def review(self, units):
            out = super().review(units)
            extra = out.items[0].model_copy(update={"unit_id": units[-1]["evidence_id"] + "#part99"})
            out.items.append(extra)
            return out

    run_coverage(store, settings, assessment_id, run_id, Overeager())
    summary = coverage_summary(store, assessment_id)
    assert summary["batches"] and all(b["status"] == "completed" for b in summary["batches"])
    assert not summary["pending_evidence_ids"]
    with store.connect() as db:
        steps = db.execute("SELECT data FROM trace_steps WHERE name='ignored_unknown_units'").fetchall()
    assert steps and "#part99" in steps[0][0]


def _units(*sizes):
    """Units for elements e0, e1, ... where sizes[i] is the number of parts of element i."""
    from bursa.coverage import review_units
    elements = [{"id": f"e{i}", "text": ("row\n" * 30) * n, "kind": "table", "page": 1} for i, n in enumerate(sizes)]
    return review_units(elements, chunk_chars=120)


def test_packer_keeps_all_parts_of_an_element_in_one_batch():
    from bursa.coverage import pack_batches
    units = _units(1, 2, 3, 1, 2)
    one = len(json.dumps(units[0], ensure_ascii=False))
    for limit in (one * 2 + 10, one * 3 + 10, one * 4 + 10):
        batches = pack_batches(units, limit)
        assert [u for b in batches for u in b] == units          # nothing lost or reordered
        homes = {}
        for n, batch in enumerate(batches):
            for u in batch:
                homes.setdefault(u["evidence_id"], set()).add(n)
        fits = {e for e in homes if sum(len(json.dumps(u, ensure_ascii=False)) for u in units if u["evidence_id"] == e) <= limit}
        assert fits and all(len(homes[e]) == 1 for e in fits), homes


def test_element_larger_than_a_batch_gets_batches_of_its_own():
    from bursa.coverage import pack_batches
    units = _units(1, 5, 1)
    one = len(json.dumps(units[0], ensure_ascii=False))
    batches = pack_batches(units, one * 2 + 10)
    big = [b for b in batches if any(u["evidence_id"] == "e1" for u in b)]
    assert all({u["evidence_id"] for u in b} == {"e1"} for b in big)
    assert sum(len(b) for b in big) == 5


def test_halving_a_request_splits_at_an_element_boundary():
    from bursa.coverage import split_point
    units = _units(3, 3)
    assert split_point(units) == 3
    units = _units(2, 3, 1)       # middle (3) falls inside e1; nearest boundaries are 2 and 5
    assert units[split_point(units)]["part"] == 1
    assert split_point(_units(4)) == 2   # one element only: halve it
