# The runtime decides WHEN the workflow runs and records what happened; workflow.py defines WHAT the steps are.
# The API calls this class. It guards the assessment's state, runs one job at a time on a background thread, and
# turns the graph's checkpoint into a status the UI can show. It makes no judgement about income.
import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Lock

from langgraph.types import Command

from bursa.models import ReviewDecision
from bursa.store import Store
from bursa.workflow import open_graph
from bursa.settings import Settings
from bursa.coverage import ModelNotConfigured
from bursa.tracing import safe_error, span

logger = logging.getLogger(__name__)


# A request that does not fit the assessment's current state (the API answers with a conflict error).
class Conflict(Exception):
    pass


class Runtime:
    def __init__(self, store: Store, settings=None):
        self.store = store
        self.settings = settings or Settings()
        # The lock makes "check the state, then change it" one step, so two requests cannot both start a run.
        # One worker thread and active_id together mean only one assessment is processed at a time.
        self.lock = Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bursa-worker")
        self.active_id = None
        # Anything still marked "running" was cut off by the last shutdown: mark it "interrupted".
        # It is not rerun by itself; the user presses Run, and it resumes from its checkpoint.
        self.store.recover()

    def close(self):
        self.executor.shutdown(wait=True)

    # Run or Resume. Returns at once; the work continues on the background thread.
    def start(self, assessment_id: str) -> dict:
        with self.lock:
            record = self.store.get(assessment_id)
            if record["status"] == "completed":
                return record
            if self.active_id is not None:
                raise Conflict("One assessment is already processing. Wait before starting another.")
            if record["status"] == "ready_for_review":
                raise Conflict("Submit a review decision to resume this assessment.")
            if record["status"] not in {"uploaded", "interrupted", "failed", "needs_configuration"}:
                raise Conflict("Assessment cannot be started in its current state.")
            self._submit(assessment_id)
            return self.store.get(assessment_id)

    # Submit the human decision (accept, or investigate again) to a run paused for review.
    def review(self, assessment_id: str, decision: ReviewDecision) -> dict:
        payload = decision.model_dump()
        with self.lock:
            record = self.store.get(assessment_id)
            prior = self.store.reviews(assessment_id)
            # Idempotency: the same request_id sent twice (double click, network retry) is applied once.
            existing = next((r for r in prior if r["request_id"] == decision.request_id), None)
            if existing:
                if existing["payload"] != payload:
                    raise Conflict("Review request ID was already used with a different decision.")
                # A retry never applies an old command to a new interrupt. If a
                # process stopped, /run recovers the durable pending submission.
                return record
            if self.active_id is not None:
                raise Conflict("One assessment is already processing.")
            # The decision must be for the review round that is currently pending, and only one per round.
            if record["status"] != "ready_for_review" or record["review_round"] != decision.review_round:
                raise Conflict("Review is not pending for this round. Refresh the assessment.")
            if any(r["review_round"] == decision.review_round for r in prior):
                raise Conflict("This review round already has a submitted decision.")
            # Do not accept on stale figures: the ledger must not have changed since the reviewer looked at it.
            if decision.decision == "accept" and record["mode"] == "evidence" and decision.ledger_revision is not None:
                from bursa import review
                current = review.revision(self.store, assessment_id)
                if current != decision.ledger_revision:
                    raise Conflict(f"The review ledger changed since you checked it (revision {current}, you saw {decision.ledger_revision}). Refresh and check the result again.")
            # Save the decision before running, so it is not lost if the backend stops before applying it.
            self.store.reserve_review(assessment_id, payload)
            self._submit(assessment_id)
            return self.store.get(assessment_id)

    def decide(self, assessment_id: str, payload) -> int:
        """Record reviewer decisions on the review ledger (M5). Only while the assessment waits for review
        or after it has completed, never while the workflow is running."""
        from bursa import review
        with self.lock:
            record = self.store.get(assessment_id)
            if record["mode"] != "evidence":
                raise Conflict("The review ledger is only for evidence-mode assessments.")
            if self.active_id is not None or record["status"] not in {"ready_for_review", "completed"}:
                raise Conflict("Decisions can be recorded while the assessment waits for your review, or after it has completed.")
            try:
                # based_on_revision rejects a decision made against an older view of the ledger.
                return review.decide(self.store, assessment_id, [d.model_dump() for d in payload.decisions], payload.based_on_revision, record["review_round"])
            except review.StaleLedger as error:
                raise Conflict(str(error)) from None

    def recalculate(self, assessment_id: str, based_on_revision: int) -> dict:
        """Freeze a new calculation version from the current ledger, after the assessment completed.
        Earlier versions are kept unchanged. No model is called."""
        from bursa import review
        with self.lock:
            record = self.store.get(assessment_id)
            if record["mode"] != "evidence" or record["status"] != "completed" or self.active_id is not None:
                raise Conflict("Recalculate after the assessment has completed. While it waits for review, accept the review instead.")
            current = review.revision(self.store, assessment_id)
            if current != based_on_revision:
                raise Conflict(f"The review ledger changed since you loaded it (revision {current}, you had {based_on_revision}). Refresh and try again.")
            calc = review.freeze(self.store, assessment_id, "recalculate", f"ledger:{current}")
            self.store.update(assessment_id, result=review.result_summary(calc))
            return calc

    # Callers hold self.lock. Marks the run active and hands it to the worker thread.
    def _submit(self, assessment_id):
        self.active_id = assessment_id
        self.store.update(assessment_id, status="running", error=None)
        self.executor.submit(self._execute, assessment_id)

    # Read the PDF again (force=True ignores the stored extraction). Everything built on the old
    # extraction is then out of date.
    def reextract(self, assessment_id):
        with self.lock:
            record = self.store.get(assessment_id)
            if self.active_id is not None:
                raise Conflict("One assessment is already processing.")
            if record["mode"] != "evidence":
                raise Conflict("Upload a new evidence-mode assessment to extract this report.")
            self.active_id = assessment_id
            self.store.update(assessment_id, status="running", stage="prepare_evidence", error=None)
            self.executor.submit(self._reextract, assessment_id)
            return self.store.get(assessment_id)

    def _reextract(self, assessment_id):
        try:
            from bursa.extraction import extract
            run_id = extract(self.store, self.settings, assessment_id, force=True)
            record = self.store.get(assessment_id)
            # A new, higher round number so the investigation starts a fresh session instead of reusing an old one.
            round_number = max([record["review_round"], *[r["review_round"] for r in self.store.reviews(assessment_id)]])+1
            # Move the checkpoint to "just after prepare_evidence", with the later results cleared, so the
            # next Run continues from coverage with the new extraction.
            with open_graph(self.store, self.settings) as graph:
                graph.update_state({"configurable": {"thread_id": assessment_id}}, {
                    "assessment_id": assessment_id, "extraction_run_id": run_id,
                    "coverage_run_id": "", "result": {}, "review_round": round_number,
                    "tools_round": 0, "decision": "", "stage": "prepare_evidence",
                }, as_node="prepare_evidence")
            self.store.update(assessment_id, status="interrupted", review_round=round_number, pending_review=None, result=None)
        except Exception as error:
            self.store.update(assessment_id, status="failed", error=safe_error(error))
        finally:
            with self.lock:
                self.active_id = None

    def _execute(self, assessment_id):
        """Run the graph, close the run's trace, then publish the outcome and free the runtime, in that order:
        anyone who sees the new status (paused for review, completed, failed) also sees a closed trace."""
        # Pessimistic default: if anything below blows up, the assessment is not left "running".
        outcome = {"status": "failed", "error": "The run stopped before it recorded its outcome."}
        try:
            with span(self.store.evidence, assessment_id, "workflow_execution", {"assessment_id": assessment_id, "thread_id": assessment_id, "mode": self.store.get(assessment_id)["mode"]}, "workflow") as observation:
                observation.step("load_checkpoint_and_execute", {"thread_id": assessment_id})
                outcome = self._execute_graph(assessment_id)
                record = {**self.store.get(assessment_id), **outcome}
                # The trace uses its own words for two statuses: "paused" (waiting for you) and "blocked" (needs setup).
                observation.status = {"ready_for_review":"paused", "needs_configuration":"blocked"}.get(record["status"], record["status"])
                observation.finish({"status": record["status"], "stage": record["stage"], "error": record["error"], "latest_extraction_id":record["latest_extraction_id"],"latest_coverage_id":record["latest_coverage_id"],"result":record["result"]})
        except Exception:
            logger.exception("Recording the run failed: %s", assessment_id)
        finally:
            try:
                # Publish the status only after the trace is closed, then free the worker for the next run.
                self.store.update(assessment_id, **outcome)
            finally:
                with self.lock:
                    self.active_id = None

    def _execute_graph(self, assessment_id):
        """Run or resume the graph. Returns the assessment fields to publish; does not publish them."""
        try:
            # thread_id is how LangGraph finds this assessment's checkpoint. recursion_limit caps the number of
            # graph steps, so a loop (repeated "investigate again") cannot run for ever.
            config = {"configurable": {"thread_id": assessment_id}, "recursion_limit": 40}
            with open_graph(self.store, self.settings) as graph:
                snapshot = graph.get_state(config)
                # No checkpoint yet: first run.
                if not snapshot.values:
                    graph_input = {"assessment_id": assessment_id, "review_round": 1, "tools_round": 0}
                # The graph stopped before the end. Either it is paused at interrupt() waiting for a person...
                elif snapshot.next:
                    pending = any(task.interrupts for task in snapshot.tasks)
                    if pending:
                        round_number = snapshot.values["review_round"]
                        submission = next((r for r in self.store.reviews(assessment_id) if r["review_round"] == round_number), None)
                        # ...with no decision saved yet, so it stays paused...
                        if submission is None:
                            return self._snapshot_outcome(snapshot)
                        # ...or with a saved decision, which becomes the return value of interrupt().
                        graph_input = Command(resume=submission["payload"])
                    else:
                        # ...or it was cut off mid-way: None tells LangGraph to continue from the checkpoint.
                        graph_input = None
                else:
                    # Already finished: report the stored outcome without running anything.
                    return self._snapshot_outcome(snapshot)
                graph.invoke(graph_input, config)
                return self._snapshot_outcome(graph.get_state(config))
        # A missing key or model is a setup problem, not a failure: fix it, then Run resumes.
        except ModelNotConfigured as error:
            return {"status": "needs_configuration", "error": str(error)}
        except Exception as error:
            logger.exception("Assessment execution failed: %s", assessment_id)
            return {"status": "failed", "error": safe_error(error)}

    @staticmethod
    def _snapshot_outcome(snapshot):
        # Translate the checkpoint into status fields: paused for review, finished, or stopped part-way.
        pending = [i.value for task in snapshot.tasks for i in task.interrupts]
        if pending:
            return {"status": "ready_for_review", "stage": "human_review", "review_round": snapshot.values["review_round"], "pending_review": pending[0], "error": None}
        if not snapshot.next and snapshot.values.get("result"):
            return {"status": "completed", "stage": "calculate_and_report", "result": snapshot.values["result"], "pending_review": None, "error": None}
        return {"status": "interrupted", "pending_review": None}
