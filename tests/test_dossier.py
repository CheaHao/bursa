"""M6: the run timeline, the exported dossier (JSON and printable HTML) and reproducing it from the file alone."""
import json

import pytest
from fastapi.testclient import TestClient

from bursa import dossier, investigation, verification
from bursa.app import create_app
from bursa.coverage import HaikuReviewer
from bursa.settings import Settings
from bursa.tracing import span
from pdf_fixtures import investigation_pdf
from test_evidence import Reviewer
from test_investigation import ScriptedInvestigator, SecondCheck, wait
from test_review import _pass_decisions

ISSUER = "Review <Fixture> & Co"


@pytest.fixture
def paused(tmp_path, monkeypatch):
    """The scripted report, run through the real graph up to the reviewer's decision."""
    settings = Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", anthropic_api_key="", _env_file=None)
    reviewer = Reviewer()
    monkeypatch.setattr(HaikuReviewer, "review", lambda self, units: reviewer.review(units))
    monkeypatch.setattr(investigation, "HaikuInvestigator", ScriptedInvestigator)
    monkeypatch.setattr(verification, "ModelVerifier", SecondCheck)
    with TestClient(create_app(settings)) as client:
        assessment_id = client.post("/assessments", data={"issuer": ISSUER, "fiscal_year_end": "2025-12-31"},
                                    files={"file": ("report.pdf", investigation_pdf())}).json()["id"]
        client.post(f"/assessments/{assessment_id}/run")
        wait(client, assessment_id, "ready_for_review")
        yield client, assessment_id, f"/assessments/{assessment_id}", tmp_path


def accept(client, base, assessment_id, revision):
    client.post(f"{base}/review", json={"request_id": f"accept-{revision}", "review_round": 1, "decision": "accept", "note": "", "ledger_revision": revision})
    return wait(client, assessment_id, "completed")


def test_dossier_itemises_the_result_and_reproduces_from_the_file_alone(paused):
    client, assessment_id, base, tmp_path = paused
    assert client.get(f"{base}/dossier").status_code == 404     # nothing frozen yet
    decided = client.post(f"{base}/ledger", json={"based_on_revision": 0, "decisions": _pass_decisions()}).json()
    accept(client, base, assessment_id, decided["revision"])

    exported = client.get(f"{base}/dossier", params={"download": True})
    assert exported.status_code == 200 and 'filename="Review--Fixture----Co-dossier-v1.json"' in exported.headers["content-disposition"]
    d = exported.json()
    assert (d["result"]["outcome"], d["result"]["ratio_percent"], d["result"]["ratio_exact"]) == ("Passes the business-income screen", "1.2762", "670000.000 / 52500000")
    assert d["calculation"]["version"] == 1 and d["calculation"]["is_latest"] and d["replay"]["matches"] and d["replay"]["model_calls"] == 0
    # Itemised numerator and group total income, each pointing at its evidence on the page it came from.
    assert [(i["fact_id"], i["policy_id"], i["share"], i["assessed"]) for i in d["numerator_items"]] == [
        ("F4", "SC-BI-RENT-CINEMA-TENANT", "0.4", "520000.000"), ("F5", "SC-BI-INTEREST", "1", "120000"), ("F6", "SC-BI-NONCOMPLIANT-INVESTMENT", "1", "30000")]
    for item in [*d["numerator_items"], *d["group_total_income"]["items"]]:
        cited = d["evidence"][item["value_evidence_id"]]
        assert cited["page"] == item["value_page"] and cited["text"]
    assert {c: v["status"] for c, v in d["group_total_income"]["components"].items()} == {"revenue": "mapped", "other_income": "mapped", "share_of_profit": "mapped"}
    # Policy version, applicability, decisions and their reasons, review rounds and coverage are all in the file.
    assert d["policies"]["policy_set"] == "sc-business-income-2026-12-11"
    cinema = next(p for p in d["policies"]["used"] if p["id"] == "SC-BI-RENT-CINEMA-TENANT")
    assert cinema["requires_review"] and cinema["applicability"]["status"] == "applies"
    assert len(d["review_history"]["ledger"]) == decided["revision"] and d["review_history"]["review_rounds"][0]["decision"] == "accept"
    assert any(h["subject"] == "treatment:F4" and h["rationale"].startswith("40% of rent") for h in d["review_history"]["ledger"])
    assert d["coverage"]["complete"] and d["extraction"]["page_count"] == 8 and d["investigation"]["sessions"][0]["status"] == "needs_evidence"
    assert d["unresolved"]["blocking"] == [] and "under-declaring" in d["unresolved"]["warnings"][0]

    # The same dossier exported twice has the same content hash; only its generation time differs.
    again = client.get(f"{base}/dossier").json()
    assert again["content_sha256"] == d["content_sha256"]

    # Reproduced from the file alone: no database, no model.
    checked = dossier.verify(d)
    assert checked["reproduced"] and checked["content_intact"] and checked["model_calls"] == 0 and checked["problems"] == []
    path = tmp_path / "dossier.json"
    path.write_text(json.dumps(d), encoding="utf-8")
    assert dossier.main(["verify", str(path)]) == 0
    # A changed input, or a changed headline, is caught.
    changed = json.loads(json.dumps(d))
    changed["snapshot"]["facts"][3]["reviewed"]["amount"] = "200"
    caught = dossier.verify(changed)
    assert not caught["reproduced"] and "The snapshot differs from the one that was frozen." in caught["problems"]
    edited = json.loads(json.dumps(d))
    edited["result"]["outcome"] = "Passes with flying colours"
    assert dossier.verify(edited)["reproduced"] and not dossier.verify(edited)["content_intact"]
    path.write_text(json.dumps(edited), encoding="utf-8")
    assert dossier.main(["verify", str(path)]) == 1

    # The printable page: fixed wording, escaped text, evidence and hashes.
    page = client.get(f"{base}/dossier.html")
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    html = page.text
    assert "Review &lt;Fixture&gt; &amp; Co" in html and "<Fixture>" not in html
    assert "Passes the business-income screen: 1.2762%" in html and "Business-income screen only. This is not an overall Shariah classification." in html
    assert d["calculation"]["result_sha256"] in html and "Identical result, no model calls" in html
    assert 'id="ev-' in html and "40% of rent is from cinema tenants" in html
    exports = [t for t in client.get(f"{base}/traces").json() if t["name"] == "export_dossier"]
    assert len(exports) == 3 and {t["category"] for t in exports} == {"report"}

    # A later version: the earlier dossier is still available and says a later one exists.
    later = client.post(f"{base}/ledger", json={"based_on_revision": decided["revision"], "decisions": [
        {"subject": "treatment:F6", "action": "correct", "rationale": "The shares turned out to be on the SC list.",
         "allocations": [{"policy_id": "SC-BI-PERMISSIBLE", "share": "1"}]}]}).json()
    client.post(f"{base}/calculate", json={"based_on_revision": later["revision"]})
    first = client.get(f"{base}/dossier", params={"version": 1}).json()
    assert first["calculation"]["version"] == 1 and not first["calculation"]["is_latest"] and first["result"]["ratio_percent"] == "1.2762"
    assert "A later calculation version exists" in client.get(f"{base}/dossier.html", params={"version": 1}).text
    assert client.get(f"{base}/dossier").json()["result"]["ratio_percent"] == "1.2190"     # (520 + 120) / 52,500
    assert client.get(f"{base}/dossier", params={"version": 9}).status_code == 404


def test_insufficient_evidence_is_explained_in_the_dossier(paused):
    client, assessment_id, base, _ = paused
    accept(client, base, assessment_id, 0)     # accepted with nothing decided
    d = client.get(f"{base}/dossier").json()
    assert d["result"]["screening_result"] == "insufficient_evidence" and d["result"]["ratio_percent"] is None
    assert d["result"]["explanation"][0].startswith("No result:") and {b["kind"] for b in d["unresolved"]["blocking"]} == {"fact"}
    html = client.get(f"{base}/dossier.html").text
    assert "Insufficient evidence" in html and "Blocks any result" in html and "Decide on F1" in html
    assert dossier.verify(d)["reproduced"]


def test_timeline_shows_stages_timings_usage_cost_refusals_and_errors(paused):
    client, assessment_id, base, _ = paused
    store = client.app.state.store
    first = client.get(f"{base}/timeline").json()
    assert first["totals"]["executions"] == 1
    run = first["executions"][0]
    assert run["status"] == "paused" and run["stages"] == ["ingest_report", "prepare_evidence", "map_and_review_coverage", "investigate_income", "human_review"]
    assert all(n["duration_ms"] is not None for n in run["nodes"] if n["status"] == "completed")
    assert run["tool_calls"] > 0 and first["totals"]["tool_calls"] == run["tool_calls"]

    # Model calls are summed with their tokens and estimated cost, by step and by run, with their model and prompt versions.
    def model_call(name, prompt, tokens_in, tokens_out, fail=False):
        with span(store.evidence, assessment_id, "workflow_execution", {}, "workflow"):
            with span(store.evidence, assessment_id, "investigate_income", {}, "node"):
                with span(store.evidence, assessment_id, name, {}, "model") as observation:
                    observation.finish({}, model="claude-haiku-5-5", prompt_version=prompt, input_tokens=tokens_in, output_tokens=tokens_out,
                                       estimated_usd=tokens_in * .10 / 1e6 + tokens_out * .50 / 1e6)
                    if fail:
                        raise RuntimeError("HTTP 529 overloaded")
    model_call("haiku_investigator_turn", "investigator-v14", 10_000, 1_000)
    with pytest.raises(RuntimeError):
        model_call("haiku_investigator_turn", "investigator-v14", 5_000, 0, fail=True)
    model_call("verifier_check", "verifier-v4", 2_000, 400)
    t = client.get(f"{base}/timeline").json()
    assert (t["totals"]["model_calls"], t["totals"]["model_calls_failed"], t["totals"]["input_tokens"], t["totals"]["output_tokens"]) == (3, 1, 17_000, 1_400)
    assert t["totals"]["estimated_usd"] == pytest.approx(0.0024)
    steps = {s["name"]: s for s in t["by_model_step"]}
    assert steps["haiku_investigator_turn"]["calls"] == 2 and steps["haiku_investigator_turn"]["prompt_versions"] == {"investigator-v14": 2}
    assert steps["verifier_check"]["label"] == "Second check"
    assert t["executions"][1]["versions"] == [{"step": "haiku_investigator_turn", "label": "Investigator turns", "model": "claude-haiku-5-5", "prompt_version": "investigator-v14", "calls": 1}]
    # The failure is reported once, where it started, not again for the node and run around it.
    assert [(e["name"], e["status"]) for e in t["errors"]] == [("haiku_investigator_turn", "failed")] and "529" in t["errors"][0]["error"]
    assert t["executions"][2]["status"] == "failed" and t["executions"][2]["error_count"] == 1

    # Refused tool calls are counted by tool; the latest round lists them with their reasons; the second check's verdicts are counted.
    assert t["validation"]["round"] == 1 and t["validation"]["second_check"]
    refused = sum(t["refused_by_tool"].values())
    assert refused == t["totals"]["tool_calls_refused"] == len(t["validation"]["refused_calls"])
    assert all(c["reason"] for c in t["validation"]["refused_calls"])

    # Records outside the workflow (uploads, ledger decisions) are listed apart from the runs.
    client.post(f"{base}/ledger", json={"based_on_revision": 0, "decisions": [{"subject": "fact:F1", "action": "accept", "rationale": ""}]})
    others = {r["name"] for r in client.get(f"{base}/timeline").json()["other_records"]}
    assert {"upload_report", "review_ledger_decision"} <= others
