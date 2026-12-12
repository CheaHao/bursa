import json
import os
import subprocess
import sys
import time
from dataclasses import replace

import httpx
import pytest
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
        return httpx.Response(200,json={"id":"msg_test","type":"message","role":"assistant","model":"claude-haiku-5-5","content":[{"type":"tool_use","id":"tool_test","name":"record_coverage","input":output}],"stop_reason":"tool_use","stop_sequence":None,"usage":{"input_tokens":1000,"output_tokens":500}})
    real_client = anthropic.Anthropic
    monkeypatch.setattr(anthropic,"Anthropic",lambda **kwargs: real_client(**kwargs,http_client=httpx.Client(transport=httpx.MockTransport(respond))))
    run_coverage(store,settings,assessment_id,run_id)
    assert requests[0][0].endswith("count_tokens")
    assert requests[1][1]["tools"][0]["strict"] is True
    assert '"maxLength":' not in json.dumps(requests[1][1]["tools"][0]["input_schema"])
    trace = next(t for t in store.evidence.traces(assessment_id) if t["category"]=="model")
    assert trace["metadata"]["input_tokens"] == 1000
    assert trace["metadata"]["estimated_usd"] > 0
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
