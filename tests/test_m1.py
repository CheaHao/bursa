import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient

from bursa.app import create_app
from bursa.settings import Settings
from bursa.store import Store

PDF = b"%PDF-1.4\n% M1 mock fixture; content is intentionally not parsed\n%%EOF\n"


def settings(tmp_path):
    return Settings(bursa_data_dir=tmp_path, bursa_workflow_mode="mock", _env_file=None)


def upload(client, filename="report.pdf"):
    response = client.post("/assessments", files={"file": (filename, PDF, "application/pdf")}, data={
        "issuer": "Example Berhad", "fiscal_year_end": "2026-12-31", "currency": "MYR", "unit": "thousands",
    })
    assert response.status_code == 201, response.text
    return response.json()


def wait_for(client, assessment_id, status):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        record = client.get(f"/assessments/{assessment_id}").json()
        if record["status"] == "failed":
            pytest.fail(f"Workflow failed: {record}")
        if record["status"] == status and client.app.state.runtime.active_id is None:
            return record
        time.sleep(0.02)
    pytest.fail(f"Timed out waiting for {status}: {record}")


def review_payload(round_number=1, decision="accept", request_id="review-1"):
    return {"request_id": request_id, "review_round": round_number, "decision": decision, "note": "Mock reviewed"}


def test_upload_preserves_original_and_metadata_without_creating_evidence(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.get("/health").json()["model_calls_enabled"] is False
        record = upload(client, "../../report.pdf")
        assert record["filename"] == "report.pdf"
        assert record["sha256"] == hashlib.sha256(PDF).hexdigest()
        assert record["metadata"]["unit"] == "thousands"
        assert record["thread_id"] == record["id"]
        assert client.get(f"/assessments/{record['id']}/document").content == PDF
        assert len(client.get("/assessments").json()) == 1
        with client.app.state.store.connect() as db:
            assert db.execute("SELECT count(*) FROM evidence_search").fetchone()[0] == 0


def test_restart_review_resume_and_idempotent_retries(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        assessment_id = upload(client)["id"]
        assert client.post(f"/assessments/{assessment_id}/run").status_code == 202
        paused = wait_for(client, assessment_id, "ready_for_review")
        assert paused["pending_review"]["review_round"] == 1
        assert client.post(f"/assessments/{assessment_id}/run").status_code == 409
        assert client.get(f"/assessments/{assessment_id}/review").json()["history"] == []
        original_events = client.get(f"/assessments/{assessment_id}/events").json()

    # New application, runtime, connections and compiled graph; only disk survives.
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.get(f"/assessments/{assessment_id}").json()["status"] == "ready_for_review"
        payload = review_payload()
        assert client.post(f"/assessments/{assessment_id}/review", json=payload).status_code == 202
        completed = wait_for(client, assessment_id, "completed")
        assert completed["thread_id"] == assessment_id
        assert completed["result"]["ratio"] is None
        assert completed["result"]["screening_result"] == "insufficient_evidence"
        assert client.post(f"/assessments/{assessment_id}/review", json=payload).status_code == 202
        history = client.get(f"/assessments/{assessment_id}/review").json()["history"]
        assert len(history) == 1 and history[0]["applied"] == 1
        assert client.post(f"/assessments/{assessment_id}/review", json={**payload, "decision": "investigate"}).status_code == 409
        final_events = client.get(f"/assessments/{assessment_id}/events").json()
        assert final_events[:len(original_events)] == original_events
        assert len({e["operation_key"] for e in final_events}) == len(final_events)
        assert client.post(f"/assessments/{assessment_id}/run").json()["status"] == "completed"
    assert (tmp_path / "application.sqlite3").exists()
    assert (tmp_path / "checkpoints.sqlite3").exists()


def test_return_to_investigation_and_stale_review_protection(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        assessment_id = upload(client)["id"]
        client.post(f"/assessments/{assessment_id}/run")
        wait_for(client, assessment_id, "ready_for_review")
        payload = review_payload(decision="investigate")
        assert client.post(f"/assessments/{assessment_id}/review", json=payload).status_code == 202
        record = wait_for(client, assessment_id, "ready_for_review")
        assert record["review_round"] == 2
        # Retrying the first decision must not consume the second interrupt.
        assert client.post(f"/assessments/{assessment_id}/review", json=payload).status_code == 202
        assert client.get(f"/assessments/{assessment_id}").json()["review_round"] == 2
        assert client.post(f"/assessments/{assessment_id}/review", json=review_payload(request_id="stale")).status_code == 409
        assert client.post(f"/assessments/{assessment_id}/review", json=review_payload(2, request_id="review-2")).status_code == 202
        wait_for(client, assessment_id, "completed")
        history = client.get(f"/assessments/{assessment_id}/review").json()["history"]
        assert [r["review_round"] for r in history] == [1, 2]
        events = client.get(f"/assessments/{assessment_id}/events").json()
        assert len([e for e in events if e["stage"] == "investigation_tools"]) == 2


def test_pending_review_submission_recovers_after_restart(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as client:
        assessment_id = upload(client)["id"]
        client.post(f"/assessments/{assessment_id}/run")
        wait_for(client, assessment_id, "ready_for_review")
        # Simulate a stop after durable submission but before graph resumption.
        client.app.state.store.reserve_review(assessment_id, review_payload())
        client.app.state.store.update(assessment_id, status="running")
    with TestClient(create_app(settings(tmp_path))) as client:
        assert client.get(f"/assessments/{assessment_id}").json()["status"] == "interrupted"
        assert client.post(f"/assessments/{assessment_id}/run").status_code == 202
        wait_for(client, assessment_id, "completed")
        assert len(client.get(f"/assessments/{assessment_id}/review").json()["history"]) == 1


def test_one_active_worker_and_no_review_before_pause(tmp_path, monkeypatch):
    with TestClient(create_app(settings(tmp_path))) as client:
        first = upload(client)["id"]
        second = upload(client)["id"]
        assert client.post(f"/assessments/{first}/review", json=review_payload()).status_code == 409
        runtime = client.app.state.runtime
        original = runtime._execute
        started, release = Event(), Event()

        def slow_run(assessment_id):
            started.set()
            release.wait(timeout=10)
            original(assessment_id)

        monkeypatch.setattr(runtime, "_execute", slow_run)
        try:
            assert client.post(f"/assessments/{first}/run").status_code == 202
            assert started.wait(timeout=2)
            assert client.post(f"/assessments/{second}/run").status_code == 409
            assert client.post(f"/assessments/{first}/run").status_code == 409
        finally:
            release.set()
        wait_for(client, first, "ready_for_review")


def test_rejected_uploads_and_unknown_assessments(tmp_path, monkeypatch):
    with TestClient(create_app(settings(tmp_path))) as client:
        data = {"issuer": "Example", "fiscal_year_end": "2026-12-31"}
        for body in (b"", b"not a PDF"):
            assert client.post("/assessments", data=data, files={"file": ("report.pdf", body)}).status_code == 400
        import bursa.app as app_module
        monkeypatch.setattr(app_module, "MAX_UPLOAD_BYTES", 10)
        assert client.post("/assessments", data=data, files={"file": ("report.pdf", PDF)}).status_code == 413
        assert client.post("/assessments", data={**data, "currency": "bad"}, files={"file": ("report.pdf", PDF)}).status_code == 422
        assert client.get("/assessments").json() == []
        assert list((tmp_path / "documents").iterdir()) == []
        assert client.get("/assessments/missing").status_code == 404
        assert client.post("/assessments/missing/run").status_code == 404


def test_persisted_review_across_two_python_processes(tmp_path):
    script = r'''
import json, os, time
from pathlib import Path
from fastapi.testclient import TestClient
from bursa.app import create_app
from bursa.settings import Settings
directory = Path(os.environ['M1_TEST_DIR'])
with TestClient(create_app(Settings(bursa_data_dir=directory, bursa_workflow_mode='mock', _env_file=None))) as client:
    if os.environ['M1_TEST_PHASE'] == 'pause':
        response = client.post('/assessments', data={'issuer':'Restart Test','fiscal_year_end':'2026-12-31'}, files={'file':('report.pdf',b'%PDF-1.4\n%%EOF')})
        response.raise_for_status()
        assessment_id = response.json()['id']
        client.post(f'/assessments/{assessment_id}/run').raise_for_status()
        target = 'ready_for_review'
    else:
        assessment_id = client.get('/assessments').json()[0]['id']
        assert client.get(f'/assessments/{assessment_id}').json()['status'] == 'ready_for_review'
        client.post(f'/assessments/{assessment_id}/review', json={'request_id':'process-review','review_round':1,'decision':'accept','note':'New process'}).raise_for_status()
        target = 'completed'
    for _ in range(300):
        record = client.get(f'/assessments/{assessment_id}').json()
        assert record['status'] != 'failed', record
        if record['status'] == target and client.app.state.runtime.active_id is None:
            print(json.dumps({'id':assessment_id,'status':record['status']}))
            break
        time.sleep(.02)
    else:
        raise AssertionError('Process did not reach target')
'''
    outputs = []
    for phase in ("pause", "resume"):
        result = subprocess.run([sys.executable, "-c", script], env={**os.environ, "M1_TEST_DIR": str(tmp_path), "M1_TEST_PHASE": phase}, capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stdout + result.stderr
        outputs.append(json.loads(result.stdout.strip()))
    assert outputs[0]["id"] == outputs[1]["id"]
    assert outputs[1]["status"] == "completed"
    assert len(Store(tmp_path).reviews(outputs[0]["id"])) == 1
