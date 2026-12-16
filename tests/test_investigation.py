"""M4: investigator tools, case state, limits and the scripted acceptance investigation."""
import json
import re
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
            return [{"name": "read_page", "input": {"page": 2}}, {"name": "read_page", "input": {"page": 7}}]
        if n == 5:
            page2, page7 = outputs(content, "read_page")[-2:]
            ScriptedInvestigator.ids["business"] = element(page2, "The Group owns and operates shopping malls and holds 30% of an associate that manages malls.")
            units = element(page7, "Group, financial year ended 31 December 2025. All figures in RM'000.")
            ScriptedInvestigator.ids["interest"] = element(page7, "120", "value")
            # Note 28's table: the interest figure's own row says what it is (read_page shows tables, not cells).
            ScriptedInvestigator.ids["interest_line"] = next(e["id"] for e in page7["elements"] if e["kind"] == "table")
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
            return [{"name": "propose_classification", "input": {"fact_id": "F5", "policy_id": "SC-BI-INTEREST", "rationale": "Interest from conventional deposits.", "evidence_ids": [ids["interest"], ids["interest_line"]]}},
                    {"name": "propose_classification", "input": {"fact_id": "F2", "policy_id": "SC-BI-PERMISSIBLE", "rationale": "Revenue from the group's permissible core business.", "evidence_ids": [ids["revenue"], ids["business"]]}},
                    {"name": "propose_classification", "input": {"fact_id": "F3", "policy_id": "SC-BI-PERMISSIBLE", "rationale": "Share of profit of a permissible associate.", "evidence_ids": [ids["share"], ids["business"]]}},
                    {"name": "record_question", "input": {"question": "How much of the RM2,000k rental income is rent from cinema tenants?",
                                                          "why_it_matters": "65% of cinema-tenant rent is non-compliant; the report gives no split.", "fact_ids": ["F4"]}},
                    {"name": "record_question", "input": {"question": "Are the quoted shares paying the RM30k dividend Shariah-compliant?",
                                                          "why_it_matters": "Distributions from non-compliant investments are non-compliant income.", "fact_ids": ["F6"]}}]
        if n == 11:
            assert any("own Shariah disclosure shows" in t and "non-compliant income" in t and "page 6" in t for t in content["to_do"])
            return [{"name": "read_page", "input": {"page": 6}}]
        if n == 12:
            # The company's own Shariah disclosure: recorded as a self-report and compared with the audited note.
            page6 = outputs(content, "read_page")[-1]
            return [{"name": "propose_income_fact", "input": {"label": "Interest income (company's Shariah disclosure)", "amount": "120", "currency": "MYR", "unit": "thousands",
                                                              "period": "FY2025", "scope": "group", "role": "component", "source_kind": "company_shariah_disclosure",
                                                              "company_label": "non_compliant", "value_evidence_id": element(page6, "120", "value"), "evidence_ids": [],
                                                              "rationale": "Company lists interest income as Shariah non-compliant."}},
                    {"name": "propose_income_fact", "input": {"label": "Group total income (company's Shariah disclosure)", "amount": "52,500", "currency": "MYR", "unit": "thousands",
                                                              "period": "FY2025", "scope": "group", "role": "total", "source_kind": "company_shariah_disclosure",
                                                              "company_label": "total", "value_evidence_id": element(page6, "52,500", "value"), "evidence_ids": [],
                                                              "rationale": "Company's stated group total income."}},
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
    # Rent and dividends are unclassified, so there is no single ratio: 120 / 52,500 from classified items,
    # at most (120 + 2,000 + 30) / 52,500 if both turned out non-compliant; below 5% either way.
    assert calc["not_a_screening_result"] and calc["ratio_percent"] is None and not calc["complete"]
    assert calc["ratio_bounds_percent"] == {"at_least": "0.2286", "at_most": "4.0952"} and calc["below_5_percent"] is True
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


def note(store, run_id, page=7):
    """The sentence on Note 28's page that describes the rent: evidence of the activity, not the figure."""
    return next(e["id"] for e in store.evidence.elements(run_id, page=page) if e["kind"] == "paragraph" and e["text"].startswith("Rental income includes"))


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
    assert "not a classification policy" in call("propose_classification", fact_id="F1", policy_id="SC-BI-APPROVE-ALL", rationale="Made-up policy.", evidence_ids=[note(store, run_id)])["error"]
    assert call("propose_income_fact", **fact(value(7, "120"), amount="120", scope="company", label="Interest"))["fact_id"] == "F2"
    assert "company-only" in call("propose_denominator", fact_id="F2", component="other_income", rationale="Company figure.")["error"]
    calls = investigation.calls(store, f"{assessment_id}:investigation:1")
    assert [c["status"] for c in calls].count("rejected") >= 5


def test_review_required_policy_stays_out_of_the_provisional_numerator(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    result = call("propose_classification", fact_id="F1", policy_id="SC-BI-RENT-CINEMA-TENANT", rationale="Rent includes cinema tenants.", evidence_ids=[note(store, run_id)])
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
    assert call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Plain rent.", evidence_ids=[note(store, run_id)])["classification_id"] == "C1"
    second = call("propose_classification", fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent to a bar.", evidence_ids=[note(store, run_id)])
    assert "already classified as SC-BI-PERMISSIBLE (C1)" in second["error"]
    call("withdraw_proposal", record_id="C1", reason="Tenant is a bar.")
    assert call("propose_classification", fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent to a bar.", evidence_ids=[note(store, run_id)])["classification_id"] == "C2"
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
    # The report has the company's own Shariah disclosure (page 6): finish waits until it is compared or explained.
    assert "own Shariah disclosure shows" in done()["error"]
    # A question about the disclosure counts once its figures are recorded (design decisions 11.19), both of them (11.20).
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))
    ask = lambda: call("record_question", question="The company's lines cannot be matched to the audited lines.", why_it_matters="It is the cross-check against the audited figures.", about_disclosure=True)
    assert "declared Shariah non-compliant income" in ask()["error"]
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company)", source_kind="company_shariah_disclosure",
                                       company_label="non_compliant"))
    assert ask()["question_id"] == "Q2"
    call("record_question", question="Which audited line is the company's 120 of interest?", why_it_matters="The company declares it as non-compliant.", fact_ids=["F3"])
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
    evidence = [note(store, run_id)]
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
    result = call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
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
    assert "Only audited figures are classified" in call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE",
                                                         rationale="Company says so.", evidence_ids=[disclosed["value_id"]])["error"]
    # The audited note shows the same 120: the company's own admission blocks a permissible label on it.
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Deposit income"))
    refused = call("propose_classification", fact_id="F2", policy_id="SC-BI-PERMISSIBLE", rationale="Returns on deposits.", evidence_ids=[note(store, run_id)])
    assert "lists 120" in refused["error"] and "as non-compliant" in refused["error"]
    assert call("compare_with_disclosure", audited_fact_id="F2", disclosure_fact_id="F1")["status"] == "matched"
    # Comparisons are like for like (Heineken round 7 compared audited revenue with the company's total, and other income with its alcohol line).
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))     # F3
    call("propose_income_fact", **fact(value(1, "50,000"), amount="50,000", label="Revenue", source_kind="financial_statements"))     # F4
    assert "compared automatically" in call("compare_with_disclosure", audited_fact_id="F4", disclosure_fact_id="F3")["error"]
    call("propose_income_fact", **fact(value(8, "2,150"), amount="2,150", label="Total other income", role="total"))     # F5
    assert "Compare like with like" in call("compare_with_disclosure", audited_fact_id="F5", disclosure_fact_id="F1")["error"]
    assert "already compared with F2 (K1)" in call("compare_with_disclosure", audited_fact_id="F4", disclosure_fact_id="F1")["error"]
    # A company line that differs from the audited figure for the same line is flagged: here the audited figure was read in the wrong unit.
    call("withdraw_proposal", record_id="K1", reason="F2 was recorded again below.")
    call("withdraw_proposal", record_id="F2", reason="Re-recorded.")
    misread = call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Deposit income", unit="units"))["fact_id"]
    assert call("compare_with_disclosure", audited_fact_id=misread, disclosure_fact_id="F1")["status"] == "differs"
    tasks = [t["task"] for t in investigation.to_do(store, assessment_id, run_id)]
    assert any("differs from the audited figure" in t for t in tasks)


def _denominator(call, value):
    for label, amount, component in (("Revenue", "50,000", "revenue"), ("Other income", "2,150", "other_income"), ("Share of profit", "350", "share_of_profit")):
        fact_id = call("propose_income_fact", **fact(value(1, amount), amount=amount, label=label, source_kind="financial_statements"))["fact_id"]
        call("propose_denominator", fact_id=fact_id, component=component, rationale="Group statement of profit or loss.")


def business(store, run_id):
    """The directors' report sentence describing the Group's business (page 2)."""
    return next(e["id"] for e in store.evidence.elements(run_id, page=2) if e["text"].startswith("The Group owns and operates"))


def _classify_denominator(call, store, run_id):
    for fact_id, rationale in (("F1", "Revenue from operating shopping malls."), ("F2", "Other income from mall operations."), ("F3", "Share of profit of a mall associate.")):
        call("propose_classification", fact_id=fact_id, policy_id="SC-BI-PERMISSIBLE", rationale=rationale, evidence_ids=[business(store, run_id)])


def test_ratio_shows_the_range_while_decisions_are_pending(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    _classify_denominator(call, store, run_id)
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F4", policy_id="SC-BI-RENT-CINEMA-TENANT", rationale="Rent from cinema tenants.", evidence_ids=[note(store, run_id)])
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
    call("propose_classification", fact_id="F4", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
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
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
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
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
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
    call("propose_classification", fact_id="F1", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[note(store, run_id)])
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F2", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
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


def _forget_source(store, assessment_id, short_id):
    """Make a fact look like one recorded before figures had to say where they came from (Heineken round 2)."""
    with store.connect() as db:
        row = db.execute("SELECT data FROM inv_records WHERE id=?", (f"{assessment_id}:{short_id}",)).fetchone()
        data = json.loads(row["data"])
        data.pop("source_kind")
        db.execute("UPDATE inv_records SET data=? WHERE id=?", (json.dumps(data), f"{assessment_id}:{short_id}"))


def test_ratio_counts_audited_figures_only(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)                                   # F1 revenue, F2 other income, F3 share of profit: audited
    call("propose_income_fact", **fact(value(7, "2,000")))      # F4 rent, audited note
    call("propose_classification", fact_id="F4", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[note(store, run_id)])
    assert investigation.provisional(store, assessment_id, run_id)["denominator"] == "52500000"
    # A figure whose source was never recorded (or that is the company's own disclosure) no longer counts.
    _forget_source(store, assessment_id, "F1")
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["denominator"] == "2500000" and calc["not_counted"] == [{"id": "D1", "kind": "denominator", "fact_id": "F1", "label": "Revenue", "source": "not_recorded"}]
    assert any(i.startswith("Not counted: D1 uses F1") for i in calc["issues"]) and "revenue" in calc["missing_components"]
    # Haiku sees where each figure comes from, and is told to move the part to the audited figure; finish waits for it.
    content = investigation.turn_content(store, settings, assessment_id, investigation.session(store, f"{assessment_id}:investigation:1"))
    assert next(f for f in content["case"]["income_fact"] if f["id"] == "F1")["source_kind"] == "not_recorded"
    task = next(t for t in investigation.to_do(store, assessment_id, run_id) if t["task"].startswith("D1"))
    assert task["blocks_finish"] and "audited statement of profit or loss" in task["task"]
    # A figure that is not audited cannot be classified.
    refused = call("propose_classification", fact_id="F1", policy_id="SC-BI-ALCOHOL", rationale="Brewing.", evidence_ids=[value(1, "50,000")])
    assert "Only audited figures are classified" in refused["error"]
    # If the audited accounts do not show it, a question covering the figure clears the block.
    call("record_question", question="Where is group revenue in the audited accounts?", why_it_matters="Group total income needs the audited revenue.", fact_ids=["F1"])
    assert not any(t["task"].startswith("D1") for t in investigation.to_do(store, assessment_id, run_id))


def test_a_question_can_say_a_part_of_group_total_income_is_not_shown(case):
    store, settings, assessment_id, run_id, call, value = case
    for label, amount, component in (("Revenue", "50,000", "revenue"), ("Other income", "2,150", "other_income")):
        fact_id = call("propose_income_fact", **fact(value(1, amount), amount=amount, label=label, source_kind="financial_statements"))["fact_id"]
        call("propose_denominator", fact_id=fact_id, component=component, rationale="Group statement of profit or loss.")
    tasks = lambda: [t["task"] for t in investigation.to_do(store, assessment_id, run_id)]
    assert any("No group total income part for share of profit" in t for t in tasks())
    assert "Invalid arguments" in call("record_question", question="Is there a share of profit?", why_it_matters="Part of total income.", components=["dividends"])["error"]
    call("record_question", question="The report shows no share of profit of associates or joint ventures.",
         why_it_matters="Group total income = revenue + other income + share of profit.", components=["share_of_profit"])
    assert not any("share of profit" in t for t in tasks())
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["missing_components"] == ["share_of_profit"] and calc["explained_components"] == {"share_of_profit": "Q1"}
    assert any("question Q1 says the report does not show it" in i for i in calc["issues"]) and not any("No proposed denominator part" in i for i in calc["issues"])


def test_a_withdrawn_classification_can_be_proposed_again_only_once(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    rent = dict(fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[note(store, run_id)])
    call("propose_classification", **rent)
    assert "again only once" in call("withdraw_proposal", record_id="C1", reason="Checking the tenant.")["note"]
    assert call("propose_classification", **rent)["classification_id"] == "C2"
    call("withdraw_proposal", record_id="C2", reason="Checking again.")
    refused = call("propose_classification", **rent)
    assert "already withdrawn SC-BI-NONCOMPLIANT-RENT for F1 2 times" in refused["error"] and "record a question" in refused["error"]
    # A different policy is still allowed.
    assert call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])["classification_id"] == "C3"


def test_second_check_is_told_where_each_figure_comes_from(case):
    from bursa.verification import SYSTEM, packet
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total", source_kind="company_shariah_disclosure"))
    _forget_source(store, assessment_id, "F1")
    content, targets = packet(store, assessment_id, run_id)
    parts = {p["record_id"]: p["figure"] for p in content["proposals"]}
    assert parts["D1"]["source_kind"] == "not_recorded" and parts["D2"]["source_kind"] == "financial_statements"
    assert not parts["D2"]["page_is_company_disclosure"]
    # The disclosure page is recognised by code from the page text, independently of what Haiku said.
    assert content["company_shariah_disclosure_figures"][0]["page_is_company_disclosure"] is True
    assert "page_is_company_disclosure" in SYSTEM and "audited figure must be used" in SYSTEM


def test_a_classification_must_cite_the_activity_not_only_the_figure(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    bar = dict(fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.")
    # The figure's own line, or another bare number, says nothing about the activity (Heineken round 4: revenue cited only its own line).
    assert "does not describe the activity" in call("propose_classification", **bar, evidence_ids=[value(7, "2,000")])["error"]
    assert "does not describe the activity" in call("propose_classification", **bar, evidence_ids=[value(1, "50,000")])["error"]
    assert call("propose_classification", **bar, evidence_ids=[value(7, "2,000"), note(store, run_id)])["classification_id"] == "C1"


def test_income_left_out_of_group_total_income_must_be_explained(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Finance income"))     # F4, not in the total
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["left_out_of_total"] == ["F4"] and any("F4 (Finance income) is income but not part of group total income" in i for i in calc["issues"])
    task = next(t for t in investigation.to_do(store, assessment_id, run_id) if t["task"].startswith("F4"))
    assert task["blocks_finish"]
    # Reconciling it into a part of the total covers it (as Note 28's lines are covered by other income).
    call("reconcile", total_fact_id="F2", component_fact_ids=["F4"])
    assert investigation.provisional(store, assessment_id, run_id)["left_out_of_total"] == []


def test_company_stated_total_income_is_checked_against_the_audited_parts(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)                                     # audited parts: 50,000 + 2,150 + 350 = 52,500
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))     # F4
    assert investigation.provisional(store, assessment_id, run_id)["total_income_differences"] == []
    call("withdraw_proposal", record_id="D3", reason="Testing a left-out line.")
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["total_income_differences"] == [{"fact_id": "F4", "stated": "52500000", "audited_parts": "52150000", "difference": "350000"}]
    task = next(t for t in investigation.to_do(store, assessment_id, run_id) if "stated group total income" in t["task"])
    assert task["blocks_finish"] and "finance income" in task["task"]
    # Recording the company's non-compliant total as well clears the separate "not compared" item (design decisions 11.20).
    assert any("own Shariah disclosure shows its declared Shariah non-compliant income" in t["task"] for t in investigation.to_do(store, assessment_id, run_id))
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income"))
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company)", source_kind="company_shariah_disclosure", company_label="non_compliant"))
    call("compare_with_disclosure", audited_fact_id="F5", disclosure_fact_id="F6")
    assert not any("own Shariah disclosure" in t["task"] for t in investigation.to_do(store, assessment_id, run_id))


def test_no_ratio_while_income_is_unclassified(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    # Heineken round 5: revenue was never classified and a 0.04% "ratio" looked like a pass.
    call("propose_classification", fact_id="F2", policy_id="SC-BI-INTEREST", rationale="Other income is interest on conventional deposits.", evidence_ids=[note(store, run_id)])
    call("propose_classification", fact_id="F3", policy_id="SC-BI-PERMISSIBLE", rationale="Share of profit of a mall associate.", evidence_ids=[business(store, run_id)])
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["ratio_percent"] is None and not calc["complete"] and calc["below_5_percent"] is None
    assert calc["ratio_bounds_percent"] == {"at_least": "4.0952", "at_most": "99.3333"}       # 2,150 / 52,500 and (2,150 + 50,000) / 52,500
    assert calc["issues"][0].startswith("No ratio: F1 (Revenue) is not classified")
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Revenue from operating shopping malls.", evidence_ids=[business(store, run_id)])
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["complete"] and calc["ratio_percent"] == "4.0952" and calc["ratio_bounds_percent"] is None and calc["below_5_percent"] is True


def test_reading_log_keeps_what_was_read_so_it_is_not_read_again(case):
    store, settings, assessment_id, run_id, call, value = case
    rent = note(store, run_id)
    call("read_evidence", evidence_ids=[rent])
    call("search_evidence", query="Rental income")
    content = investigation.turn_content(store, settings, assessment_id, investigation.session(store, f"{assessment_id}:investigation:1"))
    log = content["already_done"]
    assert log["evidence_read"][0] == {"id": rent, "page": 7, "kind": "paragraph", "text": "Rental income includes rent from cinema tenants."}
    assert log["searches"][0]["query"] == "Rental income" and log["searches"][0]["found"] >= 1 and log["searches"][0]["match"] == "every word"
    call("read_evidence", evidence_ids=[rent])
    assert "already_done.evidence_read holds the text" in call("read_evidence", evidence_ids=[rent])["error"]
    # The policy list carries each policy's rule, and the prompt says a prohibited activity is never permissible.
    assert next(p for p in content["policy_index"] if p["id"] == "SC-BI-ALCOHOL")["rule"] == "Income from alcohol-related operations."
    assert "A brewer's revenue is SC-BI-ALCOHOL" in investigation.SYSTEM


def test_search_falls_back_to_passages_with_the_most_words(case):
    store, settings, assessment_id, run_id, call, value = case
    exact = call("search_evidence", query="Rental income")
    assert exact["match"] == "every word" and "matched_words" not in exact["matches"][0]
    partial = call("search_evidence", query="Rental income casino")
    assert partial["match"] == "some words" and "No passage contains every word" in partial["note"]
    assert partial["matches"][0]["matched_words"] == ["Rental", "income"]
    # The reviewer's search box keeps requiring every word.
    assert store.evidence.search(assessment_id, "Rental income casino") == []


class Refused:
    def __init__(self, *args):
        self.turns = 0

    def turn(self, content):
        self.turns += 1
        return [{"name": "approve_company", "input": {}}]


def test_session_stops_after_three_turns_of_refused_calls(case):
    store, settings, assessment_id, run_id, call, value = case
    row = start_session(store, assessment_id, 2, run_id)
    model = Refused()
    while agent_turn(store, settings, assessment_id, row["id"], model):
        run_tools(store, settings, assessment_id, row["id"])
    final = investigation.session(store, row["id"])
    assert model.turns == 3 and final["status"] == "paused_refused" and "Unknown tool approve_company" in final["paused_reason"]


def test_few_turns_left_tells_the_agent_to_settle(case):
    store, settings, assessment_id, run_id, call, value = case
    row = investigation.session(store, f"{assessment_id}:investigation:1")
    assert not investigation.turn_content(store, settings, assessment_id, row)["to_do"][0].startswith("Only")
    investigation.update_session(store, row["id"], turns=settings.bursa_investigator_max_turns - 5)
    tasks = investigation.turn_content(store, settings, assessment_id, investigation.session(store, row["id"]))["to_do"]
    assert tasks[0].startswith("Only 5 turns left. Stop searching")


def test_reading_log_keeps_the_figures_of_a_table(case):
    store, settings, assessment_id, run_id, call, value = case
    # Heineken round 6: the log kept 300 characters of a table, all padding and dashes, so the table was read 13 times.
    padded = ("|" + " " * 80 + "| Note | Group - 2025 RM'000 |\n|" + "-" * 80 + "|------|---------------------|\n"
              "| Revenue" + " " * 72 + "| 13   | 2,798,448           |\n| Finance income" + " " * 65 + "| 14   | 1,010               |")
    kept = investigation.log_text({"kind": "table", "text": padded})
    assert kept == "Note | Group - 2025 RM'000\nRevenue | 13 | 2,798,448\nFinance income | 14 | 1,010"
    assert investigation.log_text({"kind": "paragraph", "text": "x" * 400}).endswith("…")
    # Note 28's table, read through the tool, is logged with its figures.
    table = next(e for e in store.evidence.elements(run_id, page=7) if e["kind"] == "table")
    call("read_evidence", evidence_ids=[table["id"]])
    log = investigation.turn_content(store, settings, assessment_id, investigation.session(store, f"{assessment_id}:investigation:1"))["already_done"]
    assert log["evidence_read"][-1]["id"] == table["id"] and "Rental income | 2,000" in log["evidence_read"][-1]["text"]


def test_the_same_disclosure_comparison_is_recorded_once(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income"))
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company)", source_kind="company_shariah_disclosure", company_label="non_compliant"))
    first = call("compare_with_disclosure", audited_fact_id="F1", disclosure_fact_id="F2")
    again = call("compare_with_disclosure", audited_fact_id="F1", disclosure_fact_id="F2")
    assert first["check_id"] == again["check_id"] == "K1" and again["status"] == "matched" and "Already compared as K1" in again["note"]
    assert len(investigation.records(store, assessment_id, run_id, "disclosure_check")) == 1


def test_a_question_cannot_cover_figures_that_have_nothing_open(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    _classify_denominator(call, store, run_id)
    ask = lambda ids: call("record_question", question="Does the report show a share of profit of associates?",
                           why_it_matters="Part of group total income.", fact_ids=ids)
    # Heineken round 6: a share-of-profit question named revenue, other income and finance income, which would lift their finish blocks.
    refused = ask(["F1", "F2"])
    assert "F1, F2 have nothing open" in refused["error"]
    # A figure that is still unresolved can be covered.
    call("propose_income_fact", **fact(value(7, "2,000")))
    assert ask(["F4"])["question_id"] == "Q1"
    assert "F1 has nothing open" in ask(["F1", "F4"])["error"]


def test_a_note_line_that_describes_the_income_counts_as_activity_evidence(case):
    store, settings, assessment_id, run_id, call, value = case
    cell = lambda text: next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "cell" and e["text"] == text)
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income from conventional deposits"))    # F1, page 7
    call("propose_income_fact", **fact(value(7, "2,000")))                                                                     # F2, page 7
    # Heineken round 7: the note's own line on the figure's page was refused five times. A line that says what the income is counts...
    assert call("propose_classification", fact_id="F1", policy_id="SC-BI-INTEREST", rationale="Interest on conventional deposits.",
                evidence_ids=[cell("Interest income from conventional deposits")])["classification_id"] == "C1"
    # ...a bare line name does not, whatever the figure is called.
    refused = call("propose_classification", fact_id="F2", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[cell("Rental income")])
    assert "does not describe the activity" in refused["error"]
    # The whole table on the figure's own page holds the figure itself, so it does not count either.
    table = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "table")
    assert "does not describe the activity" in call("propose_classification", fact_id="F2", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[table])["error"]
    assert [investigation.describes(t) for t in ("Interest income received from deposits placed with licensed banks", "Revenue", "Other operating income",
                                                 "Revenue from contracts with customers", "Finance income", "Rental income from cinema tenants", "2,798,448")] == [
        True, False, False, False, False, True, False]


def test_company_declared_non_compliant_income_is_compared_with_what_was_found(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    _classify_denominator(call, store, run_id)
    interest_line = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "cell" and e["text"] == "Interest income from conventional deposits")
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income"))                       # F4
    call("reconcile", total_fact_id="F2", component_fact_ids=["F4"])
    call("propose_classification", fact_id="F4", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[interest_line])
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company)", source_kind="company_shariah_disclosure",
                                       company_label="non_compliant"))                                                     # F5
    nc = lambda: investigation.provisional(store, assessment_id, run_id)["non_compliant_comparison"]
    assert nc() == {"declared_fact_ids": ["F5"], "declared": "120000", "found": "120000", "difference": "0", "direction": "matches",
                    "found_settled": "120000", "difference_settled": "0", "awaiting_decision_fact_ids": []}
    # The company declares more than was found: an audited non-compliant line is missing, and finishing waits for it.
    call("withdraw_proposal", record_id="C4", reason="Checking the deposits.")
    assert nc()["direction"] == "company_declares_more"
    task = next(t for t in investigation.to_do(store, assessment_id, run_id) if "itself declares" in t["task"])
    assert task["blocks_finish"]
    call("propose_classification", fact_id="F4", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[interest_line])
    # The audited figures show more non-compliant income than the company declares: a finding for the reviewer.
    call("propose_income_fact", **fact(value(7, "2,000")))                                                                # F6
    call("reconcile", total_fact_id="F2", component_fact_ids=["F4", "F6"])
    call("propose_classification", fact_id="F6", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[note(store, run_id)])
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["non_compliant_comparison"]["direction"] == "company_declares_less" and calc["non_compliant_comparison"]["difference"] == "2000000"
    assert any("may be under-declaring" in i for i in calc["issues"])
    assert not any("itself declares" in t["task"] for t in investigation.to_do(store, assessment_id, run_id))


def test_a_figure_is_part_of_group_total_income_once(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    # Heineken round 7: finance income was added to group total income twice.
    refused = call("propose_denominator", fact_id="F2", component="other_income", rationale="Other income again.")
    assert "F2 is already part of group total income as D2 (other income)" in refused["error"]
    call("withdraw_proposal", record_id="D2", reason="Wrong component.")
    assert call("propose_denominator", fact_id="F2", component="other_income", rationale="Other income.")["denominator_id"] == "D4"


def test_interest_on_bank_deposits_labelled_permissible_is_sent_back(case):
    store, settings, assessment_id, run_id, call, value = case
    interest_line = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "cell" and e["text"] == "Interest income from conventional deposits")
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Finance income: interest received from deposits with licensed banks"))
    # Heineken round 8: this wording got past the word check and was proposed as permissible ("not interest from lending").
    refused = call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", evidence_ids=[interest_line],
                   rationale="Interest is not from lending; treated as permissible income from deposit placements.")
    assert "but you chose a permissible policy" in refused["error"] and "see SC-BI-INTEREST" in refused["error"]
    for wording in ("interest received from deposits placed with licensed banks", "placements with financial institutions", "fixed deposits",
                    "interest earned on cash at bank", "interest income"):
        assert re.search(rf"\b(?:{investigation.WARNING_WORDS['SC-BI-INTEREST']})\b", wording, re.I), wording
    assert not re.search(rf"\b(?:{investigation.WARNING_WORDS['SC-BI-INTEREST']})\b", "Share of results of interest in associates", re.I)
    assert "never permissible because it comes from deposits" in investigation.SYSTEM


def test_company_labels_must_match_the_companys_own_table(case):
    store, settings, assessment_id, run_id, call, value = case
    table = lambda page: next(e["id"] for e in store.evidence.elements(run_id, page=page) if e["kind"] == "table")
    company = lambda **extra: fact(table(6), source_kind="company_shariah_disclosure", **extra)
    # Heineken round 8: the company's "Other income" line was recorded as its total, raising a false 2.8 billion gap.
    assert "role must be total" in call("propose_income_fact", **company(amount="120", label="Company total", company_label="total"))["error"]
    wrong_row = call("propose_income_fact", **company(amount="120", label="Company total", role="total", company_label="total"))
    assert "on the row 'Shariah non-compliant: interest income', which is not a total" in wrong_row["error"]
    total = call("propose_income_fact", **company(amount="52,500", label="Group total income (company)", role="total", company_label="total"))
    assert total["fact_id"] == "F1"
    assert investigation.records(store, assessment_id, run_id, "income_fact")[0]["data"]["row_labels"] == ["Group total income"]
    # ...and a line from a table that does not call it non-compliant was recorded as the company's non-compliant income.
    profit_or_loss = call("propose_income_fact", **fact(table(1), amount="50,000", label="Revenue (company)", source_kind="company_shariah_disclosure",
                                                        company_label="non_compliant"))
    assert "does not call it non-compliant" in profit_or_loss["error"]
    assert call("propose_income_fact", **company(amount="120", label="Interest income (company)", company_label="non_compliant"))["fact_id"] == "F2"


class Busy:
    """Sends seven searches in one turn, then nothing."""
    def __init__(self):
        self.turns = 0

    def turn(self, content):
        self.turns += 1
        return [{"name": "search_evidence", "input": {"query": q}} for q in ("Revenue", "Other income", "Rental", "Interest", "Dividend", "Cinema", "Malls")] if self.turns == 1 else []


def test_calls_over_the_turn_limit_are_not_run_and_say_which_calls_ran(case):
    store, settings, assessment_id, run_id, call, value = case
    row = start_session(store, assessment_id, 2, run_id)
    assert agent_turn(store, settings, assessment_id, row["id"], Busy())
    run_tools(store, settings, assessment_id, row["id"])
    statuses = [c["status"] for c in investigation.calls(store, row["id"])]
    # Heineken round 9: nine calls in a turn, four dropped as "refused"; the next turns re-sent calls that had run.
    assert statuses == ["done"] * 5 + ["not_run"] * 2
    message = investigation.calls(store, row["id"])[5]["output"]["not_run"]
    assert "this was call 6 of 7" in message and "Calls 1-5 of turn 1 did run: do not send them again" in message
    assert investigation.refused_streak(store, row["id"]) == 0
    assert f"At most {investigation.MAX_CALLS_PER_TURN} tool calls run per turn" in investigation.SYSTEM


def test_a_heading_that_only_names_the_line_is_not_activity_evidence(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))
    heading = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "heading" and e["text"].startswith("28. Other income"))
    # Heineken round 9: "14. FINANCE INCOME" passed as a description because every heading did.
    refused = call("propose_classification", fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[heading])
    assert "does not describe the activity" in refused["error"] and "14. FINANCE INCOME" in refused["error"]
    assert call("propose_classification", fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.",
                evidence_ids=[heading, note(store, run_id)])["classification_id"] == "C1"
    headings = ("14. FINANCE INCOME", "13. REVENUE", "28. Other income (continued)", "Note 9: Interest income from fixed deposits with licensed banks")
    assert [investigation.describes(t, figures_allowed=True) for t in headings] == [False, False, False, True]
    assert investigation.describes("Note 9: Interest income from fixed deposits with licensed banks") is False     # a table line keeps the no-figures rule
    # The table holding the figure counts when the figure's own row describes it (Heineken: Note 14's
    # "Interest income received from deposits placed with licensed banks"), not when the row is a bare name.
    table = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "table")
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income"))                       # F2
    assert call("propose_classification", fact_id="F2", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[table])["classification_id"] == "C2"
    call("withdraw_proposal", record_id="C1", reason="Testing the rent line.")
    assert "does not describe the activity" in call("propose_classification", fact_id="F1", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[table])["error"]
    # Heineken round 9: Note 14's whole table was finance income's value evidence, and citing it was refused before its row was read.
    call("propose_income_fact", **fact(table, amount="120", label="Interest income (table)"))                     # F3, the table is the value
    assert call("propose_classification", fact_id="F3", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[table])["classification_id"] == "C3"
    call("propose_income_fact", **fact(table, amount="2,000", label="Rental income (table)"))                     # F4
    assert "does not describe the activity" in call("propose_classification", fact_id="F4", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[table])["error"]


def test_second_check_is_told_the_parts_add_up_to_the_company_total(case):
    from bursa.verification import SYSTEM, packet
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)                                     # audited parts: 50,000 + 2,150 + 350 = 52,500
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))     # F4
    check = packet(store, assessment_id, run_id)[0]["group_total_income_check"]
    # Heineken rounds 6-9: the second check kept asking whether finance income was already inside other income.
    assert check["computed_by"] == "code" and check["audited_parts_sum"] == "52500000"
    assert [(p["record_id"], p["fact_id"], p["component"]) for p in check["audited_parts"]] == [("D1", "F1", "revenue"), ("D2", "F2", "other_income"), ("D3", "F3", "share_of_profit")]
    assert check["company_stated_totals"] == [{"fact_id": "F4", "stated": "52500000", "matches_audited_parts": True}]
    call("withdraw_proposal", record_id="D3", reason="Testing a left-out line.")
    check = packet(store, assessment_id, run_id)[0]["group_total_income_check"]
    assert check["company_stated_totals"][0]["matches_audited_parts"] is False and check["income_lines_left_out_of_the_parts"] == ["F3"]
    assert "group_total_income_check is worked out by code" in SYSTEM


def test_the_company_total_is_never_asked_to_be_compared_by_hand(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))                  # F4
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company)", source_kind="company_shariah_disclosure",
                                       company_label="non_compliant"))                                                     # F5
    tasks = [t["task"] for t in investigation.to_do(store, assessment_id, run_id)]
    # Heineken round 10: the to_do list asked for the total to be compared, the tool refused it, and Haiku tried 15 times.
    assert not any(t.startswith("F4 ") for t in tasks) and any(t.startswith("F5 is from the company's own disclosure") for t in tasks)
    assert "compared automatically" in call("compare_with_disclosure", audited_fact_id="F1", disclosure_fact_id="F4")["error"]
    # Every comparison the list asks for is one the tool accepts.
    for task in tasks:
        if "run compare_with_disclosure" in task and task[0] == "F":
            assert not investigation.compared_automatically(next(r["data"] for r in investigation.records(store, assessment_id, run_id, "income_fact")
                                                                 if r["data"]["short_id"] == task.split()[0]))


def test_a_figure_must_be_in_the_currency_the_report_shows(case):
    store, settings, assessment_id, run_id, call, value = case
    # Heineken round 10: every RM'000 figure was recorded in euros.
    refused = call("propose_income_fact", **fact(value(7, "2,000"), currency="EUR"))
    assert "Currency EUR is not what the report shows" in refused["error"] and "show MYR" in refused["error"]
    assert call("propose_income_fact", **fact(value(7, "2,000"), currency="myr"))["fact_id"] == "F1"
    marks = lambda code, text: bool(re.search(investigation.CURRENCY_MARKS[code], text))
    assert marks("MYR", "Group - 2025 RM'000") and marks("MYR", "in Ringgit Malaysia") and not marks("MYR", "FORM 9") and not marks("MYR", "RMB")
    assert marks("EUR", "a €351 million plant") and marks("USD", "US$5") and not marks("SGD", "US$5") and marks("SGD", "S$5")


def test_rm_is_read_as_myr(case):
    """The 2026-12-16 live runs: Haiku wrote the report's own "RM" and every figure was refused as invalid
    arguments. RM is the ringgit's symbol, so it is recorded as MYR; the currency check still applies."""
    store, settings, assessment_id, run_id, call, value = case
    assert call("propose_income_fact", **fact(value(7, "2,000"), currency=" rm "))["fact_id"] == "F1"
    assert investigation.records(store, assessment_id, run_id, "income_fact")[0]["data"]["currency"] == "MYR"
    # The tool's schema is unchanged, so Haiku's request is unchanged.
    assert investigation.ProposeIncomeFact.model_json_schema()["properties"]["currency"] == {"maxLength": 3, "minLength": 3, "title": "Currency", "type": "string"}


def test_a_question_is_asked_once_while_it_is_open(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(7, "2,000")))                                                     # F1, unclassified
    ask = lambda **kw: call("record_question", why_it_matters="Needed to classify it.", **kw)
    assert ask(question="What earns the rental income?", fact_ids=["F1"])["question_id"] == "Q1"
    assert ask(question="Does the report show a share of profit?", components=["share_of_profit"])["question_id"] == "Q2"
    # Heineken round 10: the same two questions were asked five times.
    assert "Open question Q1 already asks about F1" in ask(question="Provide the composition of rental income.", fact_ids=["F1"])["error"]
    assert "Q2 already asks about share_of_profit" in ask(question="Confirm the share of profit.", components=["share_of_profit"])["error"]
    # A question that also asks about something new is allowed, and so is one asked again after the first is answered.
    assert ask(question="Rent and other income: what are they?", fact_ids=["F1"], components=["other_income"])["question_id"] == "Q3"
    call("update_question", question_id="Q2", status="unanswerable", answer="The report shows no share of profit.")
    assert ask(question="Is there a share of profit of joint ventures?", components=["share_of_profit"])["question_id"] == "Q4"


def test_a_question_about_the_disclosure_comes_after_its_figures(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    ask = lambda: call("record_question", question="Can the company's disclosure be matched?", why_it_matters="Cross-check.", about_disclosure=True)
    # Heineken round 11: the question was asked in turn 5, before the disclosure page was read, and the comparison never happened.
    refused = ask()
    assert "No figure from the company's own Shariah disclosure is recorded yet (page 6)" in refused["error"]
    assert any("own Shariah disclosure shows" in t["task"] and "page 6" in t["task"] and t["blocks_finish"] for t in investigation.to_do(store, assessment_id, run_id))
    # A page element is not a recorded figure: the refusal says so.
    element = value(6, "52,500")
    assert "That is an evidence ID. Record the figure first" in call("compare_with_disclosure", audited_fact_id="F1", disclosure_fact_id=element)["error"]
    call("propose_income_fact", **fact(element, amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))
    # Both figures the code checks come first (design decisions 11.20).
    assert "declared Shariah non-compliant income (company_label non_compliant" in ask()["error"]
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company)", source_kind="company_shariah_disclosure",
                                       company_label="non_compliant"))
    assert ask()["question_id"] == "Q1"
    assert not any("own Shariah disclosure" in t["task"] for t in investigation.to_do(store, assessment_id, run_id))


def test_a_disclosure_page_without_readable_figures_can_be_explained_by_a_question(case, monkeypatch):
    store, settings, assessment_id, run_id, call, value = case
    # No way out would be a dead end: nothing to record, and the question refused.
    assert investigation.disclosure_has_figures(store.evidence, run_id)
    monkeypatch.setattr(investigation, "disclosure_has_figures", lambda repository, run_id: False)
    assert call("record_question", question="The disclosure table on page 6 could not be read.", why_it_matters="Cross-check.", about_disclosure=True)["question_id"] == "Q1"
    assert not any("own Shariah disclosure" in t["task"] for t in investigation.to_do(store, assessment_id, run_id))


def test_second_check_sees_whole_tables_and_the_row_of_each_figure(case):
    from bursa.verification import packet
    store, settings, assessment_id, run_id, call, value = case
    table = next(e for e in store.evidence.elements(run_id, page=7) if e["kind"] == "table")
    call("propose_income_fact", **fact(table["id"], amount="120", label="Interest income"))                       # F1
    call("propose_income_fact", **fact(table["id"], amount="2,000", label="Rental income"))                       # F2
    call("propose_denominator", fact_id="F1", component="other_income", rationale="Note 28.")
    part = next(p for p in packet(store, assessment_id, run_id)[0]["proposals"] if p["record_id"] == "D1")
    # Heineken round 11: page 74's table was cut at 1,500 characters of padding, before the finance income line.
    assert part["figure"]["row_labels"] == ["Interest income from conventional deposits"]
    assert part["evidence"][0]["text"] == investigation.compact_table(table["text"]) and "  " not in part["evidence"][0]["text"]
    # Two rows of one table are two figures, not one counted twice.
    for fact_id in ("F1", "F2"):
        call("propose_classification", fact_id=fact_id, policy_id="SC-BI-INTEREST" if fact_id == "F1" else "SC-BI-NONCOMPLIANT-RENT",
             rationale="Interest on conventional deposits." if fact_id == "F1" else "Rent from a bar.", evidence_ids=[note(store, run_id), table["id"]])
    calc = investigation.provisional(store, assessment_id, run_id)
    assert len(calc["numerator_items"]) == 2 and not any("double counting" in i for i in calc["issues"])


def test_the_disclosure_is_compared_only_once_both_its_figures_are_recorded(case):
    store, settings, assessment_id, run_id, call, value = case
    disclosure_task = lambda: [t for t in investigation.to_do(store, assessment_id, run_id) if "own Shariah disclosure" in t["task"]]
    assert investigation.disclosure_parts(store.evidence, run_id) == {"total": [6], "non_compliant": [6]}
    # Heineken round 12: one company line matched an audited line, and that counted as comparing the disclosure. The company's
    # non-compliant total was never recorded, so the under-declared interest was not found.
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income"))                                   # F1
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company line)", source_kind="company_shariah_disclosure"))  # F2
    assert call("compare_with_disclosure", audited_fact_id="F1", disclosure_fact_id="F2")["status"] == "matched"
    calc = investigation.provisional(store, assessment_id, run_id)
    assert not calc["compared_with_disclosure"] and set(calc["disclosure_not_recorded"]) == {"total", "non_compliant"}
    [task] = disclosure_task()
    assert task["blocks_finish"] and "stated group total income" in task["task"] and "non-compliant income" in task["task"] and "page 6" in task["task"]
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))                       # F3
    [task] = disclosure_task()
    assert "non-compliant income" in task["task"] and "stated group total income" not in task["task"]
    assert any("not recorded: its declared Shariah non-compliant income" in i for i in investigation.provisional(store, assessment_id, run_id)["issues"])
    # In this table the company's interest line is its non-compliant total: the same figure is recorded once, so F2 is replaced.
    assert call("withdraw_proposal", record_id="F2", reason="It is the company's non-compliant total.")["also_withdrawn"] == ["K1"]
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Non-compliant income (company)", source_kind="company_shariah_disclosure",
                                       company_label="non_compliant"))                                                         # F4
    calc = investigation.provisional(store, assessment_id, run_id)
    assert calc["compared_with_disclosure"] and calc["disclosure_not_recorded"] == {} and calc["non_compliant_comparison"]["declared_fact_ids"] == ["F4"]
    assert disclosure_task() == []


def test_a_disclosure_figure_the_tools_refuse_can_be_explained_by_a_question(case):
    store, settings, assessment_id, run_id, call, value = case
    call("propose_income_fact", **fact(value(6, "52,500"), amount="52,500", label="Group total income (company)", role="total",
                                       source_kind="company_shariah_disclosure", company_label="total"))
    ask = lambda: call("record_question", question="The company's non-compliant total cannot be recorded.", why_it_matters="Cross-check.", about_disclosure=True)
    assert "not recorded yet" in ask()["error"]
    # The report shows it but it cannot be recorded: without a way out this would be a dead end.
    assert "error" in call("propose_income_fact", **fact(value(6, "120"), amount="121", label="Non-compliant income (company)",
                                                         source_kind="company_shariah_disclosure", company_label="non_compliant"))
    assert ask()["question_id"] == "Q1"
    assert not any("own Shariah disclosure" in t["task"] for t in investigation.to_do(store, assessment_id, run_id))


def test_a_table_of_years_and_nil_has_no_figure_to_record():
    assert not investigation.has_amount("Shariah Non-Compliant Activities | Group - 2025 RM '000 | Group - 2024 RM '000 / Nil | N/A | N/A")
    assert investigation.has_amount("Liquor | 2,798,448 | 2,796,791")


def test_withdrawing_a_figure_withdraws_what_rests_on_it(case):
    store, settings, assessment_id, run_id, call, value = case
    interest_line = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "cell" and e["text"] == "Interest income from conventional deposits")
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income"))                                   # F1
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company line)", source_kind="company_shariah_disclosure"))  # F2
    call("propose_classification", fact_id="F1", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[interest_line])
    call("propose_denominator", fact_id="F1", component="other_income", rationale="Group statement of profit or loss.")
    call("compare_with_disclosure", audited_fact_id="F1", disclosure_fact_id="F2")
    call("record_question", question="Is this interest earned on conventional deposits?", why_it_matters="Interest is non-compliant.", components=["share_of_profit"])
    # Heineken round 12: F4 was withdrawn as a duplicate and its classification C3 stayed live.
    out = call("withdraw_proposal", record_id="F1", reason="Duplicate of another figure.")
    assert out["also_withdrawn"] == ["C1", "D1", "K1"]
    status = {r["data"]["short_id"]: r for r in investigation.records(store, assessment_id, run_id)}
    for short_id in ("C1", "D1", "K1"):
        assert status[short_id]["status"] == "withdrawn" and status[short_id]["data"]["withdrawn_with"] == "F1"
        assert status[short_id]["data"]["withdrawn_reason"] == "Its figure F1 was withdrawn: Duplicate of another figure."
    assert status["F2"]["status"] == "proposed" and status["Q1"]["status"] == "open"


def _second_check_cannot_tell(store, assessment_id, run_id, short_id):
    """What the second check does when it cannot tell: the classification awaits a person's decision."""
    target = next(r for r in investigation.records(store, assessment_id, run_id) if r["data"]["short_id"] == short_id)
    with store.connect() as db:
        db.execute("UPDATE inv_records SET status='needs_review', data=? WHERE id=?",
                   (json.dumps({**target["data"], "review_reason": "Second check cannot tell: nothing shows what it is."}), target["id"]))


def test_under_declaration_keeps_settled_and_pending_classifications_apart(case):
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    _classify_denominator(call, store, run_id)
    interest_line = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "cell" and e["text"] == "Interest income from conventional deposits")
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income"))                                   # F4
    call("propose_classification", fact_id="F4", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[interest_line])  # C4
    call("propose_income_fact", **fact(value(7, "2,000")))                                                                         # F5
    call("propose_classification", fact_id="F5", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[note(store, run_id)])  # C5
    call("propose_income_fact", **fact(value(6, "120"), amount="120", label="Interest income (company)", source_kind="company_shariah_disclosure",
                                       company_label="non_compliant"))                                                         # F6
    nc = lambda: investigation.provisional(store, assessment_id, run_id)
    # All settled: one figure, as before.
    calc = nc()
    assert calc["non_compliant_comparison"]["awaiting_decision_fact_ids"] == [] and calc["non_compliant_comparison"]["difference_settled"] == "2000000"
    assert any("come to 2120000, 2000000 more. The company may be under-declaring" in i for i in calc["issues"])
    # Heineken round 13: 7,440 was reported as under-declared, but 6,430 of it awaited a decision. Settled and pending are shown apart.
    _second_check_cannot_tell(store, assessment_id, run_id, "C5")
    calc = nc()
    comparison = calc["non_compliant_comparison"]
    assert comparison["found_settled"] == "120000" and comparison["found"] == "2120000" and comparison["awaiting_decision_fact_ids"] == ["F5"]
    assert any("which covers the audited figures with settled classifications (120000). It is 2000000 less than the audited figures only if F5, "
               "awaiting a decision, is confirmed as non-compliant (2120000)." in i for i in calc["issues"])
    # Settled income already above the declaration: the firm difference comes first, the pending one after.
    _second_check_cannot_tell(store, assessment_id, run_id, "C4")
    call("withdraw_proposal", record_id="C5", reason="Checking the tenants.")
    call("propose_classification", fact_id="F5", policy_id="SC-BI-NONCOMPLIANT-RENT", rationale="Rent from a bar.", evidence_ids=[note(store, run_id)])
    calc = nc()
    assert calc["non_compliant_comparison"]["awaiting_decision_fact_ids"] == ["F4"]
    assert any("settled classifications come to 2000000, 1880000 more, and 2120000, 2000000 more, if F4, awaiting a decision, is confirmed" in i
               for i in calc["issues"])
