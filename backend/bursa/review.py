"""Nodes 5 and 6 (M5): the reviewer's ledger and the reviewed business-income calculation.

The investigator's proposals are never edited. Every reviewer decision is a new row in
`review_ledger` (append-only), so each version and its rationale is kept; the current state of
an item is its latest decision. A calculation is built in two steps:

1. `snapshot()` reads the case and the ledger from the database into one plain dict: the
   reviewed figures (proposed and reviewed values), treatments, group total income mapping,
   policy texts, confirmations, acknowledgements and coverage. Nothing else is read later.
2. `calculate(snapshot)` is a pure function with Decimal arithmetic. No database, no model.

`freeze()` stores both with their SHA-256, as a numbered version. `replay()` recalculates a
stored snapshot and compares the result byte for byte. Changes after a frozen calculation create
a new version; earlier versions are never changed.
"""
import hashlib
import json
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from bursa import investigation
from bursa.investigation import AUDITED, COMPONENTS, SCALE, amount_value, ToolRejected
from bursa.policies import BY_ID as POLICY, CLASSIFYING, POLICY_SET
from bursa.store import now
from bursa.tracing import span

CALCULATION_VERSION = "reviewed-calc-v1"
BENCHMARK = "SC-BI-BENCHMARK"
DISPLAY = Decimal("0.0001")
ACTIONS = {
    "fact": {"accept", "correct", "reject", "reopen"},
    "treatment": {"accept", "correct", "reject", "reopen"},
    "component": {"confirm_absent", "reopen"},
    "policy": {"applies", "does_not_apply", "reopen"},
    "question": {"close", "reopen"},
    "contradiction": {"close", "reopen"},
    "check": {"acknowledge", "reopen"},
}
# Checks that need the reviewer's acknowledgement before they stop blocking a result.
CHECKS = {
    "coverage": "Parts of the report were not fully read or reviewed",
    "declared_more": "The company declares more non-compliant income than the reviewed figures show",
    "total_differs": "The company's stated group total income differs from the reviewed group total income",
}
NEEDS_RATIONALE = {"correct", "reject", "confirm_absent", "applies", "does_not_apply", "close", "acknowledge"}
RESULTS = {"passes_business_income_screen", "fails_business_income_screen", "insufficient_evidence"}


class LedgerRejected(Exception):
    """A reviewer decision that cannot be recorded; the message says why."""


class StaleLedger(Exception):
    """The ledger changed since the reviewer loaded it."""


def ensure_tables(store):
    investigation.ensure_tables(store)
    with store.connect() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS review_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT, assessment_id TEXT NOT NULL, run_id TEXT NOT NULL,
                subject TEXT NOT NULL, action TEXT NOT NULL, data TEXT NOT NULL, rationale TEXT NOT NULL,
                review_round INTEGER NOT NULL, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS review_ledger_subject ON review_ledger(assessment_id, run_id, subject);
            CREATE TABLE IF NOT EXISTS calculations (
                id TEXT PRIMARY KEY, assessment_id TEXT NOT NULL, version INTEGER NOT NULL,
                operation_key TEXT NOT NULL, trigger TEXT NOT NULL, ledger_revision INTEGER NOT NULL,
                calculation_version TEXT NOT NULL, screening_result TEXT NOT NULL, ratio_percent TEXT,
                snapshot TEXT NOT NULL, snapshot_sha256 TEXT NOT NULL, result TEXT NOT NULL, result_sha256 TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(assessment_id, version), UNIQUE(assessment_id, operation_key)
            );
        """)


def canonical(value):
    """The bytes that are hashed and compared: sorted keys, no whitespace, strings for decimals."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def sha(value):
    return hashlib.sha256(canonical(value)).hexdigest()


# ---------------------------------------------------------------- ledger

def revision(store, assessment_id):
    ensure_tables(store)
    with store.connect() as db:
        return db.execute("SELECT coalesce(max(id), 0) FROM review_ledger WHERE assessment_id=?", (assessment_id,)).fetchone()[0]


def history(store, assessment_id, run_id=None):
    ensure_tables(store)
    query, args = "SELECT * FROM review_ledger WHERE assessment_id=?", [assessment_id]
    if run_id:
        query += " AND run_id=?"
        args.append(run_id)
    with store.connect() as db:
        rows = db.execute(query + " ORDER BY id", args).fetchall()
    return [{**dict(r), "data": json.loads(r["data"])} for r in rows]


def current_decisions(store, assessment_id, run_id):
    """The latest decision for each subject; a reopened subject has none."""
    latest = {}
    for row in history(store, assessment_id, run_id):
        latest[row["subject"]] = row
    return {subject: row for subject, row in latest.items() if row["action"] != "reopen"}


def _live(store, assessment_id, run_id):
    rows = investigation.records(store, assessment_id, run_id, include_withdrawn=False)
    by_kind = {}
    for r in rows:
        by_kind.setdefault(r["kind"], []).append(r)
    return by_kind


def _decimal(text, what):
    try:
        value = Decimal(str(text).strip())
    except (InvalidOperation, ValueError):
        raise LedgerRejected(f"{what} {text!r} is not a number.") from None
    if not value.is_finite():
        raise LedgerRejected(f"{what} {text!r} is not a number.")
    return value


def _check_allocations(allocations):
    """A treatment splits a figure into parts, each with one policy; the parts add up to the whole figure exactly."""
    if not allocations:
        raise LedgerRejected("A corrected treatment needs at least one part (policy and share).")
    seen, total, out = set(), Decimal(0), []
    for part in allocations:
        policy_id = part.get("policy_id")
        if policy_id not in CLASSIFYING:
            raise LedgerRejected(f"{policy_id!r} is not a classification policy in {POLICY_SET}.")
        if policy_id in seen:
            raise LedgerRejected(f"{policy_id} appears twice; give each policy one share.")
        seen.add(policy_id)
        share = _decimal(part.get("share"), "Share")
        if not Decimal(0) < share <= Decimal(1):
            raise LedgerRejected(f"Share {part.get('share')} for {policy_id} must be more than 0 and at most 1.")
        total += share
        out.append({"policy_id": policy_id, "share": str(share)})
    if total != 1:
        raise LedgerRejected(f"The shares add up to {total}, not 1. Every part of the figure needs a policy (use SC-BI-PERMISSIBLE for the permissible part), "
                             "so nothing is counted twice or left out.")
    return out


def validate(store, assessment_id, run_id, decision, live):
    """Check one decision against the case. Returns the data stored with it."""
    subject, action = decision["subject"], decision["action"]
    kind, _, key = subject.partition(":")
    if kind not in ACTIONS or not key:
        raise LedgerRejected(f"Unknown subject {subject!r}. Use fact:F1, treatment:F1, component:share_of_profit, policy:<id>, question:Q1, contradiction:X1 or check:<name>.")
    if action not in ACTIONS[kind]:
        raise LedgerRejected(f"{action} is not a decision for {kind} (allowed: {', '.join(sorted(ACTIONS[kind]))}).")
    rationale = decision.get("rationale", "").strip()
    if action in NEEDS_RATIONALE and len(rationale) < 3:
        raise LedgerRejected(f"Say why ({action} on {subject} needs a rationale).")
    evidence_ids = decision.get("evidence_ids") or []
    for evidence_id in evidence_ids:
        try:
            element = store.evidence.evidence(assessment_id, evidence_id)
        except KeyError:
            raise LedgerRejected(f"Evidence ID {evidence_id} does not exist in this assessment.") from None
        if element["run_id"] != run_id:
            raise LedgerRejected(f"Evidence ID {evidence_id} is from an older extraction.")
    facts = {r["data"]["short_id"]: r["data"] for r in live.get("income_fact", [])}
    data = {"evidence_ids": evidence_ids}
    if kind in {"fact", "treatment"} and key not in facts:
        raise LedgerRejected(f"{key} is not a live figure in this case.")
    if kind == "fact" and action == "correct":
        values = decision.get("values") or {}
        unknown = set(values) - {"amount", "unit", "currency", "period", "scope", "component"}
        if unknown or not values:
            raise LedgerRejected("A corrected figure gives one or more of amount, unit, currency, period, scope and component.")
        clean = {}
        if "amount" in values:
            try:
                clean["amount"] = str(amount_value(str(values["amount"])))
            except ToolRejected as error:
                raise LedgerRejected(str(error)) from None
        if "unit" in values:
            if values["unit"] not in SCALE:
                raise LedgerRejected(f"Unit must be one of {', '.join(SCALE)}.")
            clean["unit"] = values["unit"]
        if "currency" in values:
            if not (isinstance(values["currency"], str) and len(values["currency"].strip()) == 3 and values["currency"].strip().isalpha()):
                raise LedgerRejected("Currency is a three-letter code such as MYR.")
            clean["currency"] = values["currency"].strip().upper()
        if "period" in values:
            if not (isinstance(values["period"], str) and 2 <= len(values["period"].strip()) <= 40):
                raise LedgerRejected("Period is a short label such as FY2025.")
            clean["period"] = values["period"].strip()
        if "scope" in values:
            if values["scope"] not in {"group", "company", "unknown"}:
                raise LedgerRejected("Scope is group, company or unknown.")
            clean["scope"] = values["scope"]
        if "component" in values:
            if values["component"] not in (*COMPONENTS, None):
                raise LedgerRejected(f"Component is one of {', '.join(COMPONENTS)}, or null for a figure that is not part of group total income.")
            if values["component"] and facts[key].get("source_kind") not in AUDITED:
                raise LedgerRejected(f"{key} is not from the audited statements or notes, so it cannot be part of group total income.")
            clean["component"] = values["component"]
        data["values"] = clean
    if kind == "treatment":
        fact = facts[key]
        if fact.get("source_kind") not in AUDITED:
            raise LedgerRejected(f"{key} is not an audited figure; only audited figures are treated in the calculation.")
        proposal = _classification(live, key)
        if action == "accept":
            if not proposal:
                raise LedgerRejected(f"{key} has no proposed classification to accept; correct it with a treatment of your own.")
            data["accepted"] = {"classification_id": proposal["data"]["short_id"], "policy_id": proposal["data"]["policy_id"]}
        if action == "correct":
            data["allocations"] = _check_allocations(decision.get("allocations") or [])
    if kind == "component" and key not in COMPONENTS:
        raise LedgerRejected(f"Component is one of {', '.join(COMPONENTS)}.")
    if kind == "policy":
        policy = POLICY.get(key)
        if not policy or not policy.get("requires_review"):
            raise LedgerRejected(f"{key} is not a policy whose applicability needs confirming.")
    if kind in {"question", "contradiction"}:
        record = next((r for r in live.get(kind, []) if r["data"]["short_id"] == key), None)
        if record is None:
            raise LedgerRejected(f"{key} is not a {kind} in this case.")
        if action == "close" and record["status"] != "open":
            raise LedgerRejected(f"{key} is not open.")
    if kind == "check" and key not in CHECKS:
        raise LedgerRejected(f"Unknown check {key!r} (checks: {', '.join(CHECKS)}).")
    return data


def decide(store, assessment_id, decisions, based_on_revision, review_round):
    """Record reviewer decisions, all or none. Refused if the ledger changed since based_on_revision."""
    ensure_tables(store)
    record = store.get(assessment_id)
    run_id = record["latest_extraction_id"]
    if not run_id:
        raise LedgerRejected("The report has not been extracted yet.")
    live = _live(store, assessment_id, run_id)
    prepared = [(d, validate(store, assessment_id, run_id, d, live)) for d in decisions]
    with span(store.evidence, assessment_id, "review_ledger_decision", {"based_on_revision": based_on_revision, "decisions": decisions}, "review") as observation:
        with store.connect() as db:
            current = db.execute("SELECT coalesce(max(id), 0) FROM review_ledger WHERE assessment_id=?", (assessment_id,)).fetchone()[0]
            if current != based_on_revision:
                raise StaleLedger(f"The review changed since you loaded it (revision {current}, you had {based_on_revision}). Refresh and try again.")
            ids = []
            for decision, data in prepared:
                cursor = db.execute("INSERT INTO review_ledger(assessment_id,run_id,subject,action,data,rationale,review_round,created_at) VALUES(?,?,?,?,?,?,?,?)",
                                    (assessment_id, run_id, decision["subject"], decision["action"], json.dumps(data), decision.get("rationale", "").strip(), review_round, now()))
                ids.append(cursor.lastrowid)
        observation.step("decisions_recorded", {"revisions": ids})
        observation.finish({"revisions": ids, "revision": ids[-1]})
    return ids[-1]


def _classification(live, fact_id):
    return next((r for r in live.get("classification", []) if r["data"]["fact_id"] == fact_id), None)


def _decision(row):
    return {"revision": row["id"], "action": row["action"], "rationale": row["rationale"], "review_round": row["review_round"],
            "created_at": row["created_at"], "evidence_ids": row["data"].get("evidence_ids", [])}


# ---------------------------------------------------------------- snapshot

def coverage_state(store, assessment_id):
    from bursa.coverage import coverage_summary
    summary = coverage_summary(store, assessment_id)
    run = summary["run"]
    pages = [p["page"] for p in summary["page_gaps"]]
    complete = bool(run and run["status"] == "completed" and not summary["pending_evidence_ids"] and not pages)
    return {"coverage_run_id": run["id"] if run else None, "status": run["status"] if run else "not_run",
            "unreviewed_elements": len(summary["pending_evidence_ids"]), "pages_not_fully_read": pages, "complete": complete}


def snapshot(store, assessment_id):
    """Everything the calculation uses, read once. calculate() needs nothing else."""
    ensure_tables(store)
    record = store.get(assessment_id)
    run_id = record["latest_extraction_id"]
    live = _live(store, assessment_id, run_id)
    decided = current_decisions(store, assessment_id, run_id)
    mapping = {r["data"]["fact_id"]: r for r in live.get("denominator", [])}
    facts = []
    for r in live.get("income_fact", []):
        d = r["data"]
        proposed = {k: d[k] for k in ("amount", "unit", "currency", "period", "scope")}
        proposed["component"] = mapping[d["short_id"]]["data"]["component"] if d["short_id"] in mapping else None
        row = decided.get(f"fact:{d['short_id']}")
        review = {"status": "unreviewed"}
        reviewed = dict(proposed)
        if row:
            review = {"status": {"accept": "accepted", "correct": "corrected", "reject": "rejected"}[row["action"]], **_decision(row)}
            if row["action"] == "correct":
                review["values"] = row["data"]["values"]
                reviewed.update(row["data"]["values"])
        facts.append({"id": d["short_id"], "label": d["label"], "source_kind": d.get("source_kind") or "not_recorded",
                      "company_label": d.get("company_label", "not_stated"), "role": d["role"],
                      "value_evidence_id": d["value_evidence_id"], "value_page": d["value_page"], "evidence_ids": d.get("evidence_ids", []),
                      "row_labels": d.get("row_labels", []), "proposal_status": r["status"],
                      "denominator_id": mapping[d["short_id"]]["data"]["short_id"] if d["short_id"] in mapping else None,
                      "proposed": proposed, "review": review, "reviewed": reviewed})
    treatments = []
    for f in facts:
        if f["source_kind"] not in AUDITED:
            continue
        proposal = _classification(live, f["id"])
        row = decided.get(f"treatment:{f['id']}")
        entry = {"fact_id": f["id"], "proposal": None, "review": {"status": "unreviewed"}, "allocations": None}
        if proposal:
            p = proposal["data"]
            entry["proposal"] = {"classification_id": p["short_id"], "policy_id": p["policy_id"], "status": proposal["status"],
                                 "review_reason": p.get("review_reason"), "rationale": p.get("rationale"), "evidence_ids": p.get("evidence_ids", []),
                                 "changed_by": p.get("changed_by"), "original_policy_id": p.get("original_policy_id")}
        if row and row["action"] == "accept":
            accepted = row["data"]["accepted"]
            if proposal and accepted["classification_id"] == proposal["data"]["short_id"]:
                entry["review"] = {"status": "accepted", **_decision(row), "classification_id": accepted["classification_id"]}
                entry["allocations"] = [{"policy_id": accepted["policy_id"], "share": "1"}]
            else:   # the proposal it accepted was withdrawn or replaced in a later round
                entry["review"] = {"status": "outdated", **_decision(row), "classification_id": accepted["classification_id"]}
        elif row and row["action"] == "correct":
            entry["review"] = {"status": "corrected", **_decision(row)}
            entry["allocations"] = row["data"]["allocations"]
        elif row and row["action"] == "reject":
            entry["review"] = {"status": "rejected", **_decision(row)}
        treatments.append(entry)
    used = {a["policy_id"] for t in treatments for a in (t["allocations"] or [])} | {t["proposal"]["policy_id"] for t in treatments if t["proposal"]}
    policies = {pid: POLICY[pid] for pid in sorted(used | {BENCHMARK, "SC-BI-DENOMINATOR"}) if pid in POLICY}
    applicability = {}
    for pid, policy in policies.items():
        if policy.get("requires_review"):
            row = decided.get(f"policy:{pid}")
            applicability[pid] = {"status": row["action"], **_decision(row)} if row else {"status": "unconfirmed"}

    def open_items(kind):
        out = []
        for r in live.get(kind, []):
            d = r["data"]
            row = decided.get(f"{kind}:{d['short_id']}")
            if r["status"] != "open" and not row:
                continue
            out.append({"id": d["short_id"], "text": d.get("question") or d.get("description"), "why": d.get("why_it_matters"),
                        "fact_ids": d.get("fact_ids", []), "components": d.get("components", []), "about_disclosure": bool(d.get("about_disclosure")),
                        "status": "closed" if row else "open", **({"closed": _decision(row)} if row else {})})
        return out
    acknowledgements = {k[len("check:"):]: _decision(row) for k, row in decided.items() if k.startswith("check:")}
    absent = {k[len("component:"):]: _decision(row) for k, row in decided.items() if k.startswith("component:")}
    return {"calculation_version": CALCULATION_VERSION, "policy_set": POLICY_SET,
            "assessment": {"id": assessment_id, "issuer": record["metadata"]["issuer"], "fiscal_year_end": record["metadata"]["fiscal_year_end"],
                           "document_sha256": record["sha256"], "document_version": record["document_version"]},
            "extraction_run_id": run_id, "ledger_revision": revision(store, assessment_id),
            "coverage": coverage_state(store, assessment_id),
            "policies": policies, "applicability": applicability,
            "facts": facts, "treatments": treatments, "components_absent": absent,
            "breakdowns": [{"id": r["data"]["short_id"], "total_fact_id": r["data"]["total_fact_id"], "component_fact_ids": r["data"]["component_fact_ids"]}
                           for r in live.get("reconciliation", [])],
            "questions": open_items("question"), "contradictions": open_items("contradiction"),
            "acknowledgements": acknowledgements}


# ---------------------------------------------------------------- calculation

def _fmt(value):
    """An amount for a sentence: thousands separators, no trailing zeros. Stored figures stay exact strings."""
    return f"{Decimal(value).normalize():,f}"


def _pct(numerator, denominator):
    return (numerator * 100 / denominator).quantize(DISPLAY, rounding=ROUND_HALF_UP)


def calculate(snap):
    """The reviewed business-income calculation. Pure: the same snapshot always gives the same result.

    blocking: no result at all (insufficient evidence). undecided: no pass, but a fail on settled
    items alone stands, because undecided items can only add non-compliant income while group total
    income is settled. The 5% test compares numerator x 100 with 5 x denominator, before rounding."""
    blocking, undecided, warnings = [], [], []
    policies = snap["policies"]
    benchmark = policies[BENCHMARK]
    threshold = Decimal(benchmark["threshold_percent"])
    facts = {f["id"]: f for f in snap["facts"]}
    value = lambda f: Decimal(f["reviewed"]["amount"]) * SCALE[f["reviewed"]["unit"]]
    included = {i: f for i, f in facts.items() if f["review"]["status"] in {"accepted", "corrected"}}

    fye = snap["assessment"]["fiscal_year_end"]
    if date.fromisoformat(str(fye)) < date.fromisoformat(benchmark["applies_from_fye"]):
        blocking.append({"kind": "benchmark", "id": BENCHMARK, "text": f"The financial year ends {fye}, before {benchmark['applies_from_fye']}: the single 5% benchmark does not apply "
                                                                         "and the historical method is not supported."})
    # A figure not yet decided is the one task; what follows from it (a missing part, a zero total, a
    # disclosure that cannot be compared yet) is not listed separately.
    undecided_facts = {f["id"]: f for f in snap["facts"] if f["source_kind"] in AUDITED and f["review"]["status"] == "unreviewed"}
    for f in undecided_facts.values():
        part = f" It is proposed as {f['proposed']['component'].replace('_', ' ')} in group total income." if f["proposed"]["component"] else ""
        blocking.append({"kind": "fact", "id": f["id"], "text": f"Decide on {f['id']} ({f['label']}): accept, correct or reject it.{part}"})

    # Group total income: audited figures mapped to a component, each counted once.
    mapped = {i: f for i, f in included.items() if f["reviewed"]["component"] and f["source_kind"] in AUDITED}
    breakdowns = snap["breakdowns"]
    parts_of = {}
    for b in breakdowns:
        parts_of.setdefault(b["total_fact_id"], set()).update(b["component_fact_ids"])

    def descendants(fact_id, seen=None):
        seen = set() if seen is None else seen
        for child in parts_of.get(fact_id, ()):
            if child not in seen:
                seen.add(child)
                descendants(child, seen)
        return seen
    for i in mapped:
        inside = descendants(i) & set(mapped)
        for j in sorted(inside):
            blocking.append({"kind": "double_counting", "id": j, "text": f"{j} ({facts[j]['label']}) is part of {i} ({facts[i]['label']}), and both are in group total income: "
                                                                          "it would be counted twice. Take one of them out of group total income."})
    seen_values = {}
    for i, f in mapped.items():
        key = (f["value_evidence_id"], value(f))
        if key in seen_values:
            blocking.append({"kind": "double_counting", "id": i, "text": f"{i} and {seen_values[key]} are the same amount from the same evidence: it would be counted twice."})
        seen_values.setdefault(key, i)
    denominator = sum((value(f) for f in mapped.values()), Decimal(0))
    components = {}
    for c in COMPONENTS:
        ids = sorted((i for i, f in mapped.items() if f["reviewed"]["component"] == c), key=lambda i: int(i[1:]))
        if ids:
            components[c] = {"status": "mapped", "fact_ids": ids, "amount": str(sum((value(mapped[i]) for i in ids), Decimal(0)))}
        elif c in snap["components_absent"]:
            components[c] = {"status": "confirmed_absent", "fact_ids": [], "amount": "0", "rationale": snap["components_absent"][c]["rationale"]}
        else:
            components[c] = {"status": "missing", "fact_ids": [], "amount": None}
            waiting = sorted((i for i, f in undecided_facts.items() if f["proposed"]["component"] == c), key=lambda i: int(i[1:]))
            if waiting:
                components[c]["waiting_for"] = waiting
            else:
                blocking.append({"kind": "component", "id": c, "text": f"No {c.replace('_', ' ')} in group total income: map the audited figure to it, or confirm the report shows none."})

    # Breakdowns that add up with the reviewed amounts (same currency, period and scope) split a figure into its parts.
    def matched_breakdown(fact_id):
        for b in breakdowns:
            if b["total_fact_id"] != fact_id or not all(c in included for c in b["component_fact_ids"]):
                continue
            total, parts = included[fact_id], [included[c] for c in b["component_fact_ids"]]
            same = all(p["reviewed"][k] == total["reviewed"][k] for p in parts for k in ("currency", "period", "scope"))
            if same and sum((value(p) for p in parts), Decimal(0)) == value(total):
                return b
        return None
    treatments = {t["fact_id"]: t for t in snap["treatments"]}
    applicability = snap["applicability"]
    numerator_items, reached = [], set()
    numerator = undecided_amount = Decimal(0)

    def has_treatment(fact_id):
        return bool(treatments.get(fact_id) and treatments[fact_id]["allocations"])

    def subtree_treated(fact_id):
        b = matched_breakdown(fact_id)
        return bool(b) and any(has_treatment(c) or subtree_treated(c) for c in b["component_fact_ids"])

    def assess(fact_id, path):
        nonlocal numerator, undecided_amount
        if fact_id in path:
            blocking.append({"kind": "breakdown", "id": fact_id, "text": f"{fact_id} is part of itself through its breakdowns."})
            return
        reached.add(fact_id)
        f = included[fact_id]
        b = matched_breakdown(fact_id)
        if has_treatment(fact_id):
            if subtree_treated(fact_id):
                treated = sorted(c for c in descendants(fact_id) if has_treatment(c))
                blocking.append({"kind": "overlap", "id": fact_id, "text": f"{fact_id} ({f['label']}) has a treatment, and so do its parts {', '.join(treated)}: "
                                                                            "the same income would be assessed twice. Reject the treatment of the total or of its parts."})
                return
            for part in treatments[fact_id]["allocations"]:
                policy = policies[part["policy_id"]]
                share, factor = Decimal(part["share"]), Decimal(policy["factor"])
                gross = value(f) * share
                if policy.get("requires_review") and applicability.get(part["policy_id"], {}).get("status") != "applies":
                    state = applicability.get(part["policy_id"], {}).get("status", "unconfirmed")
                    undecided.append({"kind": "applicability", "id": part["policy_id"], "fact_id": fact_id, "amount": str(gross * factor),
                                      "text": (f"{policy['title']} ({part['policy_id']}) is used for {fact_id} but you decided it does not apply: choose another treatment."
                                               if state == "does_not_apply" else
                                               f"Confirm whether {policy['title']} ({part['policy_id']}) applies to this report's period: {policy['note']}")})
                    undecided_amount += gross * factor
                    continue
                assessed = gross * factor
                numerator += assessed
                if factor != 0:
                    numerator_items.append({"fact_id": fact_id, "label": f["label"], "amount": str(value(f)), "currency": f["reviewed"]["currency"],
                                            "policy_id": part["policy_id"], "policy_title": policy["title"], "share": part["share"], "factor": policy["factor"],
                                            "assessed": str(assessed), "value_evidence_id": f["value_evidence_id"], "value_page": f["value_page"]})
            return
        if b:
            for child in b["component_fact_ids"]:
                assess(child, path | {fact_id})
            return
        t = treatments.get(fact_id)
        reason = {"rejected": "you rejected the proposed classification", "outdated": "the classification you accepted was replaced in a later round"}.get(
            t["review"]["status"] if t else "", "it has no accepted treatment")
        undecided.append({"kind": "treatment", "id": fact_id, "amount": str(value(f)), "text": f"Decide how {fact_id} ({f['label']}) is treated: {reason}."})
        undecided_amount += value(f)
    for i in sorted(mapped, key=lambda i: int(i[1:])):
        if not any(i in descendants(j) for j in mapped if j != i):
            assess(i, frozenset())

    # Accepted audited income that is not part of group total income, directly or as a reconciled part of a figure that is.
    inside_total = set(reached).union(*(descendants(i) for i in mapped))
    for i, f in sorted(included.items(), key=lambda kv: int(kv[0][1:])):
        if f["source_kind"] in AUDITED and i not in inside_total and (f["role"] == "component" or has_treatment(i)):
            blocking.append({"kind": "left_out", "id": i, "text": f"{i} ({f['label']}) is accepted income but not part of group total income: map it to a component, "
                                                                  "or reject it with the reason it is left out."})
    for i in reached:
        f = included[i]
        if f["reviewed"]["scope"] != "group":
            blocking.append({"kind": "scope", "id": i, "text": f"{i} ({f['label']}) has scope {f['reviewed']['scope']}; group total income uses group figures."})
    currencies = sorted({included[i]["reviewed"]["currency"] for i in reached})
    periods = sorted({included[i]["reviewed"]["period"] for i in reached})
    if len(currencies) > 1:
        blocking.append({"kind": "currency", "id": "currency", "text": f"Figures in more than one currency ({', '.join(currencies)})."})
    if len(periods) > 1:
        blocking.append({"kind": "period", "id": "period", "text": f"Figures from more than one period ({', '.join(periods)})."})
    if denominator <= 0 and not any(b["kind"] in {"fact", "component"} for b in blocking) and not any(c.get("waiting_for") for c in components.values()):
        blocking.append({"kind": "denominator", "id": "denominator", "text": f"Group total income is {_fmt(denominator)}, not positive: no ratio can be calculated."})

    # Questions and contradictions the investigator left open.
    for q in snap["questions"]:
        if q["status"] == "open":
            entry = {"kind": "question", "id": q["id"], "text": f"Answer question {q['id']}: {q['text']}"}
            # A question that is only about how figures or the company's disclosure are treated cannot change
            # group total income; anything else (a missing part, or no figure named) can.
            (undecided if (q["fact_ids"] or q["about_disclosure"]) and not q["components"] else blocking).append(entry)
    for x in snap["contradictions"]:
        if x["status"] == "open":
            blocking.append({"kind": "contradiction", "id": x["id"], "text": f"Resolve contradiction {x['id']}: {x['text']}"})

    # Coverage: unread pages or unreviewed elements may hide income.
    acks = snap["acknowledgements"]
    coverage = snap["coverage"]
    if not coverage["complete"] and "coverage" not in acks:
        gaps = []
        if coverage["status"] != "completed":
            gaps.append(f"the model review is {coverage['status'].replace('_', ' ')}")
        if coverage["unreviewed_elements"]:
            gaps.append(f"{coverage['unreviewed_elements']} extracted item(s) were not reviewed")
        if coverage["pages_not_fully_read"]:
            pages = coverage["pages_not_fully_read"]
            gaps.append(f"{len(pages)} pages were not fully read ({', '.join(map(str, pages[:12]))}{'…' if len(pages) > 12 else ''})")
        blocking.append({"kind": "check", "id": "coverage", "text": "Acknowledge the coverage gaps, saying why they cannot hold income: " + "; ".join(gaps) + "."})

    # The company's own disclosure, used one way only: it can make the screen stricter, never looser.
    disclosed = [f for f in included.values() if f["source_kind"] == "company_shariah_disclosure" and f["reviewed"]["scope"] != "company"]
    unreviewed_disclosed = [f for f in snap["facts"] if f["source_kind"] == "company_shariah_disclosure" and f["review"]["status"] == "unreviewed" and f["reviewed"]["scope"] != "company"]
    disclosed += unreviewed_disclosed   # used as recorded until the reviewer rejects or corrects them
    declared_ids = sorted((f["id"] for f in disclosed if f["company_label"] == "non_compliant"), key=lambda i: int(i[1:]))
    disclosure = None
    if declared_ids and not undecided_facts:
        declared = sum((value(facts[i]) for i in declared_ids), Decimal(0))
        disclosure = {"declared_fact_ids": declared_ids, "declared": str(declared), "found": str(numerator),
                      "direction": "matches" if declared == numerator else "company_declares_less" if declared < numerator else "company_declares_more"}
        if declared < numerator:
            warnings.append(f"The company declares {_fmt(declared)} as non-compliant income ({', '.join(declared_ids)}); the reviewed figures show {_fmt(numerator)}, "
                            f"{_fmt(numerator - declared)} more. The company may be under-declaring.")
        elif declared > numerator + undecided_amount and "declared_more" not in acks:   # undecided items might still explain it
            undecided.append({"kind": "check", "id": "declared_more", "text": f"The company itself declares {_fmt(declared)} as non-compliant income ({', '.join(declared_ids)}), "
                                                                               f"more than the {_fmt(numerator)} in the reviewed figures: an audited non-compliant line may be missing or treated as permissible. "
                                                                               "Find it, or acknowledge why the difference does not matter."})
    stated = [f for f in disclosed if f["company_label"] == "total" and f["role"] == "total"]
    total_check = None
    if stated and mapped and not undecided_facts:
        company_total = value(stated[0])
        total_check = {"fact_id": stated[0]["id"], "stated": str(company_total), "reviewed": str(denominator), "matches": company_total == denominator}
        if company_total != denominator and "total_differs" not in acks:
            blocking.append({"kind": "check", "id": "total_differs", "text": f"The company states group total income of {_fmt(company_total)} ({stated[0]['id']}); the reviewed parts add up to "
                                                                              f"{_fmt(denominator)}, a difference of {_fmt(company_total - denominator)}. Find the missing or extra line, or acknowledge why."})
    for t in snap["treatments"]:
        f = included.get(t["fact_id"])
        if f and t["allocations"] and any(Decimal(policies[a["policy_id"]]["factor"]) == 0 for a in t["allocations"]):
            if any(value(facts[i]) == value(f) and facts[i]["reviewed"]["period"] == f["reviewed"]["period"] for i in declared_ids):
                warnings.append(f"{t['fact_id']} ({f['label']}) is treated as permissible in part or in full, but the company itself lists the same amount as non-compliant.")

    # The result.
    ratio = lower = upper = None
    if blocking:
        result = "insufficient_evidence"
        if denominator > 0 and not any(b["kind"] in {"component", "denominator", "currency"} for b in blocking):
            lower, upper = _pct(numerator, denominator), _pct(numerator + undecided_amount, denominator)
    elif undecided:
        lower, upper = _pct(numerator, denominator), _pct(numerator + undecided_amount, denominator)
        result = "fails_business_income_screen" if numerator * 100 >= threshold * denominator else "insufficient_evidence"
    else:
        ratio = _pct(numerator, denominator)
        result = "passes_business_income_screen" if numerator * 100 < threshold * denominator else "fails_business_income_screen"
    below = None if ratio is None and result != "fails_business_income_screen" else numerator * 100 < threshold * denominator
    currency = currencies[0] if len(currencies) == 1 else None
    explanation = _explain(result, numerator, denominator, ratio, lower, upper, threshold, blocking, undecided, currency)
    return {"calculation_version": CALCULATION_VERSION, "policy_set": snap["policy_set"], "screening_result": result,
            "scope_note": "Business-income screen only. This is not an overall Shariah classification.",
            "formula": "assessed non-compliant income / group total income x 100, strictly below the benchmark",
            "benchmark": {"policy_id": BENCHMARK, "threshold_percent": benchmark["threshold_percent"], "comparison": "strictly below"},
            "currency": currency, "numerator": str(numerator), "denominator": str(denominator),
            "ratio_percent": str(ratio) if ratio is not None else None, "ratio_exact": f"{numerator} / {denominator}" if denominator > 0 else None,
            "below_benchmark": below, "settled_ratio_percent": str(lower) if lower is not None else None,
            "ratio_percent_if_undecided_non_compliant": str(upper) if upper is not None else None, "undecided_amount": str(undecided_amount),
            "numerator_items": numerator_items, "denominator_components": components,
            "denominator_items": [{"fact_id": i, "label": f["label"], "component": f["reviewed"]["component"], "amount": str(value(f)), "currency": f["reviewed"]["currency"],
                                   "value_evidence_id": f["value_evidence_id"], "value_page": f["value_page"]} for i, f in sorted(mapped.items(), key=lambda kv: int(kv[0][1:]))],
            "blocking": blocking, "undecided": undecided, "warnings": warnings,
            "disclosure_comparison": disclosure, "company_total_check": total_check, "coverage": coverage,
            "ledger_revision": snap["ledger_revision"], "explanation": explanation}


def _explain(result, numerator, denominator, ratio, lower, upper, threshold, blocking, undecided, currency):
    """Deterministic explanation sentences; no model writes the result."""
    money = lambda v: f"{currency + ' ' if currency else ''}{_fmt(v)}"
    if result == "passes_business_income_screen":
        return [f"Assessed non-compliant income of {money(numerator)} is {ratio}% of group total income of {money(denominator)}.",
                f"This is below the {threshold}% benchmark, so the company passes the business-income screen.",
                "Every figure, treatment and group total income part was reviewed; nothing is undecided."]
    if result == "fails_business_income_screen" and not undecided:
        return [f"Assessed non-compliant income of {money(numerator)} is {ratio}% of group total income of {money(denominator)}.",
                f"This is not below the {threshold}% benchmark, so the company fails the business-income screen."]
    if result == "fails_business_income_screen":
        return [f"Settled items alone give assessed non-compliant income of {money(numerator)}, {lower}% of group total income of {money(denominator)}.",
                f"That is already not below the {threshold}% benchmark. The {len(undecided)} undecided item(s) can only add non-compliant income, "
                "because group total income is settled, so the company fails the business-income screen whatever they turn out to be."]
    lines = []
    if blocking:
        lines.append(f"No result: {len(blocking)} item(s) must be settled before any ratio can be relied on.")
    if undecided:
        lines.append(f"No pass: {len(undecided)} item(s) are undecided" + (f"; settled items give {lower}%, and {upper}% if every undecided item were non-compliant." if lower is not None else "."))
    return lines


# ---------------------------------------------------------------- freezing and replay

def freeze(store, assessment_id, trigger, operation_key):
    """Store a calculation version: the snapshot, the result and both hashes. Repeat-safe by operation_key."""
    ensure_tables(store)
    with store.connect() as db:
        existing = db.execute("SELECT * FROM calculations WHERE assessment_id=? AND operation_key=?", (assessment_id, operation_key)).fetchone()
    if existing:
        return _calculation(existing)
    snap = snapshot(store, assessment_id)
    with span(store.evidence, assessment_id, "reviewed_calculation", {"trigger": trigger, "operation_key": operation_key, "snapshot": snap}, "calculation") as observation:
        result = calculate(snap)
        observation.step("calculated", {"screening_result": result["screening_result"], "ratio_percent": result["ratio_percent"],
                                        "blocking": len(result["blocking"]), "undecided": len(result["undecided"])})
        with store.connect() as db:
            version = db.execute("SELECT coalesce(max(version), 0) + 1 FROM calculations WHERE assessment_id=?", (assessment_id,)).fetchone()[0]
            db.execute("INSERT INTO calculations VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                f"{assessment_id}:calculation:{version}", assessment_id, version, operation_key, trigger, snap["ledger_revision"], CALCULATION_VERSION,
                result["screening_result"], result["ratio_percent"], canonical(snap).decode(), sha(snap), canonical(result).decode(), sha(result), now()))
        observation.finish({"version": version, "screening_result": result["screening_result"], "snapshot_sha256": sha(snap), "result_sha256": sha(result)})
    return calculation(store, assessment_id, version)


def _calculation(row):
    out = dict(row)
    out["snapshot"], out["result"] = json.loads(out["snapshot"]), json.loads(out["result"])
    return out


def calculation(store, assessment_id, version):
    ensure_tables(store)
    with store.connect() as db:
        row = db.execute("SELECT * FROM calculations WHERE assessment_id=? AND version=?", (assessment_id, version)).fetchone()
    if row is None:
        raise KeyError(version)
    return _calculation(row)


def calculations(store, assessment_id):
    ensure_tables(store)
    with store.connect() as db:
        rows = db.execute("SELECT id,version,trigger,ledger_revision,calculation_version,screening_result,ratio_percent,snapshot_sha256,result_sha256,created_at "
                          "FROM calculations WHERE assessment_id=? ORDER BY version", (assessment_id,)).fetchall()
    return [dict(r) for r in rows]


def replay(store, assessment_id, version):
    """Recalculate a stored version from its own snapshot (no database reads, no model) and compare."""
    stored = calculation(store, assessment_id, version)
    snapshot_intact = sha(stored["snapshot"]) == stored["snapshot_sha256"]
    recomputed = calculate(stored["snapshot"])
    matches = snapshot_intact and sha(recomputed) == stored["result_sha256"]
    differences = sorted(k for k in set(recomputed) | set(stored["result"]) if recomputed.get(k) != stored["result"].get(k))
    return {"version": version, "matches": matches, "snapshot_intact": snapshot_intact, "stored_result_sha256": stored["result_sha256"],
            "replayed_result_sha256": sha(recomputed), "differences": differences, "screening_result": recomputed["screening_result"],
            "ratio_percent": recomputed["ratio_percent"], "model_calls": 0}


def result_summary(calc):
    r = calc["result"]
    return {"mode": "evidence", "screening_result": r["screening_result"], "ratio": r["ratio_percent"], "ratio_percent": r["ratio_percent"],
            "settled_ratio_percent": r["settled_ratio_percent"], "numerator": r["numerator"], "denominator": r["denominator"], "currency": r["currency"],
            "calculation_version": calc["version"], "ledger_revision": calc["ledger_revision"], "result_sha256": calc["result_sha256"],
            "message": " ".join(r["explanation"]), "scope_note": r["scope_note"]}


# ---------------------------------------------------------------- reviewer view

def ledger_view(store, assessment_id):
    """The reviewer's workspace: the snapshot as it stands, what the result would be, the history and the frozen versions."""
    ensure_tables(store)
    record = store.get(assessment_id)
    if not record["latest_extraction_id"]:
        return {"available": False, "revision": revision(store, assessment_id)}
    snap = snapshot(store, assessment_id)
    versions = calculations(store, assessment_id)
    return {"available": True, "revision": snap["ledger_revision"], "editable": record["status"] in {"ready_for_review", "completed"},
            "status": record["status"], "snapshot": snap, "preview": calculate(snap),
            "history": history(store, assessment_id, record["latest_extraction_id"]),
            "calculations": versions, "latest_calculation": versions[-1] if versions else None,
            "changed_since_latest": bool(versions) and versions[-1]["ledger_revision"] != snap["ledger_revision"],
            "policy_choices": [{"id": p, "title": POLICY[p]["title"], "factor": POLICY[p]["factor"], "requires_review": POLICY[p]["requires_review"]}
                               for p in POLICY if p in CLASSIFYING],
            "checks": CHECKS}
