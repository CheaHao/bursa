"""M6: the run timeline and the assessment dossier (JSON and printable HTML).

Both are read from stored records only; nothing here calls a model or changes the case.

- `timeline()` summarises the traces: each workflow execution with its stage transitions and
  timings, model calls with tokens and estimated cost, tool calls and refusals, errors, and the
  model and prompt versions each execution used.
- `build()` assembles the dossier for one frozen calculation version: the result and its formula,
  itemised numerator and group total income with the evidence each item cites, the policy set,
  coverage, unresolved issues, the reviewer's decisions and the run record. It carries the stored
  snapshot and result, so `verify()` can reproduce the calculation from the file alone.
- `render_html()` turns a dossier into a self-contained, printable page. All wording is fixed
  templates; no model writes any of it.
"""
import html
import json
import sys
from collections import Counter, defaultdict
from decimal import Decimal

from bursa import investigation, review
from bursa.coverage import coverage_summary
from bursa.policies import POLICY_SET
from bursa.store import now

DOSSIER_VERSION = "dossier-v1"
OUTCOME = {"passes_business_income_screen": "Passes the business-income screen",
           "fails_business_income_screen": "Fails the business-income screen",
           "insufficient_evidence": "Insufficient evidence"}
STAGES = ["ingest_report", "prepare_evidence", "map_and_review_coverage", "investigate_income", "human_review", "calculate_and_report"]
MODEL_STEPS = {"haiku_coverage_batch": "Coverage review", "haiku_investigator_turn": "Investigator turns", "verifier_check": "Second check"}
TOKEN_FIELDS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
EVIDENCE_TEXT = 500
EVIDENCE_TABLE_TEXT = 1500     # tables are compacted first (no padding or separator rows), as in the reading log


class NoCalculation(Exception):
    """There is no frozen calculation to report on."""


# ---------------------------------------------------------------- timeline

def _usage():
    return {"calls": 0, "failed": 0, **{k: 0 for k in TOKEN_FIELDS}, "estimated_usd": 0.0}


def _add_usage(total, trace):
    total["calls"] += 1
    if trace["status"] not in {"completed", "running"}:
        total["failed"] += 1
    meta = trace["metadata"] or {}
    for key in TOKEN_FIELDS:
        value = meta.get(key)
        if isinstance(value, (int, float)):
            total[key] += int(value)
    if isinstance(meta.get("estimated_usd"), (int, float)):
        total["estimated_usd"] += float(meta["estimated_usd"])


def _round_usage(total):
    return {**total, "estimated_usd": round(total["estimated_usd"], 6)}


def timeline(store, assessment_id):
    """Stage transitions, timings, model and tool runs, refusals, errors, tokens and estimated cost."""
    traces = store.evidence.traces(assessment_id)
    by_id = {t["id"]: t for t in traces}

    def root(trace):
        seen = set()
        while trace["parent_id"] and trace["parent_id"] in by_id and trace["id"] not in seen:
            seen.add(trace["id"])
            trace = by_id[trace["parent_id"]]
        return trace

    roots = {t["id"]: root(t)["id"] for t in traces}
    executions, others = [], []
    per_root = defaultdict(lambda: {"usage": _usage(), "tools": 0, "refused": Counter(), "versions": Counter(), "errors": []})
    by_step = defaultdict(lambda: {"usage": _usage(), "models": Counter(), "prompt_versions": Counter()})
    total, tools, refused = _usage(), 0, Counter()
    failed_parents = {t["parent_id"] for t in traces if t["status"] in {"failed", "blocked", "interrupted"} and t["parent_id"]}
    errors = []
    for t in traces:
        bucket = per_root[roots[t["id"]]]
        meta = t["metadata"] or {}
        if t["category"] == "model":
            _add_usage(total, t)
            _add_usage(bucket["usage"], t)
            step = by_step[t["name"]]
            _add_usage(step["usage"], t)
            if meta.get("model"):
                step["models"][meta["model"]] += 1
            if meta.get("prompt_version"):
                step["prompt_versions"][meta["prompt_version"]] += 1
            if meta.get("model") or meta.get("prompt_version"):
                bucket["versions"][(t["name"], meta.get("model"), meta.get("prompt_version"))] += 1
        elif t["category"] == "tool":
            tools += 1
            bucket["tools"] += 1
            if meta.get("status") in {"rejected", "not_run"}:
                refused[t["name"]] += 1
                bucket["refused"][t["name"]] += 1
        # An error is reported once, where it started: a failed record none of whose children failed.
        if t["status"] in {"failed", "blocked", "interrupted"} and t["id"] not in failed_parents:
            entry = {"trace_id": t["id"], "name": t["name"], "category": t["category"], "status": t["status"], "error": t["error"],
                     "started_at": t["started_at"], "execution_id": roots[t["id"]]}
            errors.append(entry)
            bucket["errors"].append(entry)

    first = traces[0]["started_at"] if traces else None
    for t in traces:
        if t["parent_id"]:
            continue
        bucket = per_root[t["id"]]
        if t["name"] != "workflow_execution":
            others.append({"trace_id": t["id"], "name": t["name"], "category": t["category"], "status": t["status"],
                           "started_at": t["started_at"], "duration_ms": t["duration_ms"]})
            continue
        nodes = [{"trace_id": c["id"], "name": c["name"], "status": c["status"], "started_at": c["started_at"], "ended_at": c["ended_at"],
                  "duration_ms": c["duration_ms"], "error": c["error"]}
                 for c in traces if c["parent_id"] == t["id"] and c["category"] == "node"]
        own = bucket["errors"]
        executions.append({"trace_id": t["id"], "status": t["status"], "started_at": t["started_at"], "ended_at": t["ended_at"],
                           "duration_ms": t["duration_ms"], "nodes": nodes,
                           "stages": [n["name"] for n in nodes if n["name"] in STAGES],
                           "usage": _round_usage(bucket["usage"]), "tool_calls": bucket["tools"],
                           "tool_calls_refused": sum(bucket["refused"].values()), "refused_by_tool": dict(bucket["refused"].most_common()),
                           "versions": [{"step": s, "label": MODEL_STEPS.get(s, s), "model": m, "prompt_version": p, "calls": n}
                                        for (s, m, p), n in sorted(bucket["versions"].items(), key=lambda kv: (kv[0][0], str(kv[0][1]), str(kv[0][2])))],
                           "errors": own[:20], "error_count": len(own)})

    # Validation findings in the current investigation: refused tool calls with their reasons, and the second check's verdicts.
    record = store.get(assessment_id)
    findings = {"refused_calls": [], "second_check": {}}
    if record["mode"] == "evidence":
        investigation.ensure_tables(store)
        with store.connect() as db:
            latest = db.execute("SELECT id, round FROM inv_sessions WHERE assessment_id=? ORDER BY round DESC LIMIT 1", (assessment_id,)).fetchone()
        if latest:
            for call in investigation.calls(store, latest["id"]):
                if call["status"] in {"rejected", "not_run"}:
                    output = call["output"] or {}
                    findings["refused_calls"].append({"turn": call["turn"], "tool": call["name"], "status": call["status"],
                                                      "reason": str(output.get("error") or output.get("reason") or output)[:400]})
            findings["round"] = latest["round"]
        verdicts = [r for r in investigation.records(store, assessment_id, record["latest_extraction_id"], kind="verification")]
        findings["second_check"] = dict(Counter(r["status"] for r in verdicts))

    return {"assessment_id": assessment_id, "first_record_at": first,
            "totals": {**_round_usage(total), "model_calls": total["calls"], "model_calls_failed": total["failed"],
                       "tool_calls": tools, "tool_calls_refused": sum(refused.values()), "executions": len(executions), "errors": len(errors),
                       "workflow_ms": sum(e["duration_ms"] or 0 for e in executions)},
            "by_model_step": [{"name": name, "label": MODEL_STEPS.get(name, name), **_round_usage(s["usage"]),
                               "models": dict(s["models"]), "prompt_versions": dict(s["prompt_versions"])} for name, s in sorted(by_step.items())],
            "refused_by_tool": dict(refused.most_common()),
            "executions": executions, "other_records": others, "errors": errors[-50:], "validation": findings,
            "pricing_basis": "Each model call's cost as the LiteLLM gateway worked it out from its model price list; local Ollama "
                             "models cost nothing. Calls recorded before the gateway reported costs were estimated in the app at list "
                             "prices (Haiku 5.5: US$0.10 / 1M input, US$0.50 / 1M output). Check actual billing in the Anthropic Console; the gateway's "
                             "portal lists every call."}


# ---------------------------------------------------------------- dossier

def _evidence(store, assessment_id, evidence_id):
    try:
        element = store.evidence.evidence(assessment_id, evidence_id)
    except KeyError:
        return {"id": evidence_id, "missing": True}
    text = element.get("text") or ""
    if element.get("kind") in {"table", "cell"}:
        text = investigation.compact_table(text)
    limit = EVIDENCE_TABLE_TEXT if element.get("kind") in {"table", "cell"} else EVIDENCE_TEXT
    return {"id": evidence_id, "page": element.get("page"), "kind": element.get("kind"), "source": element.get("source"),
            "text": text[:limit], "truncated": len(text) > limit, "bbox": element.get("bbox"),
            "row_labels": element.get("row_labels"), "rationale": element.get("rationale")}


def _calculation_for(store, assessment_id, version):
    versions = review.calculations(store, assessment_id)
    if not versions:
        raise NoCalculation("No calculation has been frozen yet: accept the review in Review & result first.")
    if version is None:
        version = versions[-1]["version"]
    try:
        return review.calculation(store, assessment_id, version), versions
    except KeyError:
        raise NoCalculation(f"Calculation version {version} does not exist.") from None


def build(store, assessment_id, version=None):
    """The dossier for one frozen calculation version (the latest by default)."""
    calc, versions = _calculation_for(store, assessment_id, version)
    snap, result = calc["snapshot"], calc["result"]
    record = store.get(assessment_id)

    # Every evidence ID the case cites: figures, treatments and reviewer decisions.
    facts = {f["id"]: f for f in snap["facts"]}
    cited = []
    for f in snap["facts"]:
        cited += [f["value_evidence_id"], *f["evidence_ids"], *f["review"].get("evidence_ids", [])]
    for t in snap["treatments"]:
        cited += [*((t["proposal"] or {}).get("evidence_ids") or []), *t["review"].get("evidence_ids", [])]
    evidence = {}
    for evidence_id in cited:
        if evidence_id and evidence_id not in evidence:
            evidence[evidence_id] = _evidence(store, assessment_id, evidence_id)

    treatments = {t["fact_id"]: t for t in snap["treatments"]}
    figures = []
    for f in snap["facts"]:
        t = treatments.get(f["id"])
        figures.append({"id": f["id"], "label": f["label"], "source_kind": f["source_kind"], "company_label": f["company_label"], "role": f["role"],
                        "page": f["value_page"], "value_evidence_id": f["value_evidence_id"], "evidence_ids": f["evidence_ids"],
                        "proposed": f["proposed"], "reviewed": f["reviewed"], "decision": f["review"],
                        "treatment": None if t is None else {"proposed_policy_id": (t["proposal"] or {}).get("policy_id"),
                                                             "proposed_rationale": (t["proposal"] or {}).get("rationale"),
                                                             "changed_by_second_check": (t["proposal"] or {}).get("changed_by"),
                                                             "decision": t["review"], "allocations": t["allocations"]}})

    used = sorted(snap["policies"])
    policies = [{"id": pid, "title": p.get("title"), "kind": p.get("kind"), "rule": p.get("rule"), "factor": p.get("factor"),
                 "requires_review": bool(p.get("requires_review")), "source": p.get("source"), "note": p.get("note"),
                 "applicability": snap["applicability"].get(pid)} for pid in used for p in [snap["policies"][pid]]]

    summary = coverage_summary(store, assessment_id)
    run = summary["run"] or {}
    extraction = store.evidence.extraction(assessment_id, snap["extraction_run_id"]) or {}
    pages = extraction.get("pages", [])
    page_status = Counter(p["status"] for p in pages)

    sessions = []
    if record["mode"] == "evidence":
        investigation.ensure_tables(store)
        with store.connect() as db:
            sessions = [{"round": r["round"], "status": r["status"], "turns": r["turns"], "paused_reason": r["paused_reason"],
                         "summary": r["summary"], "reviewer_note": r["instruction"], "started_at": r["created_at"]}
                        for r in db.execute("SELECT * FROM inv_sessions WHERE assessment_id=? ORDER BY round", (assessment_id,))]
    verdicts = investigation.records(store, assessment_id, snap["extraction_run_id"], kind="verification")

    ledger = [{"revision": h["id"], "subject": h["subject"], "action": h["action"], "rationale": h["rationale"], "data": h["data"],
               "review_round": h["review_round"], "at": h["created_at"]}
              for h in review.history(store, assessment_id, snap["extraction_run_id"]) if h["id"] <= calc["ledger_revision"]]
    rounds = [{"round": r["review_round"], "decision": r["payload"].get("decision"), "note": r["payload"].get("note"),
               "ledger_revision": r["payload"].get("ledger_revision"), "at": r["created_at"]} for r in store.reviews(assessment_id)]

    run_record = timeline(store, assessment_id)
    replayed = review.replay(store, assessment_id, calc["version"])

    dossier = {
        "dossier_version": DOSSIER_VERSION,
        "generated_at": now(),
        "assessment": {"id": assessment_id, "issuer": record["metadata"]["issuer"], "fiscal_year_end": record["metadata"]["fiscal_year_end"],
                       "filename": record["filename"], "document_sha256": record["sha256"], "document_version": record["document_version"],
                       "status": record["status"], "review_round": record["review_round"]},
        "scope_note": result["scope_note"],
        "calculation": {"version": calc["version"], "trigger": calc["trigger"], "frozen_at": calc["created_at"], "ledger_revision": calc["ledger_revision"],
                        "calculation_version": calc["calculation_version"], "snapshot_sha256": calc["snapshot_sha256"], "result_sha256": calc["result_sha256"],
                        "is_latest": calc["version"] == versions[-1]["version"], "all_versions": [
                            {k: v[k] for k in ("version", "trigger", "ledger_revision", "screening_result", "ratio_percent", "result_sha256", "created_at")} for v in versions]},
        "result": {"screening_result": result["screening_result"], "outcome": OUTCOME[result["screening_result"]],
                   "ratio_percent": result["ratio_percent"], "ratio_exact": result["ratio_exact"], "below_benchmark": result["below_benchmark"],
                   "settled_ratio_percent": result["settled_ratio_percent"], "ratio_percent_if_undecided_non_compliant": result["ratio_percent_if_undecided_non_compliant"],
                   "numerator": result["numerator"], "denominator": result["denominator"], "currency": result["currency"],
                   "formula": result["formula"], "benchmark": result["benchmark"], "explanation": result["explanation"]},
        "numerator_items": result["numerator_items"],
        "group_total_income": {"components": result["denominator_components"], "items": result["denominator_items"]},
        "policies": {"policy_set": snap["policy_set"], "current_policy_set": POLICY_SET, "used": policies},
        "figures": figures,
        "unresolved": {"blocking": result["blocking"], "undecided": result["undecided"], "warnings": result["warnings"],
                       "questions": snap["questions"], "contradictions": snap["contradictions"]},
        "checks": {"disclosure_comparison": result["disclosure_comparison"], "company_total_check": result["company_total_check"],
                   "acknowledgements": snap["acknowledgements"], "components_absent": snap["components_absent"]},
        "coverage": {**snap["coverage"], "model": run.get("model"), "prompt_version": run.get("prompt_version"),
                     "total_elements": summary["total_elements"], "reviewed_elements": summary["reviewed_elements"],
                     "excluded_elements": summary["excluded_elements"], "page_gaps": [{"page": p["page"], "status": p["status"]} for p in summary["page_gaps"]]},
        "extraction": {"run_id": snap["extraction_run_id"], "backend": extraction.get("backend"), "status": extraction.get("status"),
                       "fingerprint": extraction.get("fingerprint"), "page_count": len(pages), "pages_by_status": dict(page_status),
                       "element_count": extraction.get("element_count"), "warnings": extraction.get("warnings", []),
                       "created_at": extraction.get("created_at"), "finished_at": extraction.get("finished_at")},
        "investigation": {"sessions": sessions, "second_check_verdicts": dict(Counter(v["status"] for v in verdicts))},
        "review_history": {"ledger": ledger, "review_rounds": rounds},
        "evidence": evidence,
        "run_record": {"totals": run_record["totals"], "by_model_step": run_record["by_model_step"], "pricing_basis": run_record["pricing_basis"],
                       "executions": [{k: e[k] for k in ("started_at", "status", "duration_ms", "stages", "versions", "usage", "tool_calls", "tool_calls_refused", "error_count")}
                                      for e in run_record["executions"]]},
        "replay": {k: replayed[k] for k in ("matches", "snapshot_intact", "replayed_result_sha256", "differences", "model_calls")},
        "reproduce": {"how": "Recalculate `snapshot` with the calculation version named in `calculation.calculation_version` and compare SHA-256 of the canonical JSON "
                             "(sorted keys, no spaces) with `calculation.snapshot_sha256` and `calculation.result_sha256`: python -m bursa.dossier verify <file>."},
        "snapshot": snap,
        "stored_result": result,
    }
    dossier["content_sha256"] = content_sha(dossier)
    return dossier


def content_sha(dossier):
    """A hash of the dossier's content, leaving out when it was generated (and the hash itself)."""
    return review.sha({k: v for k, v in dossier.items() if k not in {"generated_at", "content_sha256"}})


def verify(dossier):
    """Reproduce an exported dossier's calculation from the file alone: no database, no model."""
    calc = dossier["calculation"]
    problems = []
    if dossier.get("dossier_version") != DOSSIER_VERSION:
        problems.append(f"Unknown dossier version {dossier.get('dossier_version')!r}.")
    if calc["calculation_version"] != review.CALCULATION_VERSION:
        problems.append(f"Calculated with {calc['calculation_version']}; this code is {review.CALCULATION_VERSION}.")
    snapshot_intact = review.sha(dossier["snapshot"]) == calc["snapshot_sha256"]
    recomputed = review.calculate(dossier["snapshot"])
    result_matches = review.sha(recomputed) == calc["result_sha256"]
    stored_matches = review.sha(dossier["stored_result"]) == calc["result_sha256"]
    content_intact = dossier.get("content_sha256") == content_sha(dossier)
    if not snapshot_intact:
        problems.append("The snapshot differs from the one that was frozen.")
    if not stored_matches:
        problems.append("The stored result differs from the one that was frozen.")
    if not result_matches:
        problems.append("Recalculating the snapshot gives a different result.")
    if not content_intact:
        problems.append("The dossier was changed after it was exported (content hash differs).")
    return {"reproduced": snapshot_intact and result_matches and stored_matches, "content_intact": content_intact,
            "snapshot_intact": snapshot_intact, "result_matches": result_matches, "stored_result_matches": stored_matches,
            "screening_result": recomputed["screening_result"], "ratio_percent": recomputed["ratio_percent"], "model_calls": 0, "problems": problems}


# ---------------------------------------------------------------- printable HTML

def _e(value):
    return html.escape("" if value is None else str(value))


def _money(value, currency=None):
    if value is None:
        return "–"
    try:
        text = review._fmt(Decimal(str(value)))
    except Exception:
        return _e(value)
    return _e(f"{currency} {text}" if currency else text)


def _pct(value):
    return "–" if value is None else _e(f"{value}%")


def _table(headers, rows, cls=""):
    head = "".join(f"<th>{_e(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    if not rows:
        body = f'<tr><td colspan="{len(headers)}" class="none">None.</td></tr>'
    return f'<table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _ev(dossier, evidence_id):
    item = dossier["evidence"].get(evidence_id) or {}
    if not evidence_id:
        return "–"
    page = f"p. {item['page']}" if item.get("page") else "missing"
    return f'<a href="#ev-{_e(evidence_id)}">{_e(page)}</a>'


def _decision(d):
    if not d or d.get("status") == "unreviewed":
        return '<span class="tag open">Undecided</span>'
    words = {"accepted": "Accepted", "corrected": "Corrected", "rejected": "Rejected", "outdated": "Outdated"}
    reason = f'<div class="why">{_e(d.get("rationale"))}</div>' if d.get("rationale") else ""
    return f'<span class="tag {_e(d.get("status"))}">{_e(words.get(d.get("status"), d.get("status")))}</span>{reason}'


def _version_key(text):
    """investigator-v2 before investigator-v10."""
    head, _, number = str(text).rpartition("-v")
    return (head, int(number)) if number.isdigit() else (str(text), 0)


def _allocations(allocations):
    if not allocations:
        return "–"
    return "<br>".join(f"{_e(a['policy_id'])} × {_e(a['share'])}" for a in allocations)


def render_html(dossier):
    """A self-contained printable page. Fixed wording only."""
    a, r, c = dossier["assessment"], dossier["result"], dossier["calculation"]
    cur = r["currency"]
    tone = {"passes_business_income_screen": "pass", "fails_business_income_screen": "fail"}.get(r["screening_result"], "insufficient")
    headline = r["outcome"] + (f": {r['ratio_percent']}%" if r["ratio_percent"] else "")
    if not r["ratio_percent"] and r["settled_ratio_percent"]:
        headline += f" (settled items: {r['settled_ratio_percent']}%)"

    numerator = _table(["Figure", "Page", "Amount", "Policy", "Share", "Factor", "Assessed"], [
        [f"{_e(i['fact_id'])} {_e(i['label'])}", _ev(dossier, i["value_evidence_id"]), _money(i["amount"], i["currency"]),
         f"{_e(i['policy_title'])}<div class='why'>{_e(i['policy_id'])}</div>", _e(i["share"]), _e(i["factor"]), _money(i["assessed"], i["currency"])]
        for i in dossier["numerator_items"]], "num")
    components = dossier["group_total_income"]["components"]
    gti = _table(["Part", "Status", "Figures", "Amount"], [
        [_e(name.replace("_", " ").capitalize()), _e({"mapped": "Mapped", "confirmed_absent": "Confirmed not shown", "missing": "Missing"}.get(v["status"], v["status"]))
         + (f"<div class='why'>{_e(v.get('rationale'))}</div>" if v.get("rationale") else ""),
         _e(", ".join(v.get("fact_ids") or v.get("waiting_for") or [])), _money(v.get("amount"), cur)]
        for name, v in components.items()], "num")
    figures = _table(["Figure", "Source", "Page", "Proposed", "Reviewed", "Decision", "Treatment", "Treatment decision"], [
        [f"{_e(f['id'])} {_e(f['label'])}", _e(f["source_kind"].replace("_", " ")), _ev(dossier, f["value_evidence_id"]),
         f"{_money(f['proposed']['amount'])} {_e(f['proposed']['unit'])} {_e(f['proposed']['currency'])}<div class='why'>{_e(f['proposed']['period'])}, {_e(f['proposed']['scope'])}, {_e(f['proposed']['component'] or 'not in total')}</div>",
         f"{_money(f['reviewed']['amount'])} {_e(f['reviewed']['unit'])} {_e(f['reviewed']['currency'])}<div class='why'>{_e(f['reviewed']['period'])}, {_e(f['reviewed']['scope'])}, {_e(f['reviewed']['component'] or 'not in total')}</div>",
         _decision(f["decision"]),
         "–" if not f["treatment"] else (_e(f["treatment"]["proposed_policy_id"] or "none proposed") + (f"<div class='why'>{_e(f['treatment']['proposed_rationale'])}</div>" if f["treatment"]["proposed_rationale"] else "")),
         "–" if not f["treatment"] else _decision(f["treatment"]["decision"]) + f"<div>{_allocations(f['treatment']['allocations'])}</div>"]
        for f in dossier["figures"]], "figures")

    u = dossier["unresolved"]
    unresolved_rows = [[_e("Blocks any result"), _e(b["text"])] for b in u["blocking"]] + \
                      [[_e("Prevents a pass"), _e(x["text"])] for x in u["undecided"]] + \
                      [[_e("Warning"), _e(w)] for w in u["warnings"]]
    closed = [[_e(q["id"]), _e(q["text"]), _e(q.get("closed", {}).get("rationale") or "Open")] for q in [*u["questions"], *u["contradictions"]]]

    checks = dossier["checks"]
    disclosure = checks["disclosure_comparison"]
    if disclosure:
        direction = {"matches": "The two agree.", "company_declares_less": "The company declares less than the reviewed figures show.",
                     "company_declares_more": "The company declares more than the reviewed figures show."}.get(disclosure["direction"], "")
        disclosure_text = (f"The company's own Shariah disclosure declares {_money(disclosure['declared'], cur)} of non-compliant income "
                           f"({_e(', '.join(disclosure['declared_fact_ids']))}); the reviewed figures assess {_money(disclosure['found'], cur)}. {_e(direction)}")
    else:
        disclosure_text = "No declared non-compliant income from the company's own disclosure was compared."
    total = checks["company_total_check"]
    if total:
        disclosure_text += (f" The company states group total income of {_money(total['stated'], cur)} ({_e(total['fact_id'])}); the reviewed parts add up to "
                            f"{_money(total['reviewed'], cur)}{': they match.' if total['matches'] else '.'}")
    acks = _table(["Check", "Reason given"], [[_e(k.replace("_", " ")), _e(v.get("rationale"))] for k, v in checks["acknowledgements"].items()])

    pol = _table(["Policy", "Rule", "Factor", "Applicability"], [
        [f"{_e(p['title'])}<div class='why'>{_e(p['id'])} · {_e(p['source'])}</div>", _e(p["rule"]), _e(p["factor"] if p["factor"] is not None else "–"),
         ("Needs confirmation: " + _e((p["applicability"] or {}).get("status", "unconfirmed")).replace("_", " ")
          + (f"<div class='why'>{_e((p['applicability'] or {}).get('rationale'))}</div>" if (p["applicability"] or {}).get("rationale") else ""))
         if p["requires_review"] else "Settled"] for p in dossier["policies"]["used"]])

    cov, ext = dossier["coverage"], dossier["extraction"]
    coverage = (f"<p>Extraction {_e(ext['backend'])} read {_e(ext['page_count'])} pages into {_e(ext['element_count'])} elements "
                f"({_e(', '.join(f'{k}: {v}' for k, v in sorted(ext['pages_by_status'].items())))}). "
                f"Model review ({_e(cov.get('model'))}, {_e(cov.get('prompt_version'))}, {_e(cov['status'])}) reviewed {_e(cov['reviewed_elements'])} of "
                f"{_e(cov['total_elements'])} text units; {_e(cov['excluded_elements'])} were set aside as duplicates or page furniture; "
                f"{_e(cov['unreviewed_elements'])} were not reviewed.</p>"
                + (f"<p>Pages not fully read: {_e(', '.join(str(p['page']) for p in cov['page_gaps']))}.</p>" if cov["page_gaps"] else "<p>Every page was read.</p>")
                + ("<p>Coverage complete.</p>" if cov["complete"] else
                   f"<p>Coverage incomplete; reviewer's reason: {_e(((checks['acknowledgements'].get('coverage') or {}).get('rationale') or 'not acknowledged').rstrip('.'))}.</p>"))
    for w in ext["warnings"]:
        coverage += f"<p class='why'>Extraction warning: {_e(w if isinstance(w, str) else json.dumps(w))}</p>"

    inv = dossier["investigation"]
    sessions = _table(["Round", "Status", "Turns", "Summary", "Reviewer's note"], [
        [_e(s["round"]), _e(s["status"]), _e(s["turns"]), _e((s["summary"] or s["paused_reason"] or "")[:600]), _e(s["reviewer_note"] or "")] for s in inv["sessions"]])
    verdicts = ", ".join(f"{k}: {v}" for k, v in sorted(inv["second_check_verdicts"].items())) or "none"

    hist = dossier["review_history"]
    ledger = _table(["Rev.", "Item", "Decision", "Reason", "Round", "Time"], [
        [_e(h["revision"]), _e(h["subject"]), _e(h["action"].replace("_", " ")), _e(h["rationale"] or "") + (f"<div>{_allocations(h['data'].get('allocations'))}</div>" if h["data"].get("allocations") else "")
         + (f"<div class='why'>{_e(json.dumps(h['data']['values']))}</div>" if h["data"].get("values") else ""), _e(h["review_round"]), _e(h["at"][:19].replace("T", " "))]
        for h in hist["ledger"]], "ledger")
    rounds = _table(["Round", "Decision", "Note", "Time"], [[_e(x["round"]), _e(x["decision"]), _e(x["note"] or ""), _e((x["at"] or "")[:19].replace("T", " "))] for x in hist["review_rounds"]])
    versions = _table(["Version", "Outcome", "Ratio", "Ledger revision", "Frozen", "Result SHA-256"], [
        [_e(v["version"]), _e(OUTCOME.get(v["screening_result"], v["screening_result"])), _pct(v["ratio_percent"]), _e(v["ledger_revision"]),
         _e(v["created_at"][:19].replace("T", " ")), f"<code>{_e(v['result_sha256'][:16])}…</code>"] for v in c["all_versions"]])

    evidence = "".join(
        f'<div class="ev" id="ev-{_e(k)}"><div class="evh">p. {_e(v.get("page", "?"))} · {_e(v.get("kind", "missing"))} · <code>{_e(k)}</code></div>'
        f'<div class="evt">{_e(v.get("text", "Evidence record not found."))}{"…" if v.get("truncated") else ""}</div></div>'
        for k, v in sorted(dossier["evidence"].items(), key=lambda kv: ((kv[1].get("page") or 0), kv[0])))

    run = dossier["run_record"]
    totals = run["totals"]
    usage = _table(["Step", "Calls", "Failed", "Input tokens", "Output tokens", "Estimated US$", "Models and prompt versions"], [
        [_e(s["label"]), _e(s["calls"]), _e(s["failed"]), _e(f"{s['input_tokens']:,}"), _e(f"{s['output_tokens']:,}"), _e(f"{s['estimated_usd']:.4f}"),
         _e(", ".join(s["models"])) + f"<div class='why'>{_e(', '.join(f'{v} ({n})' for v, n in sorted(s['prompt_versions'].items(), key=lambda kv: _version_key(kv[0]))))}</div>"]
        for s in run["by_model_step"]], "usage")
    rp = dossier["replay"]

    explanation = "".join(f"<p>{_e(line)}</p>" for line in r["explanation"])
    ratio_line = (f"{_money(r['numerator'], cur)} ÷ {_money(r['denominator'], cur)} × 100 = {_pct(r['ratio_percent'])}" if r["ratio_percent"]
                  else f"Settled items: {_pct(r['settled_ratio_percent'])}; if every undecided item were non-compliant: {_pct(r['ratio_percent_if_undecided_non_compliant'])}"
                  if r["settled_ratio_percent"] else "No ratio: see the items below that must be settled first.")
    later = "" if c["is_latest"] else '<p class="banner">A later calculation version exists for this assessment. This dossier reports version ' + _e(c["version"]) + ".</p>"

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{_e(a['issuer'])}: business-income screening dossier, version {_e(c['version'])}</title>
<style>
@page {{ size: A4; margin: 16mm 14mm; }}
* {{ box-sizing: border-box; }}
body {{ font: 10.5pt/1.45 "Segoe UI", system-ui, sans-serif; color: #1c2230; margin: 0 auto; max-width: 980px; padding: 28px; background: #fff; }}
h1 {{ font: 600 20pt/1.2 Georgia, "Times New Roman", serif; margin: 0 0 4px; }}
h2 {{ font: 600 13pt/1.3 Georgia, "Times New Roman", serif; margin: 26px 0 8px; padding-bottom: 4px; border-bottom: 1px solid #c9ced8; break-after: avoid; }}
p {{ margin: 6px 0; }}
.meta {{ color: #556070; }}
.outcome {{ margin: 18px 0; padding: 14px 18px; border-left: 6px solid; background: #f6f7f9; }}
.outcome.pass {{ border-color: #1f7a4d; }} .outcome.fail {{ border-color: #b3261e; }} .outcome.insufficient {{ border-color: #a86b00; }}
.outcome strong {{ font: 600 16pt/1.3 Georgia, serif; display: block; }}
.banner {{ background: #fff4d6; padding: 8px 12px; }}
table {{ width: 100%; border-collapse: collapse; margin: 6px 0 4px; font-size: 9.5pt; }}
th, td {{ text-align: left; vertical-align: top; padding: 5px 6px; border-bottom: 1px solid #e3e6eb; }}
th {{ font-weight: 600; color: #3a4456; border-bottom: 1.5px solid #9aa3b2; }}
tr {{ break-inside: avoid; }}
table.usage td:nth-child(n+2):nth-child(-n+6), table.usage th:nth-child(n+2):nth-child(-n+6) {{ text-align: right; white-space: nowrap; }}
table.num td:nth-last-child(-n+1), table.num th:nth-last-child(-n+1) {{ text-align: right; white-space: nowrap; }}
td.none {{ color: #7a8494; }}
.why {{ color: #5a6474; font-size: 8.8pt; }}
.tag {{ font-weight: 600; }} .tag.open {{ color: #a86b00; }} .tag.rejected {{ color: #b3261e; }} .tag.outdated {{ color: #a86b00; }}
code {{ font: 8.5pt Consolas, monospace; word-break: break-all; }}
.ev {{ border-bottom: 1px solid #e3e6eb; padding: 5px 0; break-inside: avoid; }}
.evh {{ font-size: 8.8pt; color: #556070; }} .evt {{ white-space: pre-wrap; font-size: 9pt; }}
dl {{ display: grid; grid-template-columns: max-content 1fr; gap: 3px 14px; margin: 6px 0; }} dt {{ color: #556070; }} dd {{ margin: 0; }}
@media print {{ body {{ padding: 0; max-width: none; }} a {{ color: inherit; text-decoration: none; }} .noprint {{ display: none; }} }}
</style></head><body>
<p class="noprint meta">Print this page or save it as PDF from the browser. The matching JSON file holds the same dossier and can be re-checked with <code>python -m bursa.dossier verify</code>.</p>
<h1>{_e(a['issuer'])}</h1>
<p class="meta">Business-income screening dossier · financial year ended {_e(a['fiscal_year_end'])} · report {_e(a['filename'])} · calculation version {_e(c['version'])}, frozen {_e(c['frozen_at'][:19].replace('T', ' '))}</p>
{later}
<div class="outcome {tone}"><strong>{_e(headline)}</strong>{explanation}<p class="why">{_e(dossier['scope_note'])}</p></div>

<h2>Calculation</h2>
<dl><dt>Formula</dt><dd>{_e(r['formula'])}</dd>
<dt>Benchmark</dt><dd>{_e(r['benchmark']['threshold_percent'])}%, {_e(r['benchmark']['comparison'])} ({_e(r['benchmark']['policy_id'])}); compared before rounding</dd>
<dt>Result</dt><dd>{ratio_line}</dd>
<dt>Exact ratio</dt><dd>{_e(r['ratio_exact'] or '–')}</dd>
<dt>Policy set</dt><dd>{_e(dossier['policies']['policy_set'])}</dd>
<dt>Calculation</dt><dd>{_e(c['calculation_version'])}, ledger revision {_e(c['ledger_revision'])}, trigger {_e(c['trigger'])}</dd></dl>

<h2>Non-compliant income (numerator)</h2>
{numerator}
<p>Total assessed: <strong>{_money(r['numerator'], cur)}</strong></p>

<h2>Group total income (denominator)</h2>
{gti}
<p>Total: <strong>{_money(r['denominator'], cur)}</strong></p>

<h2>Unresolved issues and warnings</h2>
{_table(["Effect", "Item"], unresolved_rows)}
<h3>Questions and contradictions</h3>
{_table(["Item", "Text", "Reviewer's answer"], closed)}

<h2>Checks against the company's own figures</h2>
<p>{disclosure_text}</p>
{acks}

<h2>Every figure and the reviewer's decision</h2>
{figures}

<h2>Policies applied</h2>
{pol}

<h2>Coverage of the report</h2>
{coverage}

<h2>Investigation</h2>
{sessions}
<p>Second check verdicts on the current case: {_e(verdicts)}.</p>

<h2>Review history</h2>
<h3>Decisions (ledger, up to revision {_e(c['ledger_revision'])})</h3>
{ledger}
<h3>Review rounds</h3>
{rounds}
<h3>Calculation versions</h3>
{versions}

<h2>Evidence cited</h2>
{evidence or '<p>None.</p>'}

<h2>Run record</h2>
<p>{_e(totals['executions'])} workflow executions; {_e(totals['model_calls'])} model calls ({_e(totals['model_calls_failed'])} failed),
{_e(f"{totals['input_tokens']:,}")} input and {_e(f"{totals['output_tokens']:,}")} output tokens, estimated US${_e(f"{totals['estimated_usd']:.4f}")};
{_e(totals['tool_calls'])} investigator tool calls ({_e(totals['tool_calls_refused'])} refused).</p>
{usage}
<p class="why">{_e(run['pricing_basis'])} Totals cover every run recorded for this assessment, including earlier rounds.</p>

<h2>Reproduction</h2>
<dl><dt>Document SHA-256</dt><dd><code>{_e(a['document_sha256'])}</code></dd>
<dt>Snapshot SHA-256</dt><dd><code>{_e(c['snapshot_sha256'])}</code></dd>
<dt>Result SHA-256</dt><dd><code>{_e(c['result_sha256'])}</code></dd>
<dt>Replay at export</dt><dd>{'Identical result, no model calls' if rp['matches'] else 'Does not match: ' + _e(', '.join(rp['differences']) or 'snapshot changed')}</dd>
<dt>Dossier</dt><dd>{_e(dossier['dossier_version'])}, content SHA-256 <code>{_e(dossier['content_sha256'])}</code>, generated {_e(dossier['generated_at'][:19].replace('T', ' '))}</dd></dl>
</body></html>"""


def main(argv=None):
    """python -m bursa.dossier verify <dossier.json>: reproduce an exported calculation without the database or a model."""
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "verify":
        print("Usage: python -m bursa.dossier verify <dossier.json>", file=sys.stderr)
        return 2
    with open(argv[1], encoding="utf-8") as handle:
        outcome = verify(json.load(handle))
    print(json.dumps(outcome, indent=2))
    return 0 if outcome["reproduced"] and outcome["content_intact"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
