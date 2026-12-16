"""Persistent input/process/output spans, correlated with OpenTelemetry IDs."""
import contextvars
import json
import re
import time
import uuid
from contextlib import contextmanager

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import Status, StatusCode

from bursa.store import now

_provider = TracerProvider()
_tracer = _provider.get_tracer("bursa.pipeline", "0.2.0")
_parent = contextvars.ContextVar("bursa_parent_span", default=None)


# Anthropic keys (sk-ant-…) and the gateway's key (LITELLM_MASTER_KEY, sk-…) never reach a trace.
KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{6,}")


def safe_error(error):
    return KEY.sub("[redacted]", f"{type(error).__name__}: {error}")[:2000]


def process_step(repository, name, data):
    trace_id=_parent.get()
    if trace_id:
        with repository.store.connect() as db:
            db.execute("INSERT INTO trace_steps(trace_id,name,data,created_at) VALUES(?,?,?,?)", (trace_id,name,json.dumps(data,default=str),now()))


class Span:
    def __init__(self, repository, assessment_id, span_id, name=None):
        self.repository = repository
        self.assessment_id = assessment_id
        self.id = span_id
        self.name = name
        self.output = None
        self.metadata = {}
        self.status = "completed"

    def step(self, name, data=None):
        with self.repository.store.connect() as db:
            db.execute("INSERT INTO trace_steps(trace_id,name,data,created_at) VALUES(?,?,?,?)", (self.id, name, json.dumps(data or {}, default=str), now()))

    def finish(self, output, **metadata):
        self.output = output
        self.metadata.update(metadata)


@contextmanager
def span(repository, assessment_id, name, input_data, category="node"):
    run_id = str(uuid.uuid4())
    input_id = repository.artifact(assessment_id, "trace_input", input_data)
    parent_id = _parent.get()
    token = _parent.set(run_id)
    start = time.perf_counter()
    with _tracer.start_as_current_span(name, record_exception=False, set_status_on_exception=False) as otel:
        context = otel.get_span_context()
        with repository.store.connect() as db:
            db.execute("INSERT INTO traces(id,assessment_id,parent_id,name,category,status,started_at,trace_id,span_id,input_artifact_id,metadata) VALUES(?,?,?,?,?,'running',?,?,?,?,?)", (
                run_id, assessment_id, parent_id, name, category, now(),
                f"{context.trace_id:032x}", f"{context.span_id:016x}", input_id, "{}",
            ))
        item = Span(repository, assessment_id, run_id, name)
        error = None
        try:
            yield item
        except BaseException as exc:
            if type(exc).__name__ == "GraphInterrupt":
                item.status = "paused"
                item.output = {"interrupts": [i.value for i in exc.args[0]]}
            else:
                item.status = "blocked" if type(exc).__name__ == "ModelNotConfigured" else "failed"
                error = safe_error(exc)
                item.output = {"error": error}
                otel.set_status(Status(StatusCode.ERROR, error))
            raise
        finally:
            output_id = repository.artifact(assessment_id, "trace_output", item.output)
            with repository.store.connect() as db:
                db.execute("UPDATE traces SET status=?,ended_at=?,duration_ms=?,output_artifact_id=?,error=?,metadata=? WHERE id=?", (
                    item.status, now(), (time.perf_counter()-start)*1000, output_id, error,
                    json.dumps(item.metadata, default=str), run_id,
                ))
            _parent.reset(token)
