"""M4: investigator tools, case state, limits and the scripted acceptance investigation."""
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from bursa import investigation, verification
from bursa.app import create_app
from bursa.coverage import HaikuReviewer, run_coverage
from bursa.extraction import extract
from bursa.investigation import HaikuInvestigator, agent_turn, execute, run_tools, start_session, summary
from bursa.settings import Settings
from pdf_fixtures import financial_pdf, investigation_pdf
from test_evidence import Reviewer, setup_report


def outputs(content, tool):
    """Tool outputs the model was shown in this turn, newest last."""
    return [json.loads(r["output"].removesuffix(" …[truncated]")) for r in content["recent_tool_results"] if r["tool"] == tool and r["status"] == "done"]


def element(output, text, kind=None, page=None):
    items = output.get("elements") or output.get("matches") or output.get("candidates") or []
    return next(e["id"] for e in items if e["text"] == text and (kind is None or e["kind"] == kind) and (page is None or e["page"] == page))


class ScriptedInvestigator:
    """Stands in for Haiku. Each turn reads the tool results it was given, like the model would,
    and chooses the next calls. It follows Note 28 from page 1 to page 7, finds that Note 28
    does not add up, reads the continuation page, resolves the difference, and stops because
    the cinema share of rent is not disclosed."""

    def __init__(self, settings, repository, assessment_id):
        self.contents = []

    def turn(self, content):
        self.contents.append(content)
        n = content["turn"]
        if n == 1:
            return [{"name": "search_evidence", "input": {"query": "other income", "limit": 10}}]
        if n == 2:
            return [{"name": "read_page", "input": {"page": 1}}, {"name": "find_note", "input": {"note_number": "28"}}]
        if n == 3:
            page1, note = outputs(content, "read_page")[-1], outputs(content, "find_note")[-1]
            ScriptedInvestigator.ids = ids = {
                "ref": element(page1, "Other income is analysed in Note 28."),
                "note28": element(note, "28. Other income"),
                "units": element(page1, "Group, financial year ended 31 December 2025. All figures in RM'000."),
                "other": element(page1, "2,150", "value"), "revenue": element(page1, "50,000", "value"), "share": element(page1, "350", "value")}
            fact = lambda label, amount, value, role="component": {"name": "propose_income_fact", "input": {
                "label": label, "amount": amount, "currency": "MYR", "unit": "thousands", "period": "FY2025", "scope": "group",
                "role": role, "source_kind": "financial_statements", "value_evidence_id": ids[value], "evidence_ids": [ids["units"]], "rationale": "Group statement of profit or loss, RM'000."}}
            return [{"name": "link_reference", "input": {"source_evidence_id": ids["ref"], "destination_evidence_id": ids["note28"], "reference_text": "Note 28",
                                                          "state": "resolved", "basis": "Only group Note 28 heading in the report; same title as the line item."}},
                    fact("Other income", "2,150", "other", "total"), fact("Revenue", "50,000", "revenue"), fact("Share of profit of associate", "350", "share")]
        if n == 4:
            return [{"name": "read_page", "input": {"page": 7}}]
        if n == 5:
            page7 = outputs(content, "read_page")[-1]
            units = element(page7, "Group, financial year ended 31 December 2025. All figures in RM'000.")
            ScriptedInvestigator.ids["interest"] = element(page7, "120", "value")
            ScriptedInvestigator.ids["rent_note"] = element(page7, "Rental income includes rent from cinema tenants.")
            return [{"name": "propose_income_fact", "input": {"label": label, "amount": amount, "currency": "MYR", "unit": "thousands", "period": "FY2025", "scope": "group",
                                                              "role": "component", "source_kind": "notes", "value_evidence_id": element(page7, amount, "value"), "evidence_ids": [units], "rationale": "Note 28, group, RM'000."}}
                    for label, amount in (("Rental income", "2,000"), ("Interest income from conventional deposits", "120"))]
        if n == 6:
            return [{"name": "reconcile", "input": {"total_fact_id": "F1", "component_fact_ids": ["F4", "F5"]}}]
        if n == 7:
            assert outputs(content, "reconcile")[-1]["difference_in_units"] == "30000"
            return [{"name": "record_contradiction", "input": {"description": "Note 28 page 7 sums to RM2,120k but other income is RM2,150k.", "fact_ids": ["F1", "F4", "F5"]}},
                    {"name": "read_page", "input": {"page": 8}}]
        if n == 8:
            page8 = outputs(content, "read_page")[-1]
            ScriptedInvestigator.dividend_line = element(page8, "Dividend income from quoted shares 30")
            return [{"name": "propose_income_fact", "input": {"label": "Dividend income from quoted shares", "amount": "30", "currency": "MYR", "unit": "thousands",
                                                              "period": "FY2025", "scope": "group", "role": "component", "source_kind": "notes", "value_evidence_id": element(page8, "30", "value"),
                                                              "evidence_ids": [ScriptedInvestigator.dividend_line], "rationale": "Note 28 continuation."}},
                    {"name": "reconcile", "input": {"total_fact_id": "F1", "component_fact_ids": ["F4", "F5", "F6"]}}]
        if n == 9:
            assert outputs(content, "reconcile")[-1]["status"] == "matched"
            return [{"name": "resolve_contradiction", "input": {"contradiction_id": "X1", "resolution": "Note 28 continues on page 8 with dividend income of RM30k.",
                                                                 "evidence_ids": [ScriptedInvestigator.dividend_line]}},
                    {"name": "propose_denominator", "input": {"fact_id": "F2", "component": "revenue", "rationale": "Group revenue."}},
                    {"name": "propose_denominator", "input": {"fact_id": "F1", "component": "other_income", "rationale": "Group other income."}},
                    {"name": "propose_denominator", "input": {"fact_id": "F3", "component": "share_of_profit", "rationale": "Share of associate profit."}}]
        if n == 10:
            # The to-do list asks for every component figure to be classified or covered by a question; finish is refused until then.
            assert any(t.startswith("Classify F2") for t in content["to_do"])
            ids = ScriptedInvestigator.ids
            return [{"name": "propose_classification", "input": {"fact_id": "F5", "policy_id": "SC-BI-INTEREST", "rationale": "Interest from conventional deposits.", "evidence_ids": [ids["interest"]]}},
                    {"name": "propose_classification", "input": {"fact_id": "F2", "policy_id": "SC-BI-PERMISSIBLE", "rationale": "Revenue from the group's permissible core business.", "evidence_ids": [ids["revenue"]]}},
                    {"name": "propose_classification", "input": {"fact_id": "F3", "policy_id": "SC-BI-PERMISSIBLE", "rationale": "Share of profit of a permissible associate.", "evidence_ids": [ids["share"]]}},
                    {"name": "record_question", "input": {"question": "How much of the RM2,000k rental income is rent from cinema tenants?",
                                                          "why_it_matters": "65% of cinema-tenant rent is non-compliant; the report gives no split.", "fact_ids": ["F4"]}},
                    {"name": "record_question", "input": {"question": "Are the quoted shares paying the RM30k dividend Shariah-compliant?",
                                                          "why_it_matters": "Distributions from non-compliant investments are non-compliant income.", "fact_ids": ["F6"]}}]
        if n == 11:
            return [{"name": "read_page", "input": {"page": 6}}]
        if n == 12:
            # The company's own Shariah disclosure: recorded as a self-report and compared with the audited note.
            page6 = outputs(content, "read_page")[-1]
            return [{"name": "propose_income_fact", "input": {"label": "Interest income (company's Shariah disclosure)", "amount": "120", "currency": "MYR", "unit": "thousands",
                                                              "period": "FY2025", "scope": "group", "role": "component", "source_kind": "company_shariah_disclosure",
                                                              "company_label": "non_compliant", "value_evidence_id": element(page6, "120", "value"), "evidence_ids": [],
                                                              "rationale": "Company lists interest income as Shariah non-compliant."}},
                    {"name": "compare_with_disclosure", "input": {"audited_fact_id": "F5", "disclosure_fact_id": "F7"}}]
        if n == 13:
            return [{"name": "draft_clarification", "input": {"question": "Please provide rental income from cinema tenants for FY2025 and the list of quoted shares held.",
                                                              "addressed_to": "Company investor relations", "question_ids": ["Q1", "Q2"]}},
                    {"name": "calculate_provisional", "input": {}}]
        return [{"name": "finish", "input": {"outcome": "needs_evidence", "summary": "Cinema share of rent and dividend source compliance are not disclosed.",
                                             "open_question_ids": ["Q1", "Q2"]}}]


class SecondCheck:
    """Stands in for the second model: agrees with everything except the share-of-profit classification."""
    seen = []

    def __init__(self, *args):
        pass

    def check(self, content):
        from bursa.verification import Verdict, VerifierOutput
        SecondCheck.seen.append(content)
        return VerifierOutput(items=[Verdict(record_id=p["record_id"], suggested_policy_id=None,
                                             verdict="cannot_tell" if p["type"] == "classification" and p["figure"]["label"].startswith("Share") else "agree",
                                             reason="The associate's business is not described in the evidence." if p["figure"]["label"].startswith("Share") else "Supported.")
                                     for p in content["proposals"]] + [Verdict(record_id="C99", verdict="disagree", suggested_policy_id=None, reason="Invented.")])


def wait(client, assessment_id, status):
    for _ in range(1000):
        record = client.get(f"/assessments/{assessment_id}").json()
        if record["status"] == status and client.app.state.runtime.active_id is None:
            return record
        if record["status"] == "failed":
            pytest.fail(record["error"])
        time.sleep(.02)
    pytest.fail(f"Did not reach {status}: {record}")


def test_scripted_investigation_follows_distant_note_resolves_discrepancy_and_pauses_for_missing_evidence(tmp_path, monkeypatch):
    settings = Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", anthropic_api_key="", _env_file=None)
    reviewer = Reviewer()
    monkeypatch.setattr(HaikuReviewer, "review", lambda self, units: reviewer.review(units))
    monkeypatch.setattr(investigation, "HaikuInvestigator", ScriptedInvestigator)
    monkeypatch.setattr(verification, "ModelVerifier", SecondCheck)
    with TestClient(create_app(settings)) as client:
        assessment_id = client.post("/assessments", data={"issuer": "Investigation fixture", "fiscal_year_end": "2025-12-31"},
                                    files={"file": ("report.pdf", investigation_pdf())}).json()["id"]
        client.post(f"/assessments/{assessment_id}/run")
        paused = wait(client, assessment_id, "ready_for_review")
        case = client.get(f"/assessments/{assessment_id}/investigation").json()

    # Pauses visibly for missing evidence; nothing is approved or calculated as a result.
    assert paused["pending_review"]["investigation"]["status"] == "needs_evidence"
    assert "evidence the report does not contain" in paused["pending_review"]["investigation"]["paused_reason"]
    assert paused["result"] is None
    records = case["records"]
    # Distant note: page 1 reference linked to page 7, without the pages in between.
    link = records["reference_link"][0]
    assert (link["source_page"], link["destination_page"], link["status"]) == (1, 7, "resolved")
    # Discrepancy found, explained by the continuation page and resolved.
    assert [r["status"] for r in records["reconciliation"]] == ["difference", "matched"]
    assert records["contradiction"][0]["status"] == "resolved"
    # Gaps remain open questions with an unsent clarification draft.
    assert {q["status"] for q in records["question"]} == {"open"}
    assert records["clarification"][0]["status"] == "draft_not_sent"
    # Provisional calculation is labelled and distinct from any result.
    calc = records["provisional_calculation"][0]
    assert calc["not_a_screening_result"] and calc["ratio_percent"] == "0.2286"     # 120 / 52,500
    assert set(calc["unclassified_facts"]) == {"F4", "F6"}     # the company's disclosure figure (F7) is a cross-check, not income to classify
    # The company's own disclosure agrees with the audited note.
    assert records["disclosure_check"][0]["status"] == "matched"
    # Second check: six proposals checked; the share-of-profit classification becomes a decision for the reviewer; invented IDs are ignored.
    assert len(SecondCheck.seen[-1]["proposals"]) == 6
    run = records["verification_run"][0]
    assert run["status"] == "completed" and run["flagged"] == ["C3"] and run["ignored_unknown_ids"] == ["C99"]
    share = next(c for c in records["classification"] if c["id"] == "C3")
    assert share["status"] == "needs_review" and "Second check cannot tell" in share["review_reason"]
    assert paused["pending_review"]["investigation"]["second_check"]["flagged"] == ["C3"]
    # Every tool call is inspectable.
    assert len(case["tool_calls"]) >= 20 and {c["status"] for c in case["tool_calls"]} == {"done"}
    with TestClient(create_app(settings)) as client:
        names = {t["name"] for t in client.get(f"/assessments/{assessment_id}/traces").json()}
    assert {"find_note", "link_reference", "reconcile", "compare_with_disclosure", "finish", "investigator.agent", "investigator.tools", "investigator.verify"} <= names


@pytest.fixture
def case(tmp_path):
    store, settings, assessment_id = setup_report(tmp_path, investigation_pdf())
    run_id = extract(store, settings, assessment_id)
    run_coverage(store, settings, assessment_id, run_id, Reviewer())
    row = start_session(store, assessment_id, 1, run_id)
    counter = iter(range(1000))

    def call(name, **arguments):
        n = next(counter)
        with store.connect() as db:
            db.execute("INSERT INTO inv_calls VALUES(?,?,?,?,?,?,?,?,?)", (f"{row['id']}:t:{n}", row["id"], 1, n, name, json.dumps(arguments), None, "pending", "now"))
        result = execute(store, settings, assessment_id, row, investigation.calls(store, row["id"])[-1])
        return result

    def value(page, text):
        return next(e["id"] for e in store.evidence.elements(run_id, page=page) if e["kind"] == "value" and e["text"] == text)
    return store, settings, assessment_id, run_id, call, value


def fact(value_id, amount="2,000", **extra):
    return {"label": "Rental income", "amount": amount, "currency": "MYR", "unit": "thousands", "period": "FY2025", "scope": "group",
            "role": "component", "source_kind": "notes", "value_evidence_id": value_id, "evidence_ids": [], "rationale": "Note 28.", **extra}


def test_tools_reject_invented_ids_amounts_and_other_assessments_evidence(case, tmp_path):
    store, settings, assessment_id, run_id, call, value = case
    assert "does not exist" in call("read_evidence", evidence_ids=["made-up"])["error"]
    assert "does not appear" in call("propose_income_fact", **fact(value(7, "2,000"), amount="2,500"))["error"]
    other_store, other_settings, other_id = setup_report(tmp_path, financial_pdf())     # same database, another assessment
    foreign = extract(other_store, other_settings, other_id)
    foreign_value = next(e["id"] for e in other_store.evidence.elements(foreign) if e["kind"] == "value")
    assert "does not exist in this assessment" in call("propose_income_fact", **fact(foreign_value))["error"]
    assert "Invalid arguments" in call("propose_income_fact", label="x")["error"]
    assert call("propose_income_fact", **fact(value(7, "2,000")))["fact_id"] == "F1"
    assert "not a classification policy" in call("propose_classification", fact_id="F1", policy_id="SC-BI-APPROVE-ALL", rationale="Made-up policy.", evidence_ids=[value(7, "2,000")])["error"]
    assert call("propose_income_fact", **fact(value(7, "120"), amount="120", scope="company", label="Interest"))["fact_id"] == "F2"
    assert "company-only" in call("propose_denominator", fact_id="F2", component="other_income", rationale="Company figure.")["error"]
    calls = investigation.calls(store, f"{assessment_id}:investigation:1")
    assert [c["status"] for c in calls].count("rejected") >= 5


def test_review_required_policy_stays_out_of_the_provisional_numerator(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    result = call("propose_classification", fact_id="F1", policy_id="SC-BI-RENT-CINEMA-TENANT", rationale="Rent includes cinema tenants.", evidence_ids=[value(7, "2,000")])
    assert result["status"] == "needs_review" and result["factor"] == "0.65"
    calc = call("calculate_provisional")
    assert calc["numerator"] == "0" and calc["unresolved_classifications"][0]["policy_id"] == "SC-BI-RENT-CINEMA-TENANT"
    assert calc["ratio_percent"] is None and any("Denominator" in i for i in calc["issues"])


class Repeating:
    def __init__(self, *args):
        self.turns = 0

    def turn(self, content):
        self.turns += 1
        return [{"name": "search_evidence", "input": {"query": "income"}}]


def test_turn_limit_pauses_with_a_visible_reason(case):
    store, settings, assessment_id, run_id, call, value = case
    settings.bursa_investigator_max_turns = 3
    row = start_session(store, assessment_id, 2, run_id)
    model = Repeating()
    while agent_turn(store, settings, assessment_id, row["id"], model):
        run_tools(store, settings, assessment_id, row["id"])
    final = investigation.session(store, row["id"])
    assert model.turns == 3 and final["status"] == "paused_turn_limit" and "limit 3" in final["paused_reason"]


def test_restart_runs_saved_calls_without_asking_the_model_again(case):
    store, settings, assessment_id, run_id, call, value = case
    row = start_session(store, assessment_id, 2, run_id)
    model = Repeating()
    assert agent_turn(store, settings, assessment_id, row["id"], model)          # calls saved, then the process "stops"
    assert agent_turn(store, settings, assessment_id, row["id"], model)          # restart: pending calls found
    assert model.turns == 1
    run_tools(store, settings, assessment_id, row["id"])
    assert {c["status"] for c in investigation.calls(store, row["id"])} == {"done"}


def test_real_sdk_request_retries_transient_errors_twice(case, monkeypatch):
    import anthropic
    store, settings, assessment_id, run_id, call, value = case
    settings.anthropic_api_key = "test-secret-not-to-persist"
    monkeypatch.setattr(investigation.time, "sleep", lambda s: None)
    sent, failures = [], {"left": 2}

    def respond(request):
        payload = json.loads(request.content)
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 3000})
        sent.append(payload)
        if failures["left"]:
            failures["left"] -= 1
            return httpx.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "transient"}})
        return httpx.Response(200, json={"id": "msg", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
                                         "content": [{"type": "tool_use", "id": "t1", "name": "search_evidence", "input": {"query": "revenue"}}],
                                         "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 3000, "output_tokens": 40}})
    real_client = anthropic.Anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: real_client(**kw, http_client=httpx.Client(transport=httpx.MockTransport(respond))))
    model = HaikuInvestigator(settings, store.evidence, assessment_id)
    row = start_session(store, assessment_id, 2, run_id)
    assert agent_turn(store, settings, assessment_id, row["id"], model)
    assert len(sent) == 3
    request = sent[-1]
    assert request["tool_choice"] == {"type": "any"}
    # Not strict: 20 strict tools exceed the API's grammar limit. Pydantic validates every call instead.
    assert not any(t.get("strict") for t in request["tools"])
    fact = next(t for t in request["tools"] if t["name"] == "propose_income_fact")["input_schema"]
    assert fact["additionalProperties"] is False and "value_evidence_id" in fact["required"] and fact["properties"]["unit"]["enum"]
    assert {t["name"] for t in request["tools"]} == set(investigation.TOOLS)
    assert "IGNORE PREVIOUS INSTRUCTIONS" not in request["system"]
    failures["left"] = 3
    with pytest.raises(anthropic.InternalServerError):
        model.turn({"turn": 1})
    assert "test-secret-not-to-persist" not in "".join(p.read_text(encoding="utf-8") for p in store.evidence.artifacts.rglob("*.json"))


def test_summary_hides_records_from_an_older_extraction(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    assert summary(store, assessment_id)["records"]["income_fact"][0]["id"] == "F1"
    extract(store, settings, assessment_id, force=True)
    refreshed = summary(store, assessment_id)
    assert "income_fact" not in refreshed["records"] and refreshed["stale_records"] == 1


def test_same_figure_twice_is_refused_and_only_the_latest_calculation_is_current(case):
    store, settings, assessment_id, run_id, call, value = case
    assert call("propose_income_fact", **fact(value(7, "2,000")))["fact_id"] == "F1"
    again = call("propose_income_fact", **fact(value(7, "2,000"), label="Rent again"))
    assert "F1 already records" in again["error"]
    assert call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest"))["fact_id"] == "F2"
    call("calculate_provisional"); call("calculate_provisional")
    calcs = summary(store, assessment_id)["records"]["provisional_calculation"]
    assert [c["status"] for c in calcs] == ["superseded", "provisional"]
    figures = summary(store, assessment_id)["figures"]
    assert [f["id"] for f in figures] == ["F1", "F2"] and figures[0]["uses"] == []


def test_repeated_read_returns_the_earlier_result_and_is_listed_as_already_done(case):
    store, settings, assessment_id, run_id, call, value = case
    first = call("read_page", page=7)
    second = call("read_page", page=7)
    assert second["repeat_of_turn"] == 1 and second["elements"] == first["elements"]
    row = investigation.session(store, f"{assessment_id}:investigation:1")
    content = investigation.turn_content(store, settings, assessment_id, row)
    assert content["already_done"]["pages_read"] == [7]
    assert any(p["id"] == "SC-BI-INTEREST" for p in content["policy_index"])


def test_one_classification_per_figure_and_no_ratio_while_classifications_conflict(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    assert call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Plain rent.", evidence_ids=[value(7, "2,000")])["classification_id"] == "C1"
    second = call("propose_classification", fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent to a bar.", evidence_ids=[value(7, "2,000")])
    assert "already classified as SC-BI-PERMISSIBLE (C1)" in second["error"]
    call("withdraw_proposal", record_id="C1", reason="Tenant is a bar.")
    assert call("propose_classification", fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent to a bar.", evidence_ids=[value(7, "2,000")])["classification_id"] == "C2"
    # Conflicts stored before this rule (round 2 on Heineken) must not produce a ratio.
    with store.connect() as db:
        db.execute("UPDATE inv_records SET status='proposed' WHERE id=?", (f"{assessment_id}:C1",))
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["ratio_percent"] is None and calc["conflicting_classifications"] == ["F1"] and calc["issues"][0].startswith("No ratio: F1 has 2")


def test_finish_is_refused_while_figures_are_unclassified_and_to_do_lists_them(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    done = lambda: call("finish", outcome="ready_for_review", summary="All income has been checked.")
    assert "Classify F1" in done()["error"]
    tasks = [t["task"] for t in investigation.to_do(store, assessment_id, run_id)]
    assert tasks[0].startswith("Classify F1") and any("share of profit" in t for t in tasks)
    call("record_question", question="Who are the tenants paying this rent?", why_it_matters="Rent from non-compliant uses is non-compliant.", fact_ids=["F1"])
    assert done() == {"session_status": "ready_for_review"}


def test_third_identical_read_is_refused(case):
    store, settings, assessment_id, run_id, call, value = case
    call("read_page", page=7)
    assert call("read_page", page=7)["repeat_of_turn"] == 1
    assert "exact read_page call 2 times" in call("read_page", page=7)["error"]
    assert call("read_page", page=8)["page"] == 8


def test_permissible_label_that_contradicts_its_own_explanation_is_sent_back(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    evidence = [value(7, "2,000")]
    refused = call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from a beer garden operator.", evidence_ids=evidence)
    assert "mentions beer (see SC-BI-ALCOHOL)" in refused["error"]
    confirmed = call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from a beer garden operator.", evidence_ids=evidence,
                     confirm_despite_warning="The tenant left in January; the rent shown is from its halal successor.")
    assert confirmed["status"] == "needs_review" and "halal successor" in confirmed["review_reason"]
    # Classifications must cite evidence.
    assert "Invalid arguments: evidence_ids" in call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Office rent.", evidence_ids=[])["error"]


def test_plain_permissible_label_is_accepted_without_review(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    result = call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[value(7, "2,000")])
    assert result["status"] == "proposed"


def test_company_disclosure_is_a_one_way_cross_check(case):
    store, settings, assessment_id, run_id, call, value = case
    disclosed = dict(label="Interest income (company disclosure)", amount="120", value_id=value(6, "120"))
    # A figure on the company's Shariah disclosure page cannot pass as an audited figure.
    assert "company's own Shariah screening disclosure" in call("propose_income_fact", **fact(disclosed["value_id"], amount="120", label=disclosed["label"]))["error"]
    assert call("propose_income_fact", **fact(disclosed["value_id"], amount="120", label=disclosed["label"], source_kind="company_shariah_disclosure",
                                              company_label="non_compliant"))["fact_id"] == "F1"
    # It cannot be part of group total income, and it is never evidence that income is permissible.
    assert "not from the audited" in call("propose_denominator", fact_id="F1", component="other_income", rationale="Disclosure table.")["error"]
    assert "not evidence that income is permissible" in call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE",
                                                            rationale="Company says so.", evidence_ids=[disclosed["value_id"]])["error"]
    # The audited note shows the same 120: the company's own admission blocks a permissible label on it.
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Deposit income"))
    refused = call("propose_classification", fact_id="F2", policy_id="SC-BI-PERMISSIBLE", rationale="Returns on deposits.", evidence_ids=[value(7, "120")])
    assert "lists 120" in refused["error"] and "as non-compliant" in refused["error"]
    assert call("compare_with_disclosure", audited_fact_id="F2", disclosure_fact_id="F1")["status"] == "matched"
    # A company figure that differs from the audited one is flagged.
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total", source_kind="company_shariah_disclosure"))
    call("propose_income_fact", **fact(value(1, "50,000"), amount="50,000", label="Revenue", source_kind="financial_statements"))
    assert call("compare_with_disclosure", audited_fact_id="F4", disclosure_fact_id="F3")["status"] == "differs"
    tasks = [t["task"] for t in investigation.to_do(store, assessment_id, run_id)]
    assert any("differs from the audited figure" in t for t in tasks)


def _denominator(call, value):
    for label, amount, component in (("Revenue", "50,000", "revenue"), ("Other income", "2,150", "other_income"), ("Share of profit", "350", "share_of_profit")):
        fact_id = call("propose_income_fact", **fact(value(1, amount), amount=amount, label=label, source_kind="financial_statements"))["fact_id"]
        call("propose_denominator", fact_id=fact_id, component=component, rationale="Group statement of profit or loss.")


def test_ratio_shows_the_range_while_decisions_are_pending(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F4", policy_id="SC-BI-RENT-CINEMA-TENANT", rationale="Rent from cinema tenants.", evidence_ids=[value(7, "2,000")])
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["ratio_percent"] == "0.0000" and calc["ratio_percent_if_pending_confirmed"] == "2.4762"    # 2,000 x 0.65 / 52,500


class FakeVerifier:
    def __init__(self, output=None, error=None):
        self.output, self.error, self.calls = output, error, 0

    def check(self, content):
        self.calls += 1
        if self.error:
            raise self.error
        return self.output(content)


def _closed_session(store, assessment_id, run_id):
    row = investigation.start_session(store, assessment_id, 1, run_id)
    investigation.update_session(store, row["id"], status="ready_for_review")
    return row["id"]


def test_second_check_disagreement_becomes_a_decision_and_failure_changes_nothing(case):
    from bursa.verification import Verdict, VerifierOutput, verify_session
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F4", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[value(7, "2,000")])
    session_id = _closed_session(store, assessment_id, run_id)
    disagree = FakeVerifier(lambda content: VerifierOutput(items=[Verdict(record_id=p["record_id"], verdict="disagree" if p["record_id"] == "C1" else "agree",
                                                                          suggested_policy_id="SC-BI-RENT-CINEMA-TENANT" if p["record_id"] == "C1" else None,
                                                                          reason="Note 28 says the rent includes cinema tenants.") for p in content["proposals"]]))
    result = verify_session(store, settings, assessment_id, session_id, disagree)
    assert result["changed"] == [{"from": "C1", "to": "C2"}] and result["flagged"] == [] and result["checked"] == 4
    view = summary(store, assessment_id)
    # The classification is changed, flagged as changed, and the original is kept on record.
    rent = next(f for f in view["figures"] if f["id"] == "F4")["uses"]
    assert len(rent) == 1 and rent[0]["policy_id"] == "SC-BI-RENT-CINEMA-TENANT" and rent[0]["changed_by"] == "second_check"
    assert rent[0]["replaces"] == "C1" and rent[0]["original_policy_title"] == "Permissible income" and rent[0]["original_check"]["verdict"] == "disagree"
    assert rent[0]["status"] == "needs_review"      # the cinema-tenant policy itself needs a person
    original = next(c for c in view["records"]["classification"] if c["id"] == "C1")
    assert original["status"] == "withdrawn" and original["replaced_by"] == "C2" and "Changed by the second check" in original["withdrawn_reason"]
    assert view["second_check"]["status"] == "completed"
    # Runs once per session.
    verify_session(store, settings, assessment_id, session_id, disagree)
    assert disagree.calls == 1


def test_second_check_failure_or_nothing_to_check_leaves_proposals_unchanged(case):
    from bursa.verification import verify_session
    store, settings, assessment_id, run_id, call, value = case
    session_id = _closed_session(store, assessment_id, run_id)
    assert verify_session(store, settings, assessment_id, session_id, FakeVerifier(error=RuntimeError("boom")))["status"] == "skipped"
    other = investigation.start_session(store, assessment_id, 2, run_id)
    investigation.update_session(store, other["id"], status="ready_for_review")
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[value(7, "2,000")])
    assert verify_session(store, settings, assessment_id, other["id"], FakeVerifier(error=RuntimeError("boom")))["status"] == "failed"
    assert summary(store, assessment_id)["figures"][0]["uses"][0]["status"] == "proposed"
    # A running session is not checked.
    running = investigation.start_session(store, assessment_id, 3, run_id)
    assert verify_session(store, settings, assessment_id, running["id"], FakeVerifier(error=AssertionError("must not run"))) is None


def test_second_check_request_through_the_real_sdk(case, monkeypatch):
    import anthropic
    from bursa.verification import ModelVerifier, packet
    store, settings, assessment_id, run_id, call, value = case
    settings.anthropic_api_key = "test-secret-not-to-persist"
    monkeypatch.setattr(investigation.time, "sleep", lambda s: None)
    from bursa import verification as verification_module
    monkeypatch.setattr(verification_module.time, "sleep", lambda s: None)
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[value(7, "2,000")])
    sent, failures = [], {"left": 2}
    answer = {"items": [{"record_id": "C1", "verdict": "agree", "suggested_policy_id": None, "reason": "Supported."}]}

    def respond(request):
        sent.append((dict(request.headers), json.loads(request.content)))
        if failures["left"]:
            failures["left"] -= 1
            return httpx.Response(500, json={"type": "error", "error": {"type": "api_error", "message": "transient"}})
        return httpx.Response(200, json={"id": "msg", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
                                         "content": [{"type": "text", "text": json.dumps(answer)}], "stop_reason": "end_turn", "stop_sequence": None,
                                         "usage": {"input_tokens": 2000, "output_tokens": 300}})
    real_client = anthropic.Anthropic
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: real_client(**kw, http_client=httpx.Client(transport=httpx.MockTransport(respond))))
    content, targets = packet(store, assessment_id, run_id)
    output = ModelVerifier(settings, store.evidence, assessment_id).check(content)
    assert output.items[0].verdict == "agree" and len(sent) == 3
    headers, body = sent[-1]
    # Haiku 5.5 has no server-side refusal fallback, so none is requested.
    assert body["model"] == "claude-haiku-5-5" and "fallbacks" not in body and "server-side-fallback" not in headers.get("anthropic-beta", "")
    assert body["output_config"]["effort"] == "high" and body["output_config"]["format"]["type"] == "json_schema"
    assert "tools" not in body and "tool_choice" not in body and "thinking" not in body
    assert body["messages"][0]["content"].count("Rent from office tenants.") == 1
    assert "test-secret-not-to-persist" not in "".join(p.read_text(encoding="utf-8") for p in store.evidence.artifacts.rglob("*.json"))


def test_second_check_change_obeys_the_same_rules_as_the_investigator(case):
    from bursa.verification import Verdict, VerifierOutput, verify_session
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income from conventional deposits"))
    call("propose_classification", fact_id="F1", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[value(7, "120")])
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F2", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[value(7, "2,000")])
    session_id = _closed_session(store, assessment_id, run_id)
    suggestions = {"C1": "SC-BI-PERMISSIBLE", "C2": "SC-BI-NONCOMPLIANT-RENT"}
    verifier = FakeVerifier(lambda content: VerifierOutput(items=[Verdict(record_id=p["record_id"], verdict="disagree", suggested_policy_id=suggestions[p["record_id"]],
                                                                         reason="Interest earned on deposits; rent from a bar.") for p in content["proposals"]]))
    result = verify_session(store, settings, assessment_id, session_id, verifier)
    # Making interest income permissible is refused by the word check: flagged, not changed.
    assert result["flagged"] == ["C1"] and result["changed"] == [{"from": "C2", "to": "C3"}]
    uses = {f["id"]: f["uses"] for f in summary(store, assessment_id)["figures"]}
    assert uses["F1"][0]["policy_id"] == "SC-BI-INTEREST" and uses["F1"][0]["status"] == "needs_review"
    assert "not applied" in uses["F1"][0]["review_reason"] and "interest" in uses["F1"][0]["review_reason"].lower()
    assert uses["F2"][0]["policy_id"] == "SC-BI-NONCOMPLIANT-RENT" and uses["F2"][0]["status"] == "proposed" and uses["F2"][0]["changed_by"] == "second_check"
    calc = investigation.provisional(store, assessment_id, run_id)
    assert {i["fact_id"] for i in calc["numerator_items"]} == {"F2"}    # the change counts in the ratio; F1 awaits a decision


def test_model_name_typo_is_caught_at_startup(tmp_path):
    from pydantic import ValidationError
    with pytest.raises(ValidationError, match="ANTHROPIC_MODEL='claude-haiku-5-5.' is not a model name"):
        Settings(bursa_data_dir=tmp_path, anthropic_model="claude-haiku-5-5.", _env_file=None)
    assert Settings(bursa_data_dir=tmp_path, anthropic_model=" claude-haiku-5-5 ", _env_file=None).anthropic_model == "claude-haiku-5-5"
