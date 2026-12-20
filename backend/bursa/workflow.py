# The LangGraph workflow: WHAT the steps are and in what order. runtime.py decides when it runs.
#
#   ingest_report -> prepare_evidence -> map_and_review_coverage -> investigate_income
#       -> human_review -> calculate_and_report
#   human_review can send the run back to investigate_income.
#
# State is checkpointed after each node, so a stopped run resumes where it left off.
import sqlite3
from contextlib import contextmanager
from typing import TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from bursa.models import ReviewDecision
from bursa.store import Store
from bursa.settings import Settings
from bursa.tracing import span, process_step


# What is passed between nodes and saved in the checkpoint. It holds ids and flags only; the evidence,
# ledger and findings live in the application database. total=False: every key is optional.
class AssessmentState(TypedDict, total=False):
    assessment_id: str
    stage: str
    review_round: int
    tools_round: int
    needs_tool: bool
    decision: str
    result: dict
    extraction_run_id: str
    coverage_run_id: str
    investigation_session_id: str
    investigation_open: bool


# The two factories let tests pass in a fake investigator and verifier, so no real model is called.
def build_graph(store: Store, checkpointer: SqliteSaver, settings=None, investigator_factory=None, verifier_factory=None):
    settings = settings or Settings()
    from bursa import investigation, review as reviewed, verification

    def make_investigator(assessment_id):
        factory = investigator_factory or investigation.HaikuInvestigator
        return factory(settings, store.evidence, assessment_id)

    def make_verifier(assessment_id):
        factory = verifier_factory or verification.ModelVerifier
        return factory(settings, store.evidence, assessment_id)

    # Wraps a node so its input, output and timing are recorded as a trace.
    def traced(name, function):
        def wrapped(state):
            record=store.get(state["assessment_id"])
            node_input={"state":dict(state),"document":{"assessment_id":record["id"],"sha256":record["sha256"],"version":record["document_version"],"filename":record["filename"],"metadata":record["metadata"]}}
            with span(store.evidence, state["assessment_id"], name, node_input) as observation:
                observation.step("node_started", {"mode": store.get(state["assessment_id"])["mode"]})
                result = function(state)
                observation.finish(result)
                return result
        return wrapped

    # "evidence" mode does the real work. "mock" mode (M1) only walks the graph with placeholders.
    def real(state):
        return store.get(state["assessment_id"])["mode"] == "evidence"
    # Records progress for the UI: an event and the current stage. per_round adds the review round to the
    # event key, so a second investigation logs its own events (a repeated key is ignored).
    def step(state, stage, message, *, per_round=False):
        assessment_id = state["assessment_id"]
        suffix = f":{state['review_round']}" if per_round else ""
        store.event(assessment_id, stage + suffix, stage, message)
        store.update(assessment_id, stage="investigate_income" if stage == "investigation_tools" else stage)
        return {"stage": stage}

    # Node 1: the PDF was already saved at upload; this only logs it.
    def ingest(state):
        return step(state, "ingest_report", "Original report registered; no extraction performed.")

    # Node 2: read the PDF into evidence items with page positions (Docling + pdfplumber, no model).
    def prepare(state):
        if real(state):
            from bursa.extraction import extract
            step(state, "prepare_evidence", "Extracting versioned evidence and source geometry.")
            run_id = extract(store, settings, state["assessment_id"])
            return {"stage": "prepare_evidence", "extraction_run_id": run_id}
        return step(state, "prepare_evidence", "Mock: evidence preparation placeholder. PDF content is not read.")

    # Node 3: the model's first pass over the evidence, in batches.
    def coverage(state):
        if real(state):
            from bursa.coverage import run_coverage
            step(state, "map_and_review_coverage", f"Reviewing every evidence element in bounded {settings.model_label} batches.")
            run_id = run_coverage(store, settings, state["assessment_id"], state["extraction_run_id"])
            return {"stage": "map_and_review_coverage", "coverage_run_id": run_id}
        return step(state, "map_and_review_coverage", "Mock: coverage placeholder; no claim of page coverage.")

    # Node 4 is the agent loop below: one model turn, which may request tool calls.
    def agent(state):
        if not real(state):
            step(state, "investigate_income", "Mock Agent: request placeholder inspection, then request review.", per_round=True)
            return {"needs_tool": state.get("tools_round", 0) < state["review_round"], "investigation_open": False}
        assessment_id = state["assessment_id"]
        step(state, "investigate_income", f"Investigator: {settings.model_label} chooses tools to find, check and classify income.", per_round=True)
        # The reviewer's note from the previous round becomes this round's instruction.
        record = store.get(assessment_id)
        prior = [r for r in store.reviews(assessment_id) if r["review_round"] == state["review_round"] - 1]
        instruction = prior[0]["payload"].get("note", "") if prior else ""
        session_row = investigation.start_session(store, assessment_id, state["review_round"], record["latest_extraction_id"], instruction)
        needs_tool = investigation.agent_turn(store, settings, assessment_id, session_row["id"], make_investigator(assessment_id))
        # needs_tool: there are calls to run. investigation_open: the model may take another turn.
        still_open = investigation.session(store, session_row["id"])["status"] == "running"
        return {"needs_tool": needs_tool, "investigation_open": still_open, "investigation_session_id": session_row["id"]}

    # Run the tool calls the model asked for (saved in the database, so a restart does not repeat finished ones).
    def tools(state):
        if not real(state):
            step(state, "investigation_tools", "Mock Tools: placeholder inspection returned; no financial facts generated.", per_round=True)
            return {"tools_round": state["review_round"], "needs_tool": False}
        investigation.run_tools(store, settings, state["assessment_id"], state["investigation_session_id"])
        return {"tools_round": state["review_round"], "needs_tool": False}

    # After the agent stops: a separate model call checks its proposals.
    def verify(state):
        step(state, "investigate_income", "Second check: a separate model reviews each classification and group total income part.", per_round=True)
        verification.verify_session(store, settings, state["assessment_id"], state["investigation_session_id"], make_verifier(state["assessment_id"]))
        return {"stage": "investigate_income"}

    # Edge from "agent": run its tools, take another turn, or stop (verify first in evidence mode).
    def route(state):
        if state["needs_tool"]:
            return "tools"
        if state.get("investigation_open"):
            return "agent"
        return "verify" if real(state) and state.get("investigation_session_id") else END

    # The inner graph:  agent <-> tools, then verify -> END.
    investigation_flow = StateGraph(AssessmentState)
    investigation_flow.add_node("agent", traced("investigator.agent", agent))
    investigation_flow.add_node("tools", traced("investigator.tools", tools))
    investigation_flow.add_node("verify", traced("investigator.verify", verify))
    investigation_flow.add_edge("verify", END)
    investigation_flow.add_edge(START, "agent")
    investigation_flow.add_conditional_edges("agent", route)
    investigation_flow.add_edge("tools", "agent")
    investigation_graph = investigation_flow.compile()

    # The inner graph runs as one node of the outer graph. Its limit allows a few graph steps per
    # model turn (bursa_investigator_max_turns) plus some spare.
    def investigate(state):
        # Case state is in SQLite, so a restarted node continues from the last saved turn.
        return investigation_graph.invoke(state, {"recursion_limit": settings.bursa_investigator_max_turns * 3 + 10})

    # Node 5: build what the reviewer needs to see, then pause for a person.
    def review(state):
        step(state, "human_review", "Waiting for a human workflow decision.", per_round=True)
        request = {
            "assessment_id": state["assessment_id"],
            "review_round": state["review_round"],
            "mode": "evidence" if real(state) else "mock",
            "message": "Review the workflow demonstration. Accept completes the mock; investigate runs another mock round.",
        }
        if real(state):
            session_row = investigation.session(store, state.get("investigation_session_id", "")) or {}
            status = session_row.get("status", "not_started")
            request["investigation"] = {"session_id": session_row.get("id"), "status": status, "turns": session_row.get("turns"),
                                        "paused_reason": session_row.get("paused_reason"), "summary": session_row.get("summary"),
                                        "second_check": next(({"status": r["status"], **{k: r["data"].get(k) for k in ("flagged", "checked", "error", "reason")}}
                                                              for r in investigation.records(store, state["assessment_id"], kind="verification_run")
                                                              if r["data"].get("session_id") == session_row.get("id")), None)}
            # A preview calculation of the ledger as it stands now. Nothing is frozen here.
            preview = reviewed.calculate(reviewed.snapshot(store, state["assessment_id"]))
            request["ledger"] = {"revision": preview["ledger_revision"], "screening_result": preview["screening_result"], "ratio_percent": preview["ratio_percent"],
                                 "settled_ratio_percent": preview["settled_ratio_percent"], "blocking": len(preview["blocking"]), "undecided": len(preview["undecided"])}
            request["message"] = {
                "ready_for_review": "The investigator has proposals ready. Decide on each figure and treatment in Review & result, then accept to freeze the reviewed calculation, or send it back with a note.",
                "needs_evidence": "The investigator is waiting for evidence the report does not contain. Check its questions and clarification drafts; send it back with a note, or accept to stop here.",
                "paused_turn_limit": "The investigator reached its turn limit. Review what it found so far, or send it back with a note to continue.",
                "paused_no_action": "The investigator stopped without choosing an action. Send it back with a note, or accept to stop here.",
                "paused_refused": "The investigator stopped because every call it made for several turns was refused. Review what it found so far, or send it back with a note.",
            }.get(status, "Investigation did not produce a session.")
        # interrupt() stops the graph here and saves it. On resume this node runs again from the top, and
        # interrupt() returns the submitted decision, so the code above must be safe to repeat.
        payload = interrupt(request)
        decision = ReviewDecision.model_validate(payload)
        # Reject a decision meant for another review round.
        if decision.review_round != state["review_round"]:
            raise ValueError("Review round does not match the checkpoint")
        resume_artifact=store.evidence.artifact(state["assessment_id"],"human_review_input",decision.model_dump())
        process_step(store.evidence,"review_resume_input_validated",{"input_artifact_id":resume_artifact,"review_round":decision.review_round,"request_id":decision.request_id})
        store.apply_review(state["assessment_id"], decision.model_dump())
        store.event(state["assessment_id"], f"review_applied:{decision.review_round}", "human_review", f"Human selected {decision.decision}.")
        # "investigate" starts a new round; "accept" goes on to the report.
        return {
            "decision": decision.decision,
            "review_round": state["review_round"] + (decision.decision == "investigate"),
        }

    # Node 6: freeze the reviewed figures as a calculation version.
    def report(state):
        if real(state):
            # Node 6 (M5): freeze the reviewed calculation. Repeat-safe: a restarted node returns the same version.
            step(state, "calculate_and_report", "Freezing the reviewed inputs and calculating the business-income ratio (Decimal, no model).")
            calc = reviewed.freeze(store, state["assessment_id"], "workflow", f"workflow:{state['review_round']}")
            return {"result": reviewed.result_summary(calc)}
        result = {
            "mode": "mock",
            "screening_result": "insufficient_evidence",
            "ratio": None,
            "message": "Workflow demonstration complete. Extraction, model investigation and financial screening are not implemented in M1.",
        }
        step(state, "calculate_and_report", "Mock complete; no ratio or compliance decision calculated.")
        return {"result": result}

    # Wire up the outer graph. The one conditional edge is the human's choice after review.
    graph = StateGraph(AssessmentState)
    graph.add_node("ingest_report", traced("ingest_report", ingest))
    graph.add_node("prepare_evidence", traced("prepare_evidence", prepare))
    graph.add_node("map_and_review_coverage", traced("map_and_review_coverage", coverage))
    graph.add_node("investigate_income", traced("investigate_income", investigate))
    graph.add_node("human_review", traced("human_review", review))
    graph.add_node("calculate_and_report", traced("calculate_and_report", report))
    graph.add_edge(START, "ingest_report")
    graph.add_edge("ingest_report", "prepare_evidence")
    graph.add_edge("prepare_evidence", "map_and_review_coverage")
    graph.add_edge("map_and_review_coverage", "investigate_income")
    graph.add_edge("investigate_income", "human_review")
    graph.add_conditional_edges("human_review", lambda state: "investigate_income" if state["decision"] == "investigate" else "calculate_and_report")
    graph.add_edge("calculate_and_report", END)
    return graph.compile(checkpointer=checkpointer)


# Builds the graph with a checkpointer on its own SQLite file, and closes the connection afterwards.
# WAL mode lets readers keep reading while the worker writes.
@contextmanager
def open_graph(store: Store, settings=None, investigator_factory=None, verifier_factory=None):
    connection = sqlite3.connect(store.data_dir / "checkpoints.sqlite3", check_same_thread=False, timeout=30)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        yield build_graph(store, SqliteSaver(connection), settings, investigator_factory, verifier_factory)
    finally:
        connection.close()
