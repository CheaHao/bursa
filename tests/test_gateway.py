"""Model calls through the LiteLLM gateway, and the Haiku / local Ollama switch (design decisions §14).

Every request goes to a fake HTTP transport: no gateway, model or network is needed and nothing is spent."""
import hashlib
import json
import time

import anthropic
import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from bursa import investigation, llm, verification
from bursa.app import create_app
from bursa.coverage import PROMPT_VERSION, SCOPE_VERSION, HaikuReviewer, ModelNotConfigured, OutputTooLong, coverage_summary, run_coverage
from bursa.extraction import extract
from bursa.investigation import HaikuInvestigator, agent_turn, run_tools, start_session
from bursa.settings import Settings
from pdf_fixtures import financial_pdf
from test_evidence import Reviewer, setup_report
from test_investigation import _closed_session, case, fact, note  # noqa: F401  (case is a fixture)

GATEWAY_KEY = "sk-gateway-test-key"
REAL_ANTHROPIC, REAL_OPENAI = anthropic.Anthropic, openai.OpenAI
ANTHROPIC_KEY = "sk-ant-secret-not-to-send"


def no_secrets(store):
    text = "".join(p.read_text(encoding="utf-8") for p in store.evidence.artifacts.rglob("*.json"))
    return GATEWAY_KEY not in text and ANTHROPIC_KEY not in text


def fake_anthropic(monkeypatch, respond):
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: REAL_ANTHROPIC(**kw, http_client=httpx.Client(transport=httpx.MockTransport(respond))))


def fake_openai(monkeypatch, respond):
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: REAL_OPENAI(**kw, http_client=httpx.Client(transport=httpx.MockTransport(respond))))


def chat(content=None, tool_calls=None, finish="stop", prompt_tokens=900, completion_tokens=100):
    message = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = [{"id": f"call_{i}", "type": "function", "function": {"name": name, "arguments": arguments}}
                                 for i, (name, arguments) in enumerate(tool_calls)]
    return httpx.Response(200, json={"id": "chatcmpl-test", "object": "chat.completion", "created": 0, "model": "ollama_chat/qwen3.5:4b",
                                     "choices": [{"index": 0, "finish_reason": finish, "message": message}],
                                     "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens, "total_tokens": prompt_tokens + completion_tokens}})


def local(settings):
    settings.bursa_llm_provider = "ollama"
    settings.litellm_master_key = GATEWAY_KEY
    settings.anthropic_api_key = ANTHROPIC_KEY
    return settings


# ---------------------------------------------------------------- settings

def test_settings_default_to_haiku_with_todays_values(tmp_path):
    s = Settings(bursa_data_dir=tmp_path, _env_file=None)
    assert s.bursa_llm_provider == "haiku" and not s.local
    assert s.model == s.anthropic_model == "claude-haiku-5-5" and s.verifier_model == s.bursa_verifier_model
    assert s.coverage_batch_chars == s.bursa_coverage_batch_chars == 36000
    assert s.model_label == "Haiku"
    assert s.gateway_url == "http://127.0.0.1:4000"
    assert not s.model_configured                     # Haiku still needs ANTHROPIC_API_KEY
    assert Settings(bursa_data_dir=tmp_path, anthropic_api_key="k", _env_file=None).model_configured


def test_settings_for_ollama(tmp_path):
    s = Settings(bursa_data_dir=tmp_path, bursa_llm_provider="ollama", bursa_gateway_url="http://localhost:4100/", _env_file=None)
    assert s.local and s.model == s.verifier_model == "qwen3.5:4b"
    assert s.coverage_batch_chars == 12000 and s.bursa_ollama_context_tokens == 40960
    assert s.model_label == "qwen3.5:4b (local)"
    assert s.model_configured                         # no Anthropic key needed
    assert s.gateway_url == "http://localhost:4100"
    # A smaller configured batch is kept.
    assert Settings(bursa_data_dir=tmp_path, bursa_llm_provider="ollama", bursa_coverage_batch_chars=8000, _env_file=None).coverage_batch_chars == 8000


def test_ollama_model_name_is_checked(tmp_path):
    with pytest.raises(ValidationError, match="BURSA_OLLAMA_MODEL"):
        Settings(bursa_data_dir=tmp_path, bursa_ollama_model="qwen3.5:4b.", _env_file=None)
    with pytest.raises(ValidationError, match="BURSA_OLLAMA_MODEL"):
        Settings(bursa_data_dir=tmp_path, bursa_ollama_model="qwen 3", _env_file=None)
    assert Settings(bursa_data_dir=tmp_path, bursa_ollama_model=" gemma4:12b ", _env_file=None).bursa_ollama_model == "gemma4:12b"
    # The Claude typo check still applies to the Haiku names.
    with pytest.raises(ValidationError, match="ANTHROPIC_MODEL"):
        Settings(bursa_data_dir=tmp_path, anthropic_model="claude-haiku-5-5.", _env_file=None)


# ---------------------------------------------------------------- Haiku through the gateway

def test_haiku_coverage_goes_through_the_gateway_pass_through_unchanged(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    settings.anthropic_api_key, settings.litellm_master_key = ANTHROPIC_KEY, GATEWAY_KEY
    run_id = extract(store, settings, assessment_id)
    sent = []

    def respond(request):
        sent.append((str(request.url), dict(request.headers), json.loads(request.content)))
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 1000})
        units = json.loads(json.loads(request.content)["messages"][0]["content"])["units"]
        output = Reviewer().review(units).model_dump()
        return httpx.Response(200, json={"id": "msg", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
                                         "content": [{"type": "tool_use", "id": "t", "name": "record_coverage", "input": output}],
                                         "stop_reason": "tool_use", "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 500}})
    fake_anthropic(monkeypatch, respond)
    run_coverage(store, settings, assessment_id, run_id)
    assert [u for u, _, _ in sent[:2]] == ["http://127.0.0.1:4000/anthropic/v1/messages/count_tokens", "http://127.0.0.1:4000/anthropic/v1/messages"]
    for _, headers, _ in sent:
        assert headers["x-api-key"] == GATEWAY_KEY and ANTHROPIC_KEY not in json.dumps(headers)
    body = sent[1][2]
    assert body["model"] == "claude-haiku-5-5" and body["tools"][0]["strict"] is True and body["thinking"] == {"type": "disabled"}
    assert body["tool_choice"] == {"type": "tool", "name": "record_coverage", "disable_parallel_tool_use": True}
    # Same fingerprint as before the gateway: completed batches of existing assessments are reused.
    old = hashlib.sha256(f"{run_id}:{PROMPT_VERSION}:{SCOPE_VERSION}:claude-haiku-5-5:36000:50000".encode()).hexdigest()
    with store.connect() as db:
        row = db.execute("SELECT fingerprint, model, prompt_version FROM coverage_runs WHERE assessment_id=?", (assessment_id,)).fetchone()
    assert tuple(row) == (old, "claude-haiku-5-5", PROMPT_VERSION)
    assert no_secrets(store)


def test_haiku_investigator_and_second_check_go_through_the_gateway(case, monkeypatch):
    store, settings, assessment_id, run_id, call, value = case
    settings.anthropic_api_key, settings.litellm_master_key = ANTHROPIC_KEY, GATEWAY_KEY
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
    sent = []

    def respond(request):
        sent.append((str(request.url), request.headers["x-api-key"], json.loads(request.content)))
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 3000})
        body = json.loads(request.content)
        if "tools" in body:
            content = [{"type": "tool_use", "id": "t1", "name": "search_evidence", "input": {"query": "revenue"}}]
        else:
            content = [{"type": "text", "text": json.dumps({"items": [{"record_id": "C1", "verdict": "agree", "suggested_policy_id": None, "reason": "Supported."}]})}]
        return httpx.Response(200, json={"id": "msg", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": content,
                                         "stop_reason": "tool_use" if "tools" in body else "end_turn", "stop_sequence": None, "usage": {"input_tokens": 3000, "output_tokens": 40}})
    fake_anthropic(monkeypatch, respond)
    assert HaikuInvestigator(settings, store.evidence, assessment_id).turn({"turn": 1}) == [{"name": "search_evidence", "input": {"query": "revenue"}}]
    content, _ = verification.packet(store, assessment_id, run_id)
    assert verification.ModelVerifier(settings, store.evidence, assessment_id).check(content).items[0].verdict == "agree"
    assert [u.split("?")[0] for u, _, _ in sent] == ["http://127.0.0.1:4000/anthropic/v1/messages/count_tokens", "http://127.0.0.1:4000/anthropic/v1/messages",
                                                     "http://127.0.0.1:4000/anthropic/v1/messages"]
    assert {key for _, key, _ in sent} == {GATEWAY_KEY}
    assert sent[1][2]["tool_choice"] == {"type": "any"} and sent[2][2]["output_config"]["effort"] == "high"
    assert no_secrets(store)


def test_gateway_refusing_the_key_needs_configuration(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    settings.anthropic_api_key = ANTHROPIC_KEY
    fake_anthropic(monkeypatch, lambda request: httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "Invalid proxy key"}}))
    with pytest.raises(ModelNotConfigured, match="LITELLM_MASTER_KEY"):
        HaikuReviewer(settings, store.evidence, assessment_id).review([{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}])


def test_unreachable_gateway_with_haiku_needs_configuration(case, monkeypatch):
    """The default route: a gateway that is not running stops coverage and the investigator with the start hint
    (needs configuration, resumable) after the usual retries, instead of failing the run."""
    store, settings, assessment_id, run_id, call, value = case
    settings.anthropic_api_key, settings.litellm_master_key = ANTHROPIC_KEY, GATEWAY_KEY
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    attempts = []

    def respond(request):
        attempts.append(request.url.path)
        raise httpx.ConnectError("connection refused")
    fake_anthropic(monkeypatch, respond)
    with pytest.raises(ModelNotConfigured, match=r"start-gateway\.ps1"):
        HaikuReviewer(settings, store.evidence, assessment_id).review([{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}])
    with pytest.raises(ModelNotConfigured, match=r"start-gateway\.ps1"):
        HaikuInvestigator(settings, store.evidence, assessment_id).turn({"turn": 1})
    assert attempts and all(path.startswith("/anthropic/") for path in attempts)


def test_unreachable_gateway_needs_configuration_then_resume_completes(tmp_path, monkeypatch):
    """Ollama through the fake gateway, end to end: first the gateway is down (needs configuration), then it is up and
    the same assessment resumes through coverage, the investigator and the second check to human review."""
    settings = local(Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", _env_file=None))
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    gateway = {"up": False}
    seen = []

    def respond(request):
        if not gateway["up"]:
            raise httpx.ConnectError("connection refused")
        body = json.loads(request.content)
        seen.append(body)
        if "tools" in body:
            return chat(tool_calls=[("finish", json.dumps({"outcome": "ready_for_review", "summary": "Fixture checked."}))], finish="tool_calls")
        name = body["response_format"]["json_schema"]["name"]
        if name == "BatchOutput":
            units = json.loads(body["messages"][1]["content"])["units"]
            return chat(json.dumps(Reviewer().review(units).model_dump()))
        return chat(json.dumps({"items": []}))
    fake_openai(monkeypatch, respond)
    with TestClient(create_app(settings)) as client:
        assessment_id = client.post("/assessments", data={"issuer": "Gateway fixture", "fiscal_year_end": "2026-12-31"},
                                    files={"file": ("report.pdf", financial_pdf())}).json()["id"]
        client.post(f"/assessments/{assessment_id}/run")
        blocked = wait(client, assessment_id, "needs_configuration")
        assert "start-gateway.ps1" in blocked["error"]
        gateway["up"] = True
        client.post(f"/assessments/{assessment_id}/run")
        paused = wait(client, assessment_id, "ready_for_review")
        assert client.get(f"/assessments/{assessment_id}/coverage").json()["complete_first_pass"]
        timeline = client.get(f"/assessments/{assessment_id}/timeline").json()
        events = client.get(f"/assessments/{assessment_id}/events").json()
    assert paused["pending_review"]["investigation"]["status"] in {"ready_for_review", "paused_refused"}
    assert {b["model"] for b in seen} == {"qwen3.5:4b"}
    steps = {s["name"]: s for s in timeline["by_model_step"]}
    assert steps["haiku_coverage_batch"]["models"] == {"qwen3.5:4b": steps["haiku_coverage_batch"]["calls"] - steps["haiku_coverage_batch"]["failed"]}
    assert timeline["totals"]["estimated_usd"] == 0 and timeline["totals"]["input_tokens"] > 0
    assert any("qwen3.5:4b (local)" in e["message"] for e in events)


def wait(client, assessment_id, status):
    for _ in range(1000):
        record = client.get(f"/assessments/{assessment_id}").json()
        if record["status"] == status and client.app.state.runtime.active_id is None:
            return record
        if record["status"] == "failed":
            pytest.fail(record["error"])
        time.sleep(.02)
    pytest.fail(f"Did not reach {status}: {record}")


# ---------------------------------------------------------------- Ollama through the gateway

def test_ollama_coverage_uses_chat_completions_with_a_json_schema(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    local(settings)
    run_id = extract(store, settings, assessment_id)
    sent = []

    def respond(request):
        body = json.loads(request.content)
        sent.append((str(request.url), request.headers["authorization"], body))
        units = json.loads(body["messages"][1]["content"])["units"]
        return chat(json.dumps(Reviewer().review(units).model_dump()))
    fake_openai(monkeypatch, respond)
    run_coverage(store, settings, assessment_id, run_id)
    url, auth, body = sent[0]
    assert url == "http://127.0.0.1:4000/v1/chat/completions" and auth == f"Bearer {GATEWAY_KEY}"
    assert body["model"] == "qwen3.5:4b" and body["num_ctx"] == 40960 and body["think"] is False
    assert body["messages"][0]["role"] == "system" and "JSON" in body["messages"][0]["content"]
    schema = body["response_format"]["json_schema"]
    assert body["response_format"]["type"] == "json_schema" and schema["name"] == "BatchOutput"
    assert "$defs" not in json.dumps(schema) and "$ref" not in json.dumps(schema)      # inlined for Ollama
    # Ollama's output must use the exact IDs sent (a small model dropped "#part1" from every ID in a live run).
    units = json.loads(body["messages"][1]["content"])["units"]
    properties = schema["schema"]["properties"]
    assert properties["items"]["items"]["properties"]["unit_id"]["enum"] == [u["unit_id"] for u in units]
    assert properties["sections"]["items"]["properties"]["evidence_id"]["enum"] == list(dict.fromkeys(u["evidence_id"] for u in units))
    assert not {"thinking", "tools", "tool_choice", "output_config"} & set(body)
    summary = coverage_summary(store, assessment_id)
    assert summary["run"]["model"] == "qwen3.5:4b" and summary["run"]["prompt_version"] == PROMPT_VERSION + "+json"
    assert not summary["pending_evidence_ids"]
    trace = next(t for t in store.evidence.traces(assessment_id) if t["name"] == "haiku_coverage_batch")
    meta = trace["metadata"]
    assert (meta["model"], meta["input_tokens"], meta["output_tokens"], meta["estimated_usd"]) == ("qwen3.5:4b", 900, 100, 0.0)
    assert no_secrets(store)


def test_ollama_coverage_splits_a_cut_off_answer_and_an_oversized_request(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    local(settings)
    run_id = extract(store, settings, assessment_id)
    sizes = []

    def respond(request):
        units = json.loads(json.loads(request.content)["messages"][1]["content"])["units"]
        sizes.append(len(units))
        if len(units) > 2:
            return chat("{\"items\": [", finish="length")
        return chat(json.dumps(Reviewer().review(units).model_dump()))
    fake_openai(monkeypatch, respond)
    run_coverage(store, settings, assessment_id, run_id)
    assert sizes[0] > 2 and sizes[1] == sizes[0] // 2 and min(sizes) <= 2     # halved until each answer fits
    assert not coverage_summary(store, assessment_id)["pending_evidence_ids"]
    # Too big for the local context: split before anything is sent.
    reviewer = HaikuReviewer(settings, store.evidence, assessment_id)
    settings.bursa_ollama_context_tokens = 8000 + 50                        # 8,000 kept for the answer
    with pytest.raises(llm.RequestTooLarge, match="BURSA_OLLAMA_CONTEXT_TOKENS"):
        reviewer.review([{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue " * 200}])
    with pytest.raises(OutputTooLong):
        fake_openai(monkeypatch, lambda request: chat("{", finish="length"))
        settings.bursa_ollama_context_tokens = 40960
        reviewer.review([{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}])
    # The estimate passed but Ollama counted more than fits (it would have cut the prompt): the answer is not used.
    fake_openai(monkeypatch, lambda request: chat(json.dumps({"items": [], "sections": []}), prompt_tokens=40000))
    with pytest.raises(llm.RequestTooLarge, match="counted 40000"):
        reviewer.review([{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}])


def test_ollama_investigator_turn_sends_function_tools_and_reads_tool_calls(case, monkeypatch):
    store, settings, assessment_id, run_id, call, value = case
    local(settings)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    sent, failures = [], {"left": 2}
    answers = iter([
        chat(tool_calls=[("search_evidence", json.dumps({"query": "revenue"})), ("read_page", "{not json"), ("read_page", json.dumps({"page": 1, "colour": "red"}))], finish="tool_calls"),
        # LiteLLM's JSON-mode fallback: the call arrives as text, not as tool_calls.
        chat(content=json.dumps({"name": "read_page", "arguments": {"page": 2}})),
    ])

    def respond(request):
        sent.append(json.loads(request.content))
        if failures["left"]:
            failures["left"] -= 1
            return httpx.Response(500, json={"error": {"message": "transient", "type": "internal_server_error"}})
        return next(answers)
    fake_openai(monkeypatch, respond)
    model = HaikuInvestigator(settings, store.evidence, assessment_id)
    row = start_session(store, assessment_id, 2, run_id)
    assert agent_turn(store, settings, assessment_id, row["id"], model)
    assert len(sent) == 3                                                     # two transient failures retried
    body = sent[-1]
    assert body["tool_choice"] == "required" and len(body["tools"]) == len(investigation.TOOLS)
    tool = next(t for t in body["tools"] if t["function"]["name"] == "propose_income_fact")
    assert tool["type"] == "function" and "value_evidence_id" in tool["function"]["parameters"]["required"]
    assert "$ref" not in json.dumps(body["tools"])
    run_tools(store, settings, assessment_id, row["id"])
    statuses = {c["ordinal"]: c["status"] for c in investigation.calls(store, row["id"])}
    assert statuses == {0: "done", 1: "rejected", 2: "rejected"}           # bad arguments are refusals, not crashes
    assert model.turn({"turn": 2}) == [{"name": "read_page", "input": {"page": 2}}]
    assert no_secrets(store)


def test_ollama_second_check(case, monkeypatch):
    store, settings, assessment_id, run_id, call, value = case
    local(settings)
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return chat(json.dumps({"items": [{"record_id": "C1", "verdict": "agree", "suggested_policy_id": None, "reason": "Supported."}]}))
    fake_openai(monkeypatch, respond)
    content, _ = verification.packet(store, assessment_id, run_id)
    output = verification.ModelVerifier(settings, store.evidence, assessment_id).check(content)
    assert output.items[0].verdict == "agree"
    body = sent[0]
    assert body["response_format"]["json_schema"]["name"] == "VerifierOutput" and body["model"] == "qwen3.5:4b"
    assert not {"output_config", "betas", "fallbacks"} & set(body)
    # Too large for the local context: recorded as a failed second check; the proposals are unchanged.
    settings.bursa_ollama_context_tokens = 8100
    session_id = _closed_session(store, assessment_id, run_id)
    result = verification.verify_session(store, settings, assessment_id, session_id, verification.ModelVerifier(settings, store.evidence, assessment_id))
    assert result == {"status": "failed"} and len(sent) == 1
    run = investigation.records(store, assessment_id, run_id, "verification_run")[0]
    assert run["data"]["model"] == "qwen3.5:4b" and "BURSA_OLLAMA_CONTEXT_TOKENS" in run["data"]["error"]


def test_ollama_down_behind_the_gateway_needs_configuration(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    local(settings)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    message = "litellm.APIConnectionError: OllamaException - [WinError 10061] No connection could be made because the target machine actively refused it"
    fake_openai(monkeypatch, lambda request: httpx.Response(500, json={"error": {"message": message, "type": None, "code": "500"}}))
    with pytest.raises(ModelNotConfigured, match="Ollama"):
        HaikuReviewer(settings, store.evidence, assessment_id).review([{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}])


def test_a_local_model_the_gateway_does_not_list_or_ollama_has_not_pulled_needs_configuration(tmp_path, monkeypatch):
    """Both fixed by a setting or a command, so the run stops at needs configuration with what to do. The
    messages are the gateway's own (LiteLLM 1.113.5, checked live)."""
    store, settings, assessment_id = setup_report(tmp_path)
    local(settings)
    units = [{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}]
    not_listed = ("/chat/completions: Invalid model name passed in model=qwen3.5:4b. Call `/v1/models` to view available models for your key.")
    fake_openai(monkeypatch, lambda request: httpx.Response(400, json={"error": {"message": not_listed, "type": "invalid_request_error", "code": "400"}}))
    with pytest.raises(ModelNotConfigured, match=r"gateway/litellm\.config\.yaml"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(units)
    not_pulled = ("litellm.NotFoundError: Ollama_chatException - {\"error\":\"model 'qwen3.5:4b' not found\"}\n\n"
                  "LiteLLM: model group 'qwen3.5:4b' failed with the error above. No fallback was attempted.")
    fake_openai(monkeypatch, lambda request: httpx.Response(404, json={"error": {"message": not_pulled, "type": "invalid_request_error", "code": "404"}}))
    with pytest.raises(ModelNotConfigured, match=r"ollama pull qwen3\.5:4b"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(units)


def test_a_local_timeout_is_not_retried_or_taken_for_a_stopped_gateway(tmp_path, monkeypatch):
    """A local call that runs past BURSA_OLLAMA_TIMEOUT_SECONDS (30 minutes) fails once: retrying would keep
    the run waiting up to 90 minutes, and a slow model is not a stopped gateway."""
    store, settings, assessment_id = setup_report(tmp_path)
    local(settings)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    attempts = []

    def respond(request):
        attempts.append(request.url.path)
        raise httpx.ReadTimeout("timed out", request=request)
    fake_openai(monkeypatch, respond)
    with pytest.raises(openai.APITimeoutError):
        HaikuReviewer(settings, store.evidence, assessment_id).review([{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}])
    assert len(attempts) == 1


def test_error_text_never_carries_a_key():
    from bursa.tracing import safe_error
    text = safe_error(RuntimeError(f"401 for x-api-key {GATEWAY_KEY} / {ANTHROPIC_KEY} / sk-bursa-Ab3_dE-9fGh"))
    assert GATEWAY_KEY not in text and ANTHROPIC_KEY not in text and "sk-bursa-Ab3_dE-9fGh" not in text and text.count("[redacted]") == 3


def test_inlined_schemas_keep_what_sits_next_to_a_reference():
    from pydantic import BaseModel, Field

    class Inner(BaseModel):
        page: int

    class Outer(BaseModel):
        inner: Inner = Field(description="The page the figure is on")
    schema = llm.inline_refs(Outer.model_json_schema())
    assert schema["properties"]["inner"]["description"] == "The page the figure is on"
    assert schema["properties"]["inner"]["properties"] == {"page": {"title": "Page", "type": "integer"}}
    assert "$ref" not in json.dumps(schema) and "$defs" not in json.dumps(schema)


def test_tool_calls_written_as_text_in_openai_shape_are_read():
    from types import SimpleNamespace
    text = json.dumps({"tool_calls": [{"id": "call_0", "type": "function", "function": {"name": "search_evidence", "arguments": json.dumps({"query": "revenue"})}}]})
    assert llm.tool_calls(SimpleNamespace(tool_calls=None, content=text)) == [{"name": "search_evidence", "input": {"query": "revenue"}}]


def test_health_reports_the_model_and_the_gateway(tmp_path):
    settings = Settings(bursa_data_dir=tmp_path, bursa_llm_provider="ollama", bursa_gateway_url="http://127.0.0.1:9", _env_file=None)
    with TestClient(create_app(settings)) as client:
        health = client.get("/health").json()
    assert health["provider"] == "ollama" and health["model"] == "qwen3.5:4b" and health["model_label"] == "qwen3.5:4b (local)"
    assert health["model_calls_enabled"] is True and health["gateway_reachable"] is False
    settings = Settings(bursa_data_dir=tmp_path, bursa_gateway_url="http://127.0.0.1:9", _env_file=None)
    with TestClient(create_app(settings)) as client:
        health = client.get("/health").json()
    assert health["provider"] == "haiku" and health["model"] == "claude-haiku-5-5" and health["model_calls_enabled"] is False
