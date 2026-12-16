"""Model calls through the LiteLLM gateway, and the Haiku / local Ollama switch (design decisions §14).

Every request goes to a fake HTTP transport: no gateway, model or network is needed and nothing is spent.
The fakes answer as LiteLLM 1.113.5 did in the spike (status codes, error bodies and headers checked live)."""
import hashlib
import json
import math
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

GATEWAY_KEY = "sk-gateway-test-key"          # the gateway's master key
BACKEND_KEY = "sk-backend-test-key"          # the backend's own key on the gateway, with its budget
REAL_ANTHROPIC, REAL_OPENAI = anthropic.Anthropic, openai.OpenAI
ANTHROPIC_KEY = "sk-ant-secret-not-to-send"
UNITS = [{"unit_id": "u1", "evidence_id": "e1", "kind": "paragraph", "text": "Revenue"}]
BUDGET_USED_UP = "Budget has been exceeded! Key=bursa-backend (sk-...ab12) Current cost: 5.0012, Max budget: 5.0"


def no_secrets(store):
    text = "".join(p.read_text(encoding="utf-8") for p in store.evidence.artifacts.rglob("*.json"))
    return GATEWAY_KEY not in text and ANTHROPIC_KEY not in text and BACKEND_KEY not in text


def fake_anthropic(monkeypatch, respond):
    monkeypatch.setattr(anthropic, "Anthropic", lambda **kw: REAL_ANTHROPIC(**kw, http_client=httpx.Client(transport=httpx.MockTransport(respond))))


def counted(request):
    """The gateway's /utils/token_counter for a local model: LiteLLM counts the messages and the tools."""
    body = json.loads(request.content)
    total = math.ceil(len(json.dumps(body["messages"]) + json.dumps(body.get("tools") or [])) / 3)
    return httpx.Response(200, json={"total_tokens": total, "request_model": body["model"], "model_used": body["model"],
                                     "tokenizer_type": "openai_tokenizer", "count_source": "local_estimate", "error": False})


def fake_openai(monkeypatch, respond, counter=counted):
    """Chat completions go to respond, the token counter to counter."""
    def route(request):
        return counter(request) if request.url.path == "/utils/token_counter" else respond(request)
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: REAL_OPENAI(**kw, http_client=httpx.Client(transport=httpx.MockTransport(route))))


def message(content, stop, usage=(1000, 500), cost="0.00035"):
    """An Anthropic message as the gateway returns it, with the cost it worked out in x-litellm-response-cost."""
    headers = {"x-litellm-call-id": "call-1"} | ({"x-litellm-response-cost": cost} if cost is not None else {})
    return httpx.Response(200, headers=headers, json={"id": "msg", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": content,
                                                      "stop_reason": stop, "stop_sequence": None, "usage": {"input_tokens": usage[0], "output_tokens": usage[1]}})


def haiku(settings):
    settings.anthropic_api_key, settings.litellm_master_key, settings.bursa_gateway_key = ANTHROPIC_KEY, GATEWAY_KEY, BACKEND_KEY
    return settings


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
    settings.bursa_gateway_key = BACKEND_KEY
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


def test_the_backend_sends_its_own_gateway_key_or_else_the_master_key(tmp_path):
    """BURSA_GATEWAY_KEY carries the budget and limits; without it (a gateway with no database has no such keys)
    the backend sends the master key, as before."""
    settings = Settings(bursa_data_dir=tmp_path, litellm_master_key=GATEWAY_KEY, _env_file=None)
    assert llm.gateway_key(settings) == GATEWAY_KEY
    settings.bursa_gateway_key = BACKEND_KEY
    assert llm.gateway_key(settings) == BACKEND_KEY
    assert llm.gateway_key(Settings(bursa_data_dir=tmp_path, _env_file=None)) == "no-key"


# ---------------------------------------------------------------- Haiku through the gateway

def test_haiku_coverage_goes_through_the_gateway_messages_endpoint_unchanged(tmp_path, monkeypatch):
    """Haiku goes through LiteLLM's own Anthropic-format endpoint (/v1/messages), so the gateway's retries, cost,
    budget and request log apply to it. The request body is the one the app always sent."""
    store, settings, assessment_id = setup_report(tmp_path)
    haiku(settings)
    run_id = extract(store, settings, assessment_id)
    sent = []

    def respond(request):
        sent.append((str(request.url), dict(request.headers), json.loads(request.content)))
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 1000})
        units = json.loads(json.loads(request.content)["messages"][0]["content"])["units"]
        output = Reviewer().review(units).model_dump()
        return message([{"type": "tool_use", "id": "t", "name": "record_coverage", "input": output}], "tool_use", cost="0.00035")
    fake_anthropic(monkeypatch, respond)
    run_coverage(store, settings, assessment_id, run_id)
    assert [u for u, _, _ in sent[:2]] == ["http://127.0.0.1:4000/v1/messages/count_tokens", "http://127.0.0.1:4000/v1/messages"]
    for _, headers, _ in sent:
        assert headers["x-api-key"] == BACKEND_KEY and GATEWAY_KEY not in json.dumps(headers) and ANTHROPIC_KEY not in json.dumps(headers)
        # The gateway's request log groups the calls by report (session) and labels them (tags).
        assert headers["x-litellm-session-id"] == assessment_id
        assert headers["x-litellm-tags"] == f"assessment:{assessment_id},step:haiku_coverage_batch,prompt:{PROMPT_VERSION}"
    body = sent[1][2]
    assert body["model"] == "claude-haiku-5-5" and body["tools"][0]["strict"] is True and body["thinking"] == {"type": "disabled"}
    assert body["tool_choice"] == {"type": "tool", "name": "record_coverage", "disable_parallel_tool_use": True}
    # Same fingerprint as before the gateway: completed batches of existing assessments are reused.
    old = hashlib.sha256(f"{run_id}:{PROMPT_VERSION}:{SCOPE_VERSION}:claude-haiku-5-5:36000:50000".encode()).hexdigest()
    with store.connect() as db:
        row = db.execute("SELECT fingerprint, model, prompt_version FROM coverage_runs WHERE assessment_id=?", (assessment_id,)).fetchone()
    assert tuple(row) == (old, "claude-haiku-5-5", PROMPT_VERSION)
    # The cost is the gateway's, not a price table in the app.
    meta = next(t for t in store.evidence.traces(assessment_id) if t["name"] == "haiku_coverage_batch")["metadata"]
    assert meta["estimated_usd"] == 0.00035 and "LiteLLM" in meta["pricing_basis"]
    assert meta["gateway_call_id"] == "call-1"
    assert no_secrets(store)


def test_haiku_investigator_and_second_check_go_through_the_gateway(case, monkeypatch):
    store, settings, assessment_id, run_id, call, value = case
    haiku(settings)
    settings.bursa_verifier_model = "claude-sonnet-5-5"      # no server-side fallback, whichever model checks
    call("propose_income_fact", **fact(value(7, "2,000")))
    call("propose_classification", fact_id="F1", policy_id="SC-BI-PERMISSIBLE", rationale="Rent from office tenants.", evidence_ids=[note(store, run_id)])
    sent = []

    def respond(request):
        sent.append((str(request.url), dict(request.headers), json.loads(request.content)))
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 3000})
        body = json.loads(request.content)
        if "tools" in body:
            return message([{"type": "tool_use", "id": "t1", "name": "search_evidence", "input": {"query": "revenue"}}], "tool_use", (3000, 40), cost="0.00032")
        verdicts = {"items": [{"record_id": "C1", "verdict": "agree", "suggested_policy_id": None, "reason": "Supported."}]}
        return message([{"type": "text", "text": json.dumps(verdicts)}], "end_turn", (3000, 40), cost="0.00031")
    fake_anthropic(monkeypatch, respond)
    assert HaikuInvestigator(settings, store.evidence, assessment_id).turn({"turn": 1}) == [{"name": "search_evidence", "input": {"query": "revenue"}}]
    content, _ = verification.packet(store, assessment_id, run_id)
    assert verification.ModelVerifier(settings, store.evidence, assessment_id).check(content).items[0].verdict == "agree"
    assert [u.split("?")[0] for u, _, _ in sent] == ["http://127.0.0.1:4000/v1/messages/count_tokens", "http://127.0.0.1:4000/v1/messages",
                                                     "http://127.0.0.1:4000/v1/messages"]
    assert {h["x-api-key"] for _, h, _ in sent} == {BACKEND_KEY}
    assert sent[1][2]["tool_choice"] == {"type": "any"} and sent[2][2]["output_config"]["effort"] == "high"
    assert sent[1][1]["x-litellm-tags"] == f"assessment:{assessment_id},step:haiku_investigator_turn,prompt:{investigation.PROMPT_VERSION}"
    assert sent[2][1]["x-litellm-tags"] == f"assessment:{assessment_id},step:verifier_check,prompt:{verification.PROMPT_VERSION}"
    assert not {"betas", "fallbacks"} & set(sent[2][2]) and "fallback" not in sent[2][1].get("anthropic-beta", "")
    traces = {t["name"]: t["metadata"] for t in store.evidence.traces(assessment_id)}
    assert traces["haiku_investigator_turn"]["estimated_usd"] == 0.00032 and traces["verifier_check"]["estimated_usd"] == 0.00031
    assert no_secrets(store)


def test_a_call_without_a_cost_from_the_gateway_records_none(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    haiku(settings)

    def respond(request):
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 10})
        output = Reviewer().review(UNITS).model_dump()
        return message([{"type": "tool_use", "id": "t", "name": "record_coverage", "input": output}], "tool_use", cost=None)
    fake_anthropic(monkeypatch, respond)
    HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)
    meta = next(t for t in store.evidence.traces(assessment_id) if t["name"] == "haiku_coverage_batch")["metadata"]
    assert meta["estimated_usd"] is None and "did not report" in meta["pricing_basis"]


def test_model_errors_are_retried_by_the_gateway_not_by_the_app(case, monkeypatch):
    """LiteLLM retries 429 and 5xx answers twice (router num_retries) before it answers; the app sends each
    request once and does not wait and send it again."""
    store, settings, assessment_id, run_id, call, value = case
    haiku(settings)
    attempts = []
    overloaded = ("litellm.InternalServerError: AnthropicError - {\"type\": \"error\", \"error\": {\"type\": \"overloaded_error\", "
                  "\"message\": \"Overloaded\"}}\n\nLiteLLM: model group 'claude-haiku-5-5' failed with the error above.")

    def respond(request):
        attempts.append(request.url.path)
        if request.url.path.endswith("count_tokens"):
            return httpx.Response(200, json={"input_tokens": 10})
        return httpx.Response(529, json={"type": "error", "error": {"type": "overloaded_error", "message": overloaded}})
    fake_anthropic(monkeypatch, respond)
    with pytest.raises(anthropic.APIStatusError, match="Overloaded"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)
    with pytest.raises(anthropic.APIStatusError, match="Overloaded"):
        HaikuInvestigator(settings, store.evidence, assessment_id).turn({"turn": 1})
    content, _ = verification.packet(store, assessment_id, run_id)
    with pytest.raises(anthropic.APIStatusError, match="Overloaded"):
        verification.ModelVerifier(settings, store.evidence, assessment_id).check(content)
    assert attempts == ["/v1/messages/count_tokens", "/v1/messages", "/v1/messages/count_tokens", "/v1/messages", "/v1/messages"]


@pytest.mark.parametrize("operation", ["coverage", "investigation"])
@pytest.mark.parametrize("status", [429, 500])
def test_token_count_transient_errors_retry_without_retrying_completion(tmp_path, monkeypatch, operation, status):
    store, settings, assessment_id = setup_report(tmp_path)
    haiku(settings)
    paths = []

    def respond(request):
        paths.append(request.url.path)
        if request.url.path.endswith("count_tokens"):
            if len(paths) < 3:
                return httpx.Response(status, headers={"retry-after-ms": "1"}, json={"error": {"type": "api_error", "message": "Temporary failure"}})
            return httpx.Response(200, json={"input_tokens": 10})
        return httpx.Response(529, json={"error": {"type": "overloaded_error", "message": "Completion exhausted gateway retries"}})

    fake_anthropic(monkeypatch, respond)
    with pytest.raises(anthropic.APIStatusError, match="Completion exhausted"):
        if operation == "coverage":
            HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)
        else:
            HaikuInvestigator(settings, store.evidence, assessment_id).turn({"turn": 1})
    assert paths == ["/v1/messages/count_tokens"] * 3 + ["/v1/messages"]


def test_gateway_refusing_the_key_needs_configuration(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    settings.anthropic_api_key = ANTHROPIC_KEY
    fake_anthropic(monkeypatch, lambda request: httpx.Response(401, json={"type": "error", "error": {"type": "authentication_error", "message": "Invalid proxy key"}}))
    with pytest.raises(ModelNotConfigured, match="BURSA_GATEWAY_KEY"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)


def test_a_used_up_gateway_budget_needs_configuration(tmp_path, monkeypatch):
    """The backend key's budget (BURSA_GATEWAY_BUDGET_USD) is used up: the gateway answers 422, on Haiku and on
    the local route alike. The run stops at needs configuration and resumes once the budget is raised."""
    store, settings, assessment_id = setup_report(tmp_path)
    haiku(settings)
    fake_anthropic(monkeypatch, lambda request: httpx.Response(422, json={"type": "error", "error": {
        "type": "invalid_request_error", "message": BUDGET_USED_UP, "litellm_error_type": "budget_exceeded"}}))
    with pytest.raises(ModelNotConfigured, match=r"budget.*BURSA_GATEWAY_BUDGET_USD"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)
    local(settings)
    refused = lambda request: httpx.Response(422, json={"error": {"message": BUDGET_USED_UP, "type": "budget_exceeded", "param": None, "code": "422"}})  # noqa: E731
    fake_openai(monkeypatch, refused, counter=refused)
    with pytest.raises(ModelNotConfigured, match=r"budget.*BURSA_GATEWAY_BUDGET_USD"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)


def test_a_model_the_backend_key_may_not_use_needs_configuration(tmp_path, monkeypatch):
    store, settings, assessment_id = setup_report(tmp_path)
    haiku(settings)
    text = "The requested model 'claude-haiku-5-5' is not available for this API key, or the model name is invalid."
    fake_anthropic(monkeypatch, lambda request: httpx.Response(403, json={"type": "error", "error": {
        "type": "permission_error", "message": text, "litellm_error_type": "key_model_access_denied"}}))
    with pytest.raises(ModelNotConfigured, match=r"claude-haiku-5-5.*restart the gateway"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)


def test_unreachable_gateway_with_haiku_needs_configuration(case, monkeypatch):
    """The default route: a gateway that is not running stops coverage and the investigator with the start hint
    (needs configuration, resumable) after bounded token-count retries, instead of failing the run."""
    store, settings, assessment_id, run_id, call, value = case
    haiku(settings)
    attempts = []

    def respond(request):
        attempts.append(request.url.path)
        raise httpx.ConnectError("connection refused")
    fake_anthropic(monkeypatch, respond)
    with pytest.raises(ModelNotConfigured, match=r"start-gateway\.ps1"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)
    with pytest.raises(ModelNotConfigured, match=r"start-gateway\.ps1"):
        HaikuInvestigator(settings, store.evidence, assessment_id).turn({"turn": 1})
    assert attempts == ["/v1/messages/count_tokens"] * 6


@pytest.mark.parametrize("problem", ["gateway down", "budget used up"])
def test_a_stopped_gateway_or_used_up_budget_needs_configuration_then_resume_completes(tmp_path, monkeypatch, problem):
    """Ollama through the fake gateway, end to end: first the gateway is down or the backend key's budget is used
    up (needs configuration), then it is fixed and the same assessment resumes through coverage, the investigator
    and the second check to human review."""
    settings = local(Settings(bursa_data_dir=tmp_path, bursa_extraction_backend="native", _env_file=None))
    gateway = {"up": False}
    seen = []

    def refuse(request):
        if problem == "gateway down":
            raise httpx.ConnectError("connection refused")
        return httpx.Response(422, json={"error": {"message": BUDGET_USED_UP, "type": "budget_exceeded", "param": None, "code": "422"}})

    def counter(request):
        return counted(request) if gateway["up"] else refuse(request)

    def respond(request):
        if not gateway["up"]:
            return refuse(request)
        body = json.loads(request.content)
        seen.append(body)
        if "tools" in body:
            return chat(tool_calls=[("finish", json.dumps({"outcome": "ready_for_review", "summary": "Fixture checked."}))], finish="tool_calls")
        name = body["response_format"]["json_schema"]["name"]
        if name == "BatchOutput":
            units = json.loads(body["messages"][1]["content"])["units"]
            return chat(json.dumps(Reviewer().review(units).model_dump()))
        return chat(json.dumps({"items": []}))
    fake_openai(monkeypatch, respond, counter=counter)
    with TestClient(create_app(settings)) as client:
        assessment_id = client.post("/assessments", data={"issuer": "Gateway fixture", "fiscal_year_end": "2026-12-31"},
                                    files={"file": ("report.pdf", financial_pdf())}).json()["id"]
        client.post(f"/assessments/{assessment_id}/run")
        blocked = wait(client, assessment_id, "needs_configuration")
        assert ("start-gateway.ps1" if problem == "gateway down" else "BURSA_GATEWAY_BUDGET_USD") in blocked["error"]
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
    sent, counts = [], []

    def respond(request):
        body = json.loads(request.content)
        sent.append((str(request.url), request.headers, body))
        units = json.loads(body["messages"][1]["content"])["units"]
        return chat(json.dumps(Reviewer().review(units).model_dump()))

    def counter(request):
        counts.append((str(request.url), request.headers["authorization"], json.loads(request.content)))
        return counted(request)
    fake_openai(monkeypatch, respond, counter=counter)
    run_coverage(store, settings, assessment_id, run_id)
    url, headers, body = sent[0]
    assert url == "http://127.0.0.1:4000/v1/chat/completions" and headers["authorization"] == f"Bearer {BACKEND_KEY}"
    assert headers["x-litellm-session-id"] == assessment_id
    assert headers["x-litellm-tags"] == f"assessment:{assessment_id},step:haiku_coverage_batch,prompt:{PROMPT_VERSION}+json"
    # The request size is counted by the gateway's token counter before sending (messages; the schema is
    # Ollama's output grammar, not prompt text).
    count_url, count_auth, count_body = counts[0]
    assert count_url == "http://127.0.0.1:4000/utils/token_counter" and count_auth == f"Bearer {BACKEND_KEY}"
    assert count_body == {"model": "qwen3.5:4b", "messages": body["messages"]}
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
    steps = store.evidence.trace(assessment_id, trace["id"])["steps"]
    step = next(s for s in steps if s["name"] == "count_request_tokens")["data"]
    assert step["method"] == "LiteLLM token counter" and step["input_tokens"] == counted(httpx.Request("POST", "/", json=count_body)).json()["total_tokens"]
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
    sent, counts = [], []
    answers = iter([
        chat(tool_calls=[("search_evidence", json.dumps({"query": "revenue"})), ("read_page", "{not json"), ("read_page", json.dumps({"page": 1, "colour": "red"}))], finish="tool_calls"),
        # LiteLLM's JSON-mode fallback: the call arrives as text, not as tool_calls.
        chat(content=json.dumps({"name": "read_page", "arguments": {"page": 2}})),
    ])

    def respond(request):
        sent.append(json.loads(request.content))
        return next(answers)

    def counter(request):
        counts.append(json.loads(request.content))
        return counted(request)
    fake_openai(monkeypatch, respond, counter=counter)
    model = HaikuInvestigator(settings, store.evidence, assessment_id)
    row = start_session(store, assessment_id, 2, run_id)
    assert agent_turn(store, settings, assessment_id, row["id"], model)
    assert len(sent) == 1
    body = sent[-1]
    assert counts[0] == {"model": "qwen3.5:4b", "messages": body["messages"], "tools": body["tools"]}   # tools are prompt text too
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
    with pytest.raises(ModelNotConfigured, match=r"gateway/models\.yaml"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(units)
    not_pulled = ("litellm.NotFoundError: Ollama_chatException - {\"error\":\"model 'qwen3.5:4b' not found\"}\n\n"
                  "LiteLLM: model group 'qwen3.5:4b' failed with the error above. No fallback was attempted.")
    fake_openai(monkeypatch, lambda request: httpx.Response(404, json={"error": {"message": not_pulled, "type": "invalid_request_error", "code": "404"}}))
    with pytest.raises(ModelNotConfigured, match=r"ollama pull qwen3\.5:4b"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(units)


def test_a_local_timeout_is_not_retried_or_taken_for_a_stopped_gateway(tmp_path, monkeypatch):
    """The gateway stops a local call at the model's timeout in gateway/models.yaml (30 minutes) and does not
    retry it (retry_policy TimeoutErrorRetries: 0): retrying would keep the run waiting up to 90 minutes, and a
    slow model is not a stopped gateway. The app sends it once and reports the gateway's error."""
    store, settings, assessment_id = setup_report(tmp_path)
    local(settings)
    attempts = []
    timed_out = ("litellm.Timeout: Connection timed out after 1800.0 seconds.\n\nLiteLLM: model group 'qwen3.5:4b' failed with the error above. "
                 "No fallback was attempted.")

    def respond(request):
        attempts.append(request.url.path)
        return httpx.Response(408, json={"error": {"message": timed_out, "type": "timeout", "param": None, "code": "408"}})
    fake_openai(monkeypatch, respond)
    with pytest.raises(openai.APIStatusError, match="1800"):
        HaikuReviewer(settings, store.evidence, assessment_id).review(UNITS)
    assert attempts == ["/v1/chat/completions"]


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
    assert health["model_calls_enabled"] is True and health["gateway_reachable"] is False and health["gateway_database"] is False
    settings = Settings(bursa_data_dir=tmp_path, bursa_gateway_url="http://127.0.0.1:9", _env_file=None)
    with TestClient(create_app(settings)) as client:
        health = client.get("/health").json()
    assert health["provider"] == "haiku" and health["model"] == "claude-haiku-5-5" and health["model_calls_enabled"] is False


def fake_gateway_get(monkeypatch, answers):
    """The backend's own GET requests to the gateway (readiness, model health): {path: JSON answer}."""
    seen = []

    def get(url, params=None, headers=None, timeout=None):
        path = url.removeprefix("http://127.0.0.1:4000")
        seen.append((path, params, (headers or {}).get("Authorization")))
        return httpx.Response(200, json=answers[path], request=httpx.Request("GET", url))
    monkeypatch.setattr(httpx, "get", get)
    return seen


def test_health_reports_the_gateway_database_portal_and_key(tmp_path, monkeypatch):
    """With its database the gateway keeps the request log, spend and the backend key's budget; its portal is /ui."""
    fake_gateway_get(monkeypatch, {"/health/readiness": {"status": "healthy", "db": "connected"}})
    settings = Settings(bursa_data_dir=tmp_path, bursa_gateway_key=BACKEND_KEY, _env_file=None)
    with TestClient(create_app(settings)) as client:
        health = client.get("/health").json()
    assert health["gateway_reachable"] is True and health["gateway_database"] is True and health["gateway_key"] == "backend"
    assert health["gateway_portal_url"] == "http://127.0.0.1:4000/ui"
    fake_gateway_get(monkeypatch, {"/health/readiness": {"status": "healthy", "db": "Not connected"}})
    with TestClient(create_app(Settings(bursa_data_dir=tmp_path, _env_file=None))) as client:
        health = client.get("/health").json()
    assert health["gateway_reachable"] is True and health["gateway_database"] is False and health["gateway_key"] == "master"


def test_model_check_asks_the_gateway_about_the_selected_model(tmp_path, monkeypatch):
    """The gateway's /health?model= sends the model a tiny request. A healthy answer is kept for five minutes, so
    reloading the page does not send another (a Haiku check costs a fraction of a cent); a failure is asked
    again, so a model started meanwhile shows at once."""
    down = "litellm.APIConnectionError: OllamaException - [WinError 10061] No connection could be made, key sk-leaked-123456789"
    seen = fake_gateway_get(monkeypatch, {"/health": {"healthy_endpoints": [], "healthy_count": 0, "unhealthy_count": 1,
                                                      "unhealthy_endpoints": [{"model": "ollama_chat/qwen3.5:4b", "error": down}]}})
    settings = Settings(bursa_data_dir=tmp_path, bursa_llm_provider="ollama", bursa_gateway_key=BACKEND_KEY, _env_file=None)
    with TestClient(create_app(settings)) as client:
        first = client.get("/gateway/model-check").json()
        client.get("/gateway/model-check")
    assert first["model"] == "qwen3.5:4b" and first["healthy"] is False and "WinError 10061" in first["error"] and "sk-leaked" not in first["error"]
    assert seen == [("/health", {"model": "qwen3.5:4b"}, f"Bearer {BACKEND_KEY}")] * 2
    seen = fake_gateway_get(monkeypatch, {"/health": {"healthy_endpoints": [{"model": "anthropic/claude-haiku-5-5"}], "unhealthy_endpoints": [],
                                                      "healthy_count": 1, "unhealthy_count": 0}})
    with TestClient(create_app(Settings(bursa_data_dir=tmp_path, _env_file=None))) as client:
        first = client.get("/gateway/model-check").json()
        assert client.get("/gateway/model-check").json() == first
    assert first | {"checked_at": None} == {"model": "claude-haiku-5-5", "healthy": True, "error": None, "checked_at": None} and len(seen) == 1


def test_model_check_with_the_gateway_down(tmp_path):
    settings = Settings(bursa_data_dir=tmp_path, bursa_gateway_url="http://127.0.0.1:9", _env_file=None)
    with TestClient(create_app(settings)) as client:
        result = client.get("/gateway/model-check").json()
    assert result["healthy"] is False and "start-gateway.ps1" in result["error"]


@pytest.mark.parametrize("event, message, shown", [
    ("budget_crossed", "Key Budget: Budget Crossed\n Total Budget:`0.01`", "Budget used up"),
    ("soft_budget_crossed", "Key Budget: Soft Budget Crossed: Total Soft Budget:`4.0`", "Alert level (soft budget) reached"),
    ("threshold_crossed", "Key Budget: 5% or less of budget remaining", "5% or less of budget remaining"),
    ("projected_limit_exceeded", "Key Budget: `Projected` to pass\nmore text", "Projected to pass"),
])
def test_budget_alerts_are_kept_in_plain_words(tmp_path, event, message, shown):
    """LiteLLM writes its alert text for Slack (backticks, line breaks); Admin shows it as one plain line."""
    settings = Settings(bursa_data_dir=tmp_path, bursa_gateway_url="http://127.0.0.1:9", _env_file=None)
    with TestClient(create_app(settings)) as client:
        client.post("/gateway/alerts", json={"event": event, "event_message": message, "key_alias": "bursa-backend", "spend": 0.05, "max_budget": 0.01})
        assert client.get("/health").json()["gateway_alert"]["message"] == shown


def test_budget_alerts_from_the_gateway_show_in_health(tmp_path):
    """LiteLLM posts a budget alert (WEBHOOK_URL, set by the start script) when the backend key passes its soft
    budget, 85% and 95% of its budget, and when the budget is used up. The latest one is shown in Admin."""
    alert = {"spend": 4.31, "max_budget": 5.0, "soft_budget": 4.0, "token": "3b9ea7dc55217b01601f73d6a19fe2e4", "customer_id": None, "user_id": None,
             "team_id": None, "key_alias": "bursa-backend", "projected_exceeded_date": None, "projected_spend": None, "event_group": "key",
             "event": "threshold_crossed", "event_message": "Key Budget: 15% or less of budget remaining"}
    settings = Settings(bursa_data_dir=tmp_path, bursa_gateway_url="http://127.0.0.1:9", _env_file=None)
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").json()["gateway_alert"] is None
        assert client.post("/gateway/alerts", json=alert).status_code == 204
        shown = client.get("/health").json()["gateway_alert"]
    assert {k: shown[k] for k in ("event", "message", "key_alias", "spend", "max_budget")} == {
        "event": "threshold_crossed", "message": "15% or less of budget remaining", "key_alias": "bursa-backend", "spend": 4.31, "max_budget": 5.0}
    assert shown["received_at"] and "3b9ea7dc" not in (tmp_path / "gateway-alert.json").read_text(encoding="utf-8")
    with TestClient(create_app(settings)) as client:           # kept across restarts
        assert client.get("/health").json()["gateway_alert"]["event"] == "threshold_crossed"
        assert client.post("/gateway/alerts", json={"event": 3}).status_code == 422


@pytest.mark.parametrize("field", ["spend", "max_budget", "soft_budget"])
@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_budget_alert_rejects_nonfinite_amounts(tmp_path, monkeypatch, field, value):
    fake_gateway_get(monkeypatch, {"/health/readiness": {"db": "connected"}})
    settings = Settings(bursa_data_dir=tmp_path, _env_file=None)
    with TestClient(create_app(settings)) as client:
        assert client.post("/gateway/alerts", json={"event": "budget_crossed", field: value}).status_code == 422
        assert client.get("/health").json()["gateway_alert"] is None


@pytest.mark.parametrize("stored", [
    {"event": "budget_crossed", "message": "Budget used up", "spend": float("nan"), "received_at": "2026-12-16T00:00:00+00:00"},
    {"event": "budget_crossed", "message": "Budget used up", "received_at": "invalid"},
    {"event": "budget_crossed", "message": "Budget used up", "received_at": "2026-12-16T00:00:00"},
    {}, [],
])
def test_health_ignores_invalid_persisted_alert(tmp_path, monkeypatch, stored):
    fake_gateway_get(monkeypatch, {"/health/readiness": {"db": "connected"}})
    (tmp_path / "gateway-alert.json").write_text(json.dumps(stored), encoding="utf-8")
    with TestClient(create_app(Settings(bursa_data_dir=tmp_path, _env_file=None))) as client:
        assert client.get("/health").json()["gateway_alert"] is None
