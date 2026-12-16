"""Model calls through the LiteLLM gateway (design decisions §14).

Haiku: the Anthropic SDK is pointed at the gateway's Anthropic pass-through (`<gateway>/anthropic`), so the
requests built in coverage, investigation and verification reach Anthropic unchanged. The gateway holds
ANTHROPIC_API_KEY; the app sends only the gateway's key.

Local (Ollama): the OpenAI SDK sends chat completions to the gateway (`<gateway>/v1`), which routes them to
Ollama. Structured answers use a JSON schema (Ollama constrains its output to it); the investigator uses
function tools. Ollama has no token-counting endpoint, so the request size is estimated before sending.
"""
import json
import math
import re
import time
from contextlib import contextmanager

from bursa.tracing import safe_error

CHARS_PER_TOKEN = 3          # conservative for English and JSON; each trace keeps the estimate and the real count
LOCAL_PRICING = "Local model through the LiteLLM gateway: no API charge"
START_GATEWAY = r"Start it with .\scripts\start-gateway.ps1 (see the README), then resume."


class ModelNotConfigured(Exception):
    pass


class RequestTooLarge(Exception):
    """The batch must be split: the request is too big to send, or the answer too long to receive."""


class OutputTooLong(RequestTooLarge):
    pass


# ---------------------------------------------------------------- clients

def anthropic_client(settings, timeout):
    import anthropic
    return anthropic.Anthropic(api_key=settings.litellm_master_key or "no-key", base_url=f"{settings.gateway_url}/anthropic",
                               max_retries=0, timeout=timeout)


def openai_client(settings):
    import openai
    return openai.OpenAI(api_key=settings.litellm_master_key or "no-key", base_url=f"{settings.gateway_url}/v1",
                         max_retries=0, timeout=settings.bursa_ollama_timeout_seconds)


@contextmanager
def gateway_errors(settings):
    """Turn "the gateway (or Ollama behind it) is not running" and "the gateway refused the key" into
    ModelNotConfigured: the run stops at needs configuration and resumes once fixed. Other errors pass."""
    import anthropic
    import openai
    try:
        yield
    except (anthropic.APITimeoutError, openai.APITimeoutError):
        raise
    except (anthropic.APIConnectionError, openai.APIConnectionError) as error:
        raise ModelNotConfigured(f"Could not reach the model gateway at {settings.gateway_url}. {START_GATEWAY}") from error
    except (anthropic.AuthenticationError, openai.AuthenticationError) as error:
        raise ModelNotConfigured("The model gateway refused the request (401). Set LITELLM_MASTER_KEY in the .env file in the project root, "
                                 "which both the gateway and the backend read, and check ANTHROPIC_API_KEY there for Haiku. "
                                 "Restart the gateway and the backend, then resume.") from error
    except openai.APIStatusError as error:
        # The gateway's own wording (LiteLLM 1.113.5, checked live). Each is fixed by starting something or by a setting.
        text, model = str(error), settings.bursa_ollama_model
        if settings.local and error.status_code >= 500 and re.search(r"connect|refused", text, re.I) and re.search(r"ollama|11434", text, re.I):
            raise ModelNotConfigured(f"The gateway could not reach Ollama. Start Ollama (the Ollama app, or ollama serve) with the model "
                                     f"{model} pulled, then resume.") from error
        if settings.local and error.status_code == 400 and "Invalid model name" in text:
            raise ModelNotConfigured(f"The gateway does not list the model {model}. Add it to gateway/litellm.config.yaml (copy one of the "
                                     "Ollama entries there) and restart the gateway, or set BURSA_OLLAMA_MODEL to a model listed there "
                                     "and restart the backend; then resume.") from error
        if settings.local and error.status_code == 404 and re.search(r"ollama", text, re.I) and re.search(r"not found", text, re.I):
            raise ModelNotConfigured(f"Ollama does not have the model {model}. Pull it (ollama pull {model}), then resume.") from error
        raise


# ---------------------------------------------------------------- local requests

def inline_refs(schema):
    """The same JSON schema with every $ref replaced by its definition: small local models and Ollama's
    output grammar handle a flat schema more reliably than references."""
    definitions = schema.get("$defs", {})

    def resolve(node, seen=()):
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].rsplit("/", 1)[-1]
                if name in seen or name not in definitions:
                    raise ValueError(f"Cannot inline {node['$ref']}: a local model needs a flat schema without self-references.")
                # Keys beside the reference (a field's description) stay with the inlined definition.
                beside = {k: resolve(v, seen) for k, v in node.items() if k != "$ref"}
                return {**resolve(definitions[name], (*seen, name)), **beside}
            return {k: resolve(v, seen) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [resolve(v, seen) for v in node]
        return node
    return resolve(schema)


def json_format(model):
    """response_format asking for an object that matches a Pydantic model."""
    return {"type": "json_schema", "json_schema": {"name": model.__name__, "schema": inline_refs(model.model_json_schema()), "strict": True}}


def function_tools(definitions):
    """Anthropic-style tool definitions ({name, description, input_schema}) as OpenAI function tools."""
    return [{"type": "function", "function": {"name": d["name"], "description": d["description"], "parameters": inline_refs(d["input_schema"])}}
            for d in definitions]


def local_request(settings, system, user, max_tokens, **extra):
    return {"model": settings.bursa_ollama_model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "max_tokens": max_tokens, **extra,
            # Ollama options: the context window (see settings) and no hidden reasoning before the answer.
            "extra_body": {"num_ctx": settings.bursa_ollama_context_tokens, "think": False}}


def estimate_tokens(request):
    return math.ceil(len(json.dumps({k: v for k, v in request.items() if k != "extra_body"}, ensure_ascii=False)) / CHARS_PER_TOKEN)


def complete_local(settings, repository, assessment_id, observation, request):
    """Send one chat request through the gateway: size check, two retries on transient errors, raw response
    kept as an artifact. Returns (choice, usage, response_artifact_id)."""
    import openai
    limit = min(settings.bursa_model_input_limit, settings.bursa_ollama_context_tokens - request["max_tokens"])
    estimate = estimate_tokens(request)
    observation.step("count_request_tokens", {"input_tokens": estimate, "limit": limit, "method": f"estimate: request characters / {CHARS_PER_TOKEN}"})
    if estimate > limit:
        raise RequestTooLarge(f"Request has about {estimate} input tokens; the local model's limit is {limit} "
                              f"(BURSA_OLLAMA_CONTEXT_TOKENS={settings.bursa_ollama_context_tokens} minus {request['max_tokens']} kept for the answer).")
    client = openai_client(settings)
    try:
        for attempt in range(1, 4):
            try:
                response = client.chat.completions.create(**request)
                break
            except openai.APITimeoutError:
                raise          # the model is slow, not down: another attempt would wait BURSA_OLLAMA_TIMEOUT_SECONDS again
            except (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError) as error:
                observation.step("model_retry", {"attempt": attempt, "error": safe_error(error)})
                if attempt == 3:
                    raise
                time.sleep(attempt)
    finally:
        client.close()
    response_id = repository.artifact(assessment_id, "model_response", response.model_dump(mode="json"))
    usage = {"input_tokens": response.usage.prompt_tokens, "output_tokens": response.usage.completion_tokens} if response.usage else {}
    choice = response.choices[0]
    observation.step("model_response_received", {"response_artifact_id": response_id, "stop_reason": choice.finish_reason, "usage": usage, "model": response.model})
    # The estimate is only an estimate (measured 0.9x-1.3x of Ollama's count). Ollama cuts a prompt that does not
    # fit its context without saying so; an answer to a prompt larger than the limit is not used.
    if usage.get("input_tokens", 0) > limit:
        observation.finish({"response_artifact_id": response_id, "stop_reason": choice.finish_reason, "discarded": "prompt larger than the limit"}, **usage)
        raise RequestTooLarge(f"Ollama counted {usage['input_tokens']} input tokens (estimated {estimate}); the local model's limit is {limit} "
                              f"(BURSA_OLLAMA_CONTEXT_TOKENS={settings.bursa_ollama_context_tokens} minus {request['max_tokens']} kept for the answer). "
                              "The answer was not used.")
    return choice, usage, response_id


def local_metadata(settings, usage, prompt_version):
    return {"model": settings.bursa_ollama_model, "prompt_version": prompt_version, "estimated_usd": 0.0, "pricing_basis": LOCAL_PRICING, **usage}


def json_text(content):
    """The JSON object in an answer: without any reasoning block or code fence around it."""
    text = re.sub(r"<think>.*?</think>", "", content or "", flags=re.S).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if start != -1 and end > start else text


def tool_calls(message):
    """[{name, input}] from an answer's tool calls. Arguments that are not a JSON object are passed on under
    a key no tool accepts, so the call is refused as invalid arguments and the agent is told why. A model
    that writes its call as JSON text instead (LiteLLM's JSON-mode fallback) is read too."""
    found = []
    for call in message.tool_calls or []:
        try:
            arguments = json.loads(call.function.arguments or "{}")
        except json.JSONDecodeError:
            arguments = None
        found.append({"name": call.function.name, "input": arguments if isinstance(arguments, dict) else {"unparsed_arguments": call.function.arguments}})
    if found or not message.content:
        return found
    data = None
    for candidate in (message.content.strip(), json_text(message.content)):
        try:
            data = json.loads(candidate)
            break
        except json.JSONDecodeError:
            continue
    items = data.get("tool_calls", [data]) if isinstance(data, dict) else data if isinstance(data, list) else []
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("function"), dict):
            item = item["function"]          # OpenAI's own shape: {"type": "function", "function": {"name", "arguments"}}
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            arguments = item.get("arguments", item.get("parameters", {}))
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {"unparsed_arguments": arguments}
            found.append({"name": item["name"], "input": arguments if isinstance(arguments, dict) else {"unparsed_arguments": arguments}})
    return found
