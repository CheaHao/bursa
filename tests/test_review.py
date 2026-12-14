"""M5: the reviewer's ledger, the reviewed Decimal calculation, frozen versions and replay."""
import json

import pytest
from fastapi.testclient import TestClient

from bursa import investigation, review, verification
from bursa.app import create_app
from bursa.coverage import HaikuReviewer
from bursa.settings import Settings
from pdf_fixtures import investigation_pdf
from test_evidence import Reviewer
from test_investigation import ScriptedInvestigator, SecondCheck, _classify_denominator, _denominator, case, wait  # noqa: F401  (case is a fixture)

WHY = "Checked against the PDF."


def d(subject, action, rationale=WHY, **extra):
    return {"subject": subject, "action": action, "rationale": rationale, **extra}


def split(*parts):
    return [{"policy_id": p, "share": s} for p, s in parts]


@pytest.fixture
def ledger(case):
    """Revenue 50,000, other income 2,150 and share of profit 350 (RM'000), each proposed as a group
    total income part and classified permissible: F1, F2, F3; D1-D3; C1-C3."""
    store, settings, assessment_id, run_id, call, value = case
    _denominator(call, value)
    _classify_denominator(call, store, run_id)

    def decide(*decisions):
        return review.decide(store, assessment_id, list(decisions), review.revision(store, assessment_id), 1)

    def result():
        return review.calculate(review.snapshot(store, assessment_id))
    return store, assessment_id, run_id, call, value, decide, result


def accept_all(decide, facts=("F1", "F2", "F3"), treatments=("F1", "F2", "F3")):
    decide(*[d(f"fact:{f}", "accept", "") for f in facts], *[d(f"treatment:{f}", "accept", "") for f in treatments])


def test_the_5_percent_test_is_strict_and_compares_before_rounding(ledger):
    store, assessment_id, run_id, call, value, decide, result = ledger
    accept_all(decide)
    assert result()["screening_result"] == "passes_business_income_screen" and result()["ratio_percent"] == "0.0000"
    # Group total income 52,500k; 5% is exactly 2,625k.
    decide(d("treatment:F1", "correct", "Part of revenue is from a licensed bar.", allocations=split(("SC-BI-ALCOHOL", "0.0525"), ("SC-BI-PERMISSIBLE", "0.9475"))))
    equal = result()
    assert (equal["screening_result"], equal["ratio_percent"], equal["below_benchmark"]) == ("fails_business_income_screen", "5.0000", False)
    assert equal["numerator"] == "2625000.0000" and equal["denominator"] == "52500000"
    # 2,624.99k is 4.99998%: shown as 5.0000% but below 5%, because the comparison is made before rounding.
    decide(d("treatment:F1", "correct", "Bar share measured more precisely.", allocations=split(("SC-BI-ALCOHOL", "0.0524998"), ("SC-BI-PERMISSIBLE", "0.9475002"))))
    below = result()
    assert (below["screening_result"], below["ratio_percent"], below["below_benchmark"]) == ("passes_business_income_screen", "5.0000", True)
    decide(d("treatment:F1", "correct", "Bar share is larger.", allocations=split(("SC-BI-ALCOHOL", "0.06"), ("SC-BI-PERMISSIBLE", "0.94"))))
    above = result()
    assert (above["screening_result"], above["ratio_percent"]) == ("fails_business_income_screen", "5.7143")
    # Every correction is kept with its reason; the latest one counts.
    corrections = [h for h in review.history(store, assessment_id) if h["subject"] == "treatment:F1" and h["action"] == "correct"]
    assert [c["rationale"] for c in corrections] == ["Part of revenue is from a licensed bar.", "Bar share measured more precisely.", "Bar share is larger."]


def _note28(call, value, store, run_id):
    """Note 28 (pages 7-8) breaks other income (F2) into rent F4, interest F5 and dividends F6."""
    from test_investigation import fact, note
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_income_fact", **fact(value(7, "120"), amount="120", label="Interest income from conventional deposits"))
    call("propose_income_fact", **fact(value(8, "30"), amount="30", label="Dividend income from quoted shares"))
    assert call("reconcile", total_fact_id="F2", component_fact_ids=["F4", "F5", "F6"])["status"] == "matched"
    interest_table = next(e["id"] for e in store.evidence.elements(run_id, page=7) if e["kind"] == "table")
    assert call("propose_classification", fact_id="F5", policy_id="SC-BI-INTEREST", rationale="Conventional deposit interest.", evidence_ids=[interest_table])["status"] == "proposed"
    return note(store, run_id)


def test_allocations_split_a_figure_and_a_total_is_not_assessed_twice(ledger):
    store, assessment_id, run_id, call, value, decide, result = ledger
    _note28(call, value, store, run_id)
    accept_all(decide, facts=("F1", "F2", "F3", "F4", "F5", "F6"), treatments=("F1", "F3", "F5"))
    decide(d("treatment:F4", "correct", "40% of rent is from cinema tenants (lease schedule).",
             allocations=split(("SC-BI-RENT-CINEMA-TENANT", "0.4"), ("SC-BI-PERMISSIBLE", "0.6"))),
           d("treatment:F6", "correct", "The quoted shares are not Shariah-compliant.", allocations=split(("SC-BI-NONCOMPLIANT-INVESTMENT", "1"))))
    # Other income (F2) is split into its Note 28 parts; its own permissible classification is not accepted.
    first = result()
    # The cinema-tenant policy's start date is unresolved, so it waits for confirmation: no pass yet,
    # but settled items (interest 120 + dividends 30) give 0.2857%, and 1.2762% with the cinema share.
    assert first["screening_result"] == "insufficient_evidence" and not first["blocking"]
    assert [u["id"] for u in first["undecided"]] == ["SC-BI-RENT-CINEMA-TENANT"]
    assert (first["settled_ratio_percent"], first["ratio_percent_if_undecided_non_compliant"]) == ("0.2857", "1.2762")
    decide(d("policy:SC-BI-RENT-CINEMA-TENANT", "applies", "SAC resolution of 7 May 2026 applies to FY2025 reports reviewed after it."))
    done = result()
    assert (done["screening_result"], done["ratio_percent"], done["numerator"]) == ("passes_business_income_screen", "1.2762", "670000.000")
    rent = next(i for i in done["numerator_items"] if i["fact_id"] == "F4")
    assert (rent["share"], rent["factor"], rent["assessed"]) == ("0.4", "0.65", "520000.000")
    # Accepting other income's own classification as well would assess the same income twice.
    decide(d("treatment:F2", "accept", ""))
    overlap = result()
    assert overlap["screening_result"] == "insufficient_evidence" and [b["kind"] for b in overlap["blocking"]] == ["overlap"]
    decide(d("treatment:F2", "reopen", ""))
    assert result()["screening_result"] == "passes_business_income_screen"


def test_shares_must_cover_the_whole_figure_and_decisions_are_checked(ledger):
    store, assessment_id, run_id, call, value, decide, result = ledger
    with pytest.raises(review.LedgerRejected, match="add up to 0.9"):
        decide(d("treatment:F1", "correct", allocations=split(("SC-BI-ALCOHOL", "0.4"), ("SC-BI-PERMISSIBLE", "0.5"))))
    with pytest.raises(review.LedgerRejected, match="not a classification policy"):
        decide(d("treatment:F1", "correct", allocations=split(("SC-BI-APPROVE-ALL", "1"))))
    with pytest.raises(review.LedgerRejected, match="needs a rationale"):
        decide(d("fact:F1", "reject", ""))
    with pytest.raises(review.LedgerRejected, match="not a live figure"):
        decide(d("fact:F99", "accept", ""))
    with pytest.raises(review.LedgerRejected, match="not a number"):
        decide(d("fact:F1", "correct", values={"amount": "fifty"}))
    with pytest.raises(review.StaleLedger):
        review.decide(store, assessment_id, [d("fact:F1", "accept", "")], 7, 1)
    assert review.revision(store, assessment_id) == 0     # nothing recorded: all or none


def test_insufficient_evidence_for_missing_inputs_and_unsettled_checks(ledger):
    store, assessment_id, run_id, call, value, decide, result = ledger
    unreviewed = result()
    assert unreviewed["screening_result"] == "insufficient_evidence"
    assert {b["id"] for b in unreviewed["blocking"] if b["kind"] == "fact"} == {"F1", "F2", "F3"}
    # Only the figures are listed: the empty parts of group total income and its zero total follow from them.
    assert {b["kind"] for b in unreviewed["blocking"]} == {"fact"}
    assert {c: v.get("waiting_for") for c, v in unreviewed["denominator_components"].items()} == {"revenue": ["F1"], "other_income": ["F2"], "share_of_profit": ["F3"]}
    assert "proposed as revenue in group total income" in next(b["text"] for b in unreviewed["blocking"] if b["id"] == "F1")
    accept_all(decide)
    # A part of group total income missing: rejected, then confirmed as not shown by the report.
    decide(d("fact:F3", "reject", "The associate is held for sale; no share of profit for this year."))
    missing = result()
    assert missing["screening_result"] == "insufficient_evidence" and [b["id"] for b in missing["blocking"]] == ["share_of_profit"]
    decide(d("component:share_of_profit", "confirm_absent", "The statement of profit or loss has no share of profit line."))
    assert result()["screening_result"] == "passes_business_income_screen" and result()["denominator"] == "52150000"
    # Mixed currencies and a non-positive group total income.
    decide(d("fact:F2", "correct", "Shown in USD in the note.", values={"currency": "USD"}))
    assert any(b["kind"] == "currency" for b in result()["blocking"])
    decide(d("fact:F2", "reopen", ""), d("fact:F2", "accept", ""), d("fact:F1", "correct", "Revenue is a loss in this restated figure.", values={"amount": "(52,150)"}))
    nonpositive = result()
    assert nonpositive["screening_result"] == "insufficient_evidence" and any(b["kind"] == "denominator" for b in nonpositive["blocking"])
    assert nonpositive["ratio_percent"] is None and nonpositive["settled_ratio_percent"] is None
    # Coverage gaps and an out-of-scope year, on the same snapshot (calculate is a pure function).
    decide(d("fact:F1", "accept", ""))
    snap = review.snapshot(store, assessment_id)
    snap["coverage"] = {**snap["coverage"], "complete": False, "pages_not_fully_read": [4, 5]}
    gap = review.calculate(snap)
    assert gap["screening_result"] == "insufficient_evidence" and gap["blocking"][0]["id"] == "coverage" and "2 pages were not fully read (4, 5)" in gap["blocking"][0]["text"]
    snap["acknowledgements"]["coverage"] = {"rationale": "Pages 4-5 are the directors' report; no income."}
    assert review.calculate(snap)["screening_result"] == "passes_business_income_screen"
    snap["assessment"]["fiscal_year_end"] = "2024-12-31"
    assert review.calculate(snap)["blocking"][0]["kind"] == "benchmark"


def test_a_fail_on_settled_items_stands_while_other_items_are_undecided(ledger):
    store, assessment_id, run_id, call, value, decide, result = ledger
    accept_all(decide, treatments=("F3",))
    decide(d("treatment:F1", "correct", "The group brews beer.", allocations=split(("SC-BI-ALCOHOL", "1"))))
    # Other income has no treatment: it can only add non-compliant income, and group total income is settled.
    fail = result()
    assert fail["screening_result"] == "fails_business_income_screen" and fail["ratio_percent"] is None
    assert (fail["settled_ratio_percent"], fail["undecided"][0]["id"]) == ("95.2381", "F2")
    assert "whatever they turn out to be" in fail["explanation"][-1]
    # The same undecided item with a permissible revenue cannot give a pass.
    decide(d("treatment:F1", "correct", "The group operates malls.", allocations=split(("SC-BI-PERMISSIBLE", "1"))))
    unsure = result()
    assert unsure["screening_result"] == "insufficient_evidence"
    assert (unsure["settled_ratio_percent"], unsure["ratio_percent_if_undecided_non_compliant"]) == ("0.0000", "4.0952")


def test_open_questions_and_contradictions_need_an_answer(ledger):
    store, assessment_id, run_id, call, value, decide, result = ledger
    accept_all(decide)
    call("record_contradiction", description="Revenue differs between the highlights and the statement.", fact_ids=["F1"])
    assert result()["blocking"][0]["id"] == "X1"
    decide(d("contradiction:X1", "close", "The highlights round to the nearest million; the statement is exact."))
    assert result()["screening_result"] == "passes_business_income_screen"
    from test_investigation import fact
    call("propose_income_fact", **fact(value(7, "2,000")))
    decide(d("fact:F4", "reject", "Already inside other income (F2)."))
    call("record_question", question="How much of rental income is rent from cinema tenants?", why_it_matters="65% of cinema-tenant rent is non-compliant.", fact_ids=["F4"])
    asked = result()
    assert asked["screening_result"] == "insufficient_evidence" and [u["id"] for u in asked["undecided"]] == ["Q1"] and not asked["blocking"]
    decide(d("question:Q1", "close", "Rent is inside other income, which is reviewed as a whole."))
    assert result()["screening_result"] == "passes_business_income_screen"


def test_total_and_part_both_in_group_total_income_is_double_counting(ledger):
    store, assessment_id, run_id, call, value, decide, result = ledger
    _note28(call, value, store, run_id)
    accept_all(decide, facts=("F1", "F2", "F3", "F5", "F6"), treatments=("F1", "F2", "F3"))
    decide(d("fact:F4", "correct", "Rent is its own line of group total income.", values={"component": "other_income"}))
    doubled = result()
    assert any(b["kind"] == "double_counting" and b["id"] == "F4" for b in doubled["blocking"])


def _pass_decisions():
    return [*(d(f"fact:F{i}", "accept", "") for i in range(1, 7)), d("treatment:F2", "accept", ""), d("treatment:F3", "accept", "Associate manages malls (page 2)."),
            d("treatment:F5", "accept", ""),
            d("treatment:F4", "correct", "40% of rent is from cinema tenants (lease schedule supplied by the company).",
              allocations=split(("SC-BI-RENT-CINEMA-TENANT", "0.4"), ("SC-BI-PERMISSIBLE", "0.6"))),
            d("treatment:F6", "correct", "The quoted shares are not Shariah-compliant.", allocations=split(("SC-BI-NONCOMPLIANT-INVESTMENT", "1"))),
            d("policy:SC-BI-RENT-CINEMA-TENANT", "applies", "Applies to this FY2025 report."),
            d("question:Q1", "close", "Company confirmed RM800k of the rent is from cinema tenants."),
            d("question:Q2", "close", "The quoted shares are not on the SC list.")]


def test_review_through_the_workflow_freezes_a_reproducible_calculation(tmp_path, monkeypatch):
    settings = Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", anthropic_api_key="", _env_file=None)
    reviewer = Reviewer()
    monkeypatch.setattr(HaikuReviewer, "review", lambda self, units: reviewer.review(units))
    monkeypatch.setattr(investigation, "HaikuInvestigator", ScriptedInvestigator)
    monkeypatch.setattr(verification, "ModelVerifier", SecondCheck)
    with TestClient(create_app(settings)) as client:
        assessment_id = client.post("/assessments", data={"issuer": "Review fixture", "fiscal_year_end": "2025-12-31"},
                                    files={"file": ("report.pdf", investigation_pdf())}).json()["id"]
        base = f"/assessments/{assessment_id}"
        client.post(f"{base}/run")
        paused = wait(client, assessment_id, "ready_for_review")
        brief = paused["pending_review"]["ledger"]
        assert (brief["revision"], brief["screening_result"], brief["ratio_percent"]) == (0, "insufficient_evidence", None) and brief["blocking"] >= 6
        start = client.get(f"{base}/ledger").json()
        assert start["revision"] == 0 and start["editable"] and start["preview"]["screening_result"] == "insufficient_evidence"
        assert {t["fact_id"]: t["proposal"]["policy_id"] if t["proposal"] else None for t in start["snapshot"]["treatments"]} == {
            "F1": None, "F2": "SC-BI-PERMISSIBLE", "F3": "SC-BI-PERMISSIBLE", "F4": None, "F5": "SC-BI-INTEREST", "F6": None}
        # Invalid and stale decisions are refused and change nothing.
        bad = client.post(f"{base}/ledger", json={"based_on_revision": 0, "decisions": [d("treatment:F4", "correct", allocations=split(("SC-BI-RENT-CINEMA-TENANT", "0.4")))]})
        assert bad.status_code == 422 and "add up to 0.4" in bad.json()["detail"]
        decided = client.post(f"{base}/ledger", json={"based_on_revision": 0, "decisions": _pass_decisions()}).json()
        assert decided["preview"]["screening_result"] == "passes_business_income_screen" and decided["preview"]["ratio_percent"] == "1.2762"
        assert "under-declaring" in decided["preview"]["warnings"][0]     # the company declares 120k; the reviewed figures show 670k
        assert client.post(f"{base}/ledger", json={"based_on_revision": 0, "decisions": [d("fact:F1", "accept", "")]}).status_code == 409
        # Accepting checks that the ledger is the one the reviewer saw.
        stale = {"request_id": "accept-1", "review_round": 1, "decision": "accept", "note": "", "ledger_revision": 3}
        assert client.post(f"{base}/review", json=stale).status_code == 409
        client.post(f"{base}/review", json={**stale, "request_id": "accept-2", "ledger_revision": decided["revision"]})
        done = wait(client, assessment_id, "completed")
        assert done["result"]["screening_result"] == "passes_business_income_screen" and done["result"]["ratio_percent"] == "1.2762"
        assert done["result"]["calculation_version"] == 1 and "not an overall Shariah classification" in done["result"]["scope_note"]
        first = client.get(f"{base}/calculations/1").json()
        assert first["snapshot"]["ledger_revision"] == decided["revision"] and first["trigger"] == "workflow"
        replayed = client.post(f"{base}/calculations/1/replay").json()
        assert replayed["matches"] and replayed["snapshot_intact"] and replayed["model_calls"] == 0 and replayed["differences"] == []

        # A correction after the frozen result creates version 2; version 1 is unchanged.
        later = client.post(f"{base}/ledger", json={"based_on_revision": decided["revision"], "decisions": [
            d("treatment:F4", "correct", "Company's later letter: 90% of rent is from cinema tenants.", allocations=split(("SC-BI-RENT-CINEMA-TENANT", "0.9"), ("SC-BI-PERMISSIBLE", "0.1")))]}).json()
        assert later["changed_since_latest"] and later["preview"]["ratio_percent"] == "2.5143"     # (120 + 2,000 x 0.9 x 0.65 + 30) / 52,500
        assert client.post(f"{base}/calculate", json={"based_on_revision": 0}).status_code == 409
        second = client.post(f"{base}/calculate", json={"based_on_revision": later["revision"]}).json()
        assert second["version"] == 2 and second["result"]["ratio_percent"] == "2.5143" and second["trigger"] == "recalculate"
        assert client.post(f"{base}/calculate", json={"based_on_revision": later["revision"]}).json()["version"] == 2     # nothing changed: same version
        assert client.get(f"{base}").json()["result"]["calculation_version"] == 2
        assert [c["ratio_percent"] for c in client.get(f"{base}/calculations").json()] == ["1.2762", "2.5143"]
        assert client.post(f"{base}/calculations/1/replay").json()["ratio_percent"] == "1.2762"
        history = [h for h in client.get(f"{base}/ledger").json()["history"] if h["subject"] == "treatment:F4"]
        assert [h["rationale"][:10] for h in history] == ["40% of ren", "Company's "]

        # A stored calculation that was changed no longer replays.
        store = client.app.state.store
        with store.connect() as db:
            row = db.execute("SELECT snapshot FROM calculations WHERE assessment_id=? AND version=1", (assessment_id,)).fetchone()
            tampered = json.loads(row[0])
            tampered["facts"][1]["reviewed"]["amount"] = "60000"
            db.execute("UPDATE calculations SET snapshot=? WHERE assessment_id=? AND version=1", (json.dumps(tampered), assessment_id))
        check = client.post(f"{base}/calculations/1/replay").json()
        assert not check["matches"] and not check["snapshot_intact"] and "ratio_percent" in check["differences"]
        names = {t["name"] for t in client.get(f"{base}/traces").json()}
        assert {"review_ledger_decision", "reviewed_calculation", "calculate_and_report"} <= names
