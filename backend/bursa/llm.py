"""Model calls through the LiteLLM gateway (design decisions §14).

Haiku: the Anthropic SDK sends the requests built in coverage, investigation and verification to the gateway's
own Anthropic-format endpoint (`<gateway>/v1/messages`). The body is the one the app always built; the gateway's
router retries 429 and 5xx answers, applies the model's timeout, works out the cost, charges the backend key's
budget and logs the call. The gateway holds ANTHROPIC_API_KEY;
the app sends only its own key on the gateway (BURSA_GATEWAY_KEY, or else the master key).

Local (Ollama): the OpenAI SDK sends chat completions to the gateway (`<gateway>/v1`), which routes them to
Ollama. Structured answers use a JSON schema (Ollama constrains its output to it); the investigator uses
function tools. The gateway's token counter sizes the request before it is sent.

Every call names its report as the gateway session and carries tags for its step and prompt version, so the
gateway's request log can be searched by report. Completions are sent once: retrying is the gateway's job.
Anthropic token counts alone use two SDK retries because LiteLLM's counting endpoint bypasses its router.
"""
import json
import re
from contextlib import contextmanager

LOCAL_PRICING = "Local model through the LiteLLM gateway: no API charge"
GATEWAY_PRICING = "Cost worked out by the LiteLLM gateway for this call (x-litellm-response-cost, from its model price list); verify billing with Anthropic"
NO_GATEWAY_COST = "The gateway did not report a cost for this call"
START_GATEWAY = r"Start it with .\scripts\start-gateway.ps1 (see the README), then resume."
# Only for a gateway that stops answering: each model's own timeout is set in gateway/models.yaml.
CLIENT_TIMEOUT = 3600


class ModelNotConfigured(Exception):
    pass


class RequestTooLarge(Exception):
    """The batch must be split: the request is too big to send, or the answer too long to receive."""


class OutputTooLong(RequestTooLarge):
    pass


# ---------------------------------------------------------------- clients

def gateway_key(settings):
    return settings.bursa_gateway_key or settings.litellm_master_key or "no-key"


def call_headers(observation, prompt_version):
    """Files the call in the gateway's request log: the report as the session; tags for the report, the step
    (the trace span's name, as in the Trace view) and the prompt version."""
    return {"x-litellm-session-id": observation.assessment_id,
            "x-litellm-tags": f"assessment:{observation.assessment_id},step:{observation.name},prompt:{prompt_version}"}


def anthropic_client(settings, headers):
    import anthropic
    return anthropic.Anthropic(api_key=gateway_key(settings), base_url=settings.gateway_url, max_retries=0,
                               timeout=CLIENT_TIMEOUT, default_headers=headers)


def openai_client(settings, headers):
    import openai
    return openai.OpenAI(api_key=gateway_key(settings), base_url=f"{settings.gateway_url}/v1", max_retries=0,
                         timeout=CLIENT_TIMEOUT, default_headers=headers)


def gateway_cost(headers):
    """Trace metadata from the gateway's answer: its cost for the call and its call id (to find the call in its
    request log)."""
    cost = headers.get("x-litellm-response-cost")
    return {"estimated_usd": float(cost) if cost is not None else None, "pricing_basis": GATEWAY_PRICING if cost is not None else NO_GATEWAY_COST,
            "gateway_call_id": headers.get("x-litellm-call-id")}


@contextmanager
def gateway_errors(settings):
    """Turn what a setting or a start fixes into ModelNotConfigured: the run stops at needs configuration and
    resumes once fixed. The gateway's own wording (LiteLLM 1.113.5, checked live). Other errors pass."""
    import anthropic
    import openai
    try:
        yield
    except (anthropic.APITimeoutError, openai.APITimeoutError):
        raise          # the gateway stopped answering for CLIENT_TIMEOUT: not a stopped gateway
    except (anthropic.APIConnectionError, openai.APIConnectionError) as error:
        raise ModelNotConfigured(f"Could not reach the model gateway at {settings.gateway_url}. {START_GATEWAY}") from error
    except (anthropic.AuthenticationError, openai.AuthenticationError) as error:
        raise ModelNotConfigured("The model gateway refused the backend's key (401). Check BURSA_GATEWAY_KEY (or, if it is empty, LITELLM_MASTER_KEY) "
                                 "in the .env file in the project root, which both the gateway and the backend read, and ANTHROPIC_API_KEY there "
                                 "for Haiku. Restart the gateway and the backend, then resume.") from error
    except (anthropic.APIStatusError, openai.APIStatusError) as error:
        text, model = str(error), settings.bursa_ollama_model
        if error.status_code in (400, 422) and re.search(r"budget_exceeded|Budget has been exceeded", text):
            spent = re.search(r"Current cost: ([\d.]+), Max budget: ([\d.]+)", text)
            amounts = f" (US${float(spent[1]):.2f} of US${float(spent[2]):.2f})" if spent else ""
            raise ModelNotConfigured(f"The backend's budget on the model gateway is used up{amounts}. Raise BURSA_GATEWAY_BUDGET_USD in the .env file "
                                     "and restart the gateway (or raise the bursa-backend key's budget in the LiteLLM portal), then resume. "
                                     "The budget also starts again when its period ends.") from error
        if error.status_code == 403 and re.search(r"key_model_access_denied|not available for this API key", text):
            denied = re.search(r"model '([^']+)'", text)
            raise ModelNotConfigured(f"The backend's gateway key may not use the model {denied[1] if denied else settings.model}. The start script "
                                     "registers the key with every model in gateway/models.yaml: add the model there if it is missing and "
                                     "restart the gateway, then resume.") from error
        if settings.local and error.status_code >= 500 and re.search(r"connect|refused", text, re.I) and re.search(r"ollama|11434", text, re.I):
            raise ModelNotConfigured(f"The gateway could not reach Ollama. Start Ollama (the Ollama app, or ollama serve) with the model "
                                     f"{model} pulled, then resume.") from error
        if settings.local and error.status_code == 400 and "Invalid model name" in text:
            raise ModelNotConfigured(f"The gateway does not list the model {model}. Add it to gateway/models.yaml (copy one of the "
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


def count_tokens(client, settings, request):
    """The gateway's token counter (/utils/token_counter) for the request: its messages and any tools, which the
    model reads as prompt text. A JSON schema is Ollama's output grammar, not prompt text, so it is not counted."""
    body = {"model": request["model"], "messages": request["messages"]} | ({"tools": request["tools"]} if request.get("tools") else {})
    return client.post(f"{settings.gateway_url}/utils/token_counter", body=body, cast_to=object)["total_tokens"]


def complete_local(settings, repository, assessment_id, observation, request, prompt_version):
    """Send one chat request through the gateway: size check, raw response kept as an artifact.
    Returns (choice, usage, response_artifact_id, trace metadata)."""
    limit = min(settings.bursa_model_input_limit, settings.bursa_ollama_context_tokens - request["max_tokens"])
    client = openai_client(settings, call_headers(observation, prompt_version))
    try:
        count = count_tokens(client, settings, request)
        observation.step("count_request_tokens", {"input_tokens": count, "limit": limit, "method": "LiteLLM token counter"})
        if count > limit:
            raise RequestTooLarge(f"Request has about {count} input tokens; the local model's limit is {limit} "
                                  f"(BURSA_OLLAMA_CONTEXT_TOKENS={settings.bursa_ollama_context_tokens} minus {request['max_tokens']} kept for the answer).")
        raw = client.chat.completions.with_raw_response.create(**request)
        response = raw.parse()
    finally:
        client.close()
    response_id = repository.artifact(assessment_id, "model_response", response.model_dump(mode="json"))
    usage = {"input_tokens": response.usage.prompt_tokens, "output_tokens": response.usage.completion_tokens} if response.usage else {}
    choice = response.choices[0]
    observation.step("model_response_received", {"response_artifact_id": response_id, "stop_reason": choice.finish_reason, "usage": usage, "model": response.model})
    # The count is the gateway's tokenizer, not the model's. Ollama cuts a prompt that does not fit its context
    # without saying so; an answer to a prompt larger than the limit is not used.
    if usage.get("input_tokens", 0) > limit:
        observation.finish({"response_artifact_id": response_id, "stop_reason": choice.finish_reason, "discarded": "prompt larger than the limit"}, **usage)
        raise RequestTooLarge(f"Ollama counted {usage['input_tokens']} input tokens (the gateway counted {count} beforehand); the local model's limit is {limit} "
                              f"(BURSA_OLLAMA_CONTEXT_TOKENS={settings.bursa_ollama_context_tokens} minus {request['max_tokens']} kept for the answer). "
                              "The answer was not used.")
    return choice, usage, response_id, local_metadata(settings, usage, prompt_version, raw.headers)


def local_metadata(settings, usage, prompt_version, headers):
    """A local model costs nothing; the gateway's figure is used if it reports one."""
    metadata = gateway_cost(headers)
    if metadata["estimated_usd"] is None:
        metadata |= {"estimated_usd": 0.0, "pricing_basis": LOCAL_PRICING}
    return {"model": settings.bursa_ollama_model, "prompt_version": prompt_version, **metadata, **usage}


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
