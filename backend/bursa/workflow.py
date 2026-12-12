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


def build_graph(store: Store, checkpointer: SqliteSaver, settings=None):
    settings = settings or Settings()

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

    def real(state):
        return store.get(state["assessment_id"])["mode"] == "evidence"
    def step(state, stage, message, *, per_round=False):
        assessment_id = state["assessment_id"]
        suffix = f":{state['review_round']}" if per_round else ""
        store.event(assessment_id, stage + suffix, stage, message)
        store.update(assessment_id, stage="investigate_income" if stage == "investigation_tools" else stage)
        return {"stage": stage}

    def ingest(state):
        return step(state, "ingest_report", "Original report registered; no extraction performed.")

    def prepare(state):
        if real(state):
            from bursa.extraction import extract
            step(state, "prepare_evidence", "Extracting versioned evidence and source geometry.")
            run_id = extract(store, settings, state["assessment_id"])
            return {"stage": "prepare_evidence", "extraction_run_id": run_id}
        return step(state, "prepare_evidence", "Mock: evidence preparation placeholder. PDF content is not read.")

    def coverage(state):
        if real(state):
            from bursa.coverage import run_coverage
            step(state, "map_and_review_coverage", "Reviewing every evidence element in bounded Haiku batches.")
            run_id = run_coverage(store, settings, state["assessment_id"], state["extraction_run_id"])
            return {"stage": "map_and_review_coverage", "coverage_run_id": run_id}
        return step(state, "map_and_review_coverage", "Mock: coverage placeholder; no claim of page coverage.")

    def agent(state):
        step(state, "investigate_income", "Mock Agent: request placeholder inspection, then request review.", per_round=True)
        return {"needs_tool": state.get("tools_round", 0) < state["review_round"]}

    def tools(state):
        step(state, "investigation_tools", "Mock Tools: placeholder inspection returned; no financial facts generated.", per_round=True)
        return {"tools_round": state["review_round"], "needs_tool": False}

    investigation = StateGraph(AssessmentState)
    investigation.add_node("agent", traced("investigator.agent", agent))
    investigation.add_node("tools", traced("investigator.tools", tools))
    investigation.add_edge(START, "agent")
    investigation.add_conditional_edges("agent", lambda state: "tools" if state["needs_tool"] else END)
    investigation.add_edge("tools", "agent")
    investigation_graph = investigation.compile()

    def investigate(state):
        return investigation_graph.invoke(state)

    def review(state):
        step(state, "human_review", "Waiting for a human workflow decision.", per_round=True)
        payload = interrupt({
            "assessment_id": state["assessment_id"],
            "review_round": state["review_round"],
            "mode": "evidence" if real(state) else "mock",
            "message": "Extraction and first-pass coverage are available. Income investigation and financial calculation are not yet implemented; acceptance cannot produce a screening pass." if real(state) else "Review the workflow demonstration. Accept completes the mock; investigate runs another mock round.",
        })
        decision = ReviewDecision.model_validate(payload)
        if decision.review_round != state["review_round"]:
            raise ValueError("Review round does not match the checkpoint")
        resume_artifact=store.evidence.artifact(state["assessment_id"],"human_review_input",decision.model_dump())
        process_step(store.evidence,"review_resume_input_validated",{"input_artifact_id":resume_artifact,"review_round":decision.review_round,"request_id":decision.request_id})
        store.apply_review(state["assessment_id"], decision.model_dump())
        store.event(state["assessment_id"], f"review_applied:{decision.review_round}", "human_review", f"Human selected {decision.decision}.")
        return {
            "decision": decision.decision,
            "review_round": state["review_round"] + (decision.decision == "investigate"),
        }

    def report(state):
        result = {
            "mode": "evidence" if real(state) else "mock",
            "screening_result": "insufficient_evidence",
            "ratio": None,
            "message": "Evidence preparation and coverage review complete. Income investigation and financial screening remain unimplemented; no business-income ratio can be asserted." if real(state) else "Workflow demonstration complete. Extraction, model investigation and financial screening are not implemented in M1.",
        }
        step(state, "calculate_and_report", "Mock complete; no ratio or compliance decision calculated.")
        return {"result": result}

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


@contextmanager
def open_graph(store: Store, settings=None):
    connection = sqlite3.connect(store.data_dir / "checkpoints.sqlite3", check_same_thread=False, timeout=30)
    try:
        connection.execute("PRAGMA journal_mode=WAL")
        yield build_graph(store, SqliteSaver(connection), settings)
    finally:
        connection.close()
