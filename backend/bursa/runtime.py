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


class Conflict(Exception):
    pass


class Runtime:
    def __init__(self, store: Store, settings=None):
        self.store = store
        self.settings = settings or Settings()
        self.lock = Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="bursa-worker")
        self.active_id = None
        self.store.recover()

    def close(self):
        self.executor.shutdown(wait=True)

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

    def review(self, assessment_id: str, decision: ReviewDecision) -> dict:
        payload = decision.model_dump()
        with self.lock:
            record = self.store.get(assessment_id)
            prior = self.store.reviews(assessment_id)
            existing = next((r for r in prior if r["request_id"] == decision.request_id), None)
            if existing:
                if existing["payload"] != payload:
                    raise Conflict("Review request ID was already used with a different decision.")
                # A retry never applies an old command to a new interrupt. If a
                # process stopped, /run recovers the durable pending submission.
                return record
            if self.active_id is not None:
                raise Conflict("One assessment is already processing.")
            if record["status"] != "ready_for_review" or record["review_round"] != decision.review_round:
                raise Conflict("Review is not pending for this round. Refresh the assessment.")
            if any(r["review_round"] == decision.review_round for r in prior):
                raise Conflict("This review round already has a submitted decision.")
            if decision.decision == "accept" and record["mode"] == "evidence" and decision.ledger_revision is not None:
                from bursa import review
                current = review.revision(self.store, assessment_id)
                if current != decision.ledger_revision:
                    raise Conflict(f"The review ledger changed since you checked it (revision {current}, you saw {decision.ledger_revision}). Refresh and check the result again.")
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

    def _submit(self, assessment_id):
        self.active_id = assessment_id
        self.store.update(assessment_id, status="running", error=None)
        self.executor.submit(self._execute, assessment_id)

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
            round_number = max([record["review_round"], *[r["review_round"] for r in self.store.reviews(assessment_id)]])+1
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
        with span(self.store.evidence, assessment_id, "workflow_execution", {"assessment_id": assessment_id, "thread_id": assessment_id, "mode": self.store.get(assessment_id)["mode"]}, "workflow") as observation:
            observation.step("load_checkpoint_and_execute", {"thread_id": assessment_id})
            self._execute_graph(assessment_id)
            record = self.store.get(assessment_id)
            observation.status = {"ready_for_review":"paused", "needs_configuration":"blocked"}.get(record["status"], record["status"])
            observation.finish({"status": record["status"], "stage": record["stage"], "error": record["error"], "latest_extraction_id":record["latest_extraction_id"],"latest_coverage_id":record["latest_coverage_id"],"result":record["result"]})

    def _execute_graph(self, assessment_id):
        try:
            config = {"configurable": {"thread_id": assessment_id}, "recursion_limit": 40}
            with open_graph(self.store, self.settings) as graph:
                snapshot = graph.get_state(config)
                if not snapshot.values:
                    graph_input = {"assessment_id": assessment_id, "review_round": 1, "tools_round": 0}
                elif snapshot.next:
                    pending = any(task.interrupts for task in snapshot.tasks)
                    if pending:
                        round_number = snapshot.values["review_round"]
                        submission = next((r for r in self.store.reviews(assessment_id) if r["review_round"] == round_number), None)
                        if submission is None:
                            self._publish_snapshot(assessment_id, snapshot)
                            return
                        graph_input = Command(resume=submission["payload"])
                    else:
                        graph_input = None
                else:
                    self._publish_snapshot(assessment_id, snapshot)
                    return
                graph.invoke(graph_input, config)
                self._publish_snapshot(assessment_id, graph.get_state(config))
        except ModelNotConfigured as error:
            self.store.update(assessment_id, status="needs_configuration", error=str(error))
        except Exception as error:
            logger.exception("Assessment execution failed: %s", assessment_id)
            self.store.update(assessment_id, status="failed", error=safe_error(error))
        finally:
            with self.lock:
                self.active_id = None

    def _publish_snapshot(self, assessment_id, snapshot):
        pending = [i.value for task in snapshot.tasks for i in task.interrupts]
        if pending:
            self.store.update(
                assessment_id, status="ready_for_review", stage="human_review",
                review_round=snapshot.values["review_round"], pending_review=pending[0], error=None,
            )
        elif not snapshot.next and snapshot.values.get("result"):
            self.store.update(
                assessment_id, status="completed", stage="calculate_and_report",
                result=snapshot.values["result"], pending_review=None, error=None,
            )
        else:
            self.store.update(assessment_id, status="interrupted", pending_review=None)
