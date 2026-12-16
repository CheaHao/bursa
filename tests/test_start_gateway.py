"""scripts/start-gateway.ps1 reads .env as the backend does (python-dotenv, through pydantic-settings), so the
gateway and the backend agree on LITELLM_MASTER_KEY and ANTHROPIC_API_KEY; and its LiteLLM check survives an
interrupted install. Runs the script's own functions in Windows PowerShell."""
import json
import os
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-gateway.ps1"
POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(POWERSHELL is None, reason="needs Windows PowerShell")


def run(command, env=None):
    """Dot-source the script, which then only defines its functions, and run a command after it."""
    full = f"$ErrorActionPreference = 'Stop'; . '{SCRIPT}'; {command}"
    result = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", full],
                            capture_output=True, text=True, env=env, timeout=60, cwd=ROOT)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_env_file_is_read_as_the_backend_reads_it(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("\n".join([
        "# a comment", "", "PLAIN=value", "SPACED = spaced value  ", "COMMENTED=abc # a note", 'DOUBLE="abc # kept"',
        "SINGLE='single quoted'", "export EXPORTED=yes", "EMPTY=", "EQUALS=a=b=c", "URL=http://127.0.0.1:4000/path#frag",
        "LITELLM_MASTER_KEY=sk-bursa-123  # the gateway's key"]) + "\n", encoding="utf-8")
    read = json.loads(run(f"Read-DotEnv '{env_file}' | ConvertTo-Json -Compress"))
    assert read == dict(dotenv_values(env_file))
    assert read["LITELLM_MASTER_KEY"] == "sk-bursa-123" and read["DOUBLE"] == "abc # kept"


def test_env_file_does_not_override_the_environment(tmp_path):
    """pydantic-settings prefers an environment variable to .env; the gateway must use the same value."""
    env_file = tmp_path / ".env"
    env_file.write_text("PRESET=from-file\nEMPTY_IN_FILE=\nNEW=from-file\n", encoding="utf-8")
    env = {**os.environ, "PRESET": "from-environment", "EMPTY_IN_FILE": "kept"}
    env.pop("NEW", None)
    shown = "@{PRESET=$env:PRESET; EMPTY_IN_FILE=$env:EMPTY_IN_FILE; NEW=$env:NEW} | ConvertTo-Json -Compress"
    assert json.loads(run(f"Import-DotEnv '{env_file}'; {shown}", env=env)) == {"PRESET": "from-environment", "EMPTY_IN_FILE": "kept", "NEW": "from-file"}


@pytest.mark.skipif(find_spec("litellm") is not None, reason="needs an interpreter without LiteLLM")
def test_litellm_check_reports_nothing_after_an_interrupted_install():
    """Python's error output used to stop the script in Windows PowerShell 5.1 before it could reinstall."""
    assert run(f"Get-LiteLLMVersion '{sys.executable}'") == ""
    assert run(f"Get-LiteLLMVersion '{ROOT / 'no-such-folder' / 'python.exe'}'") == ""


def test_the_backend_key_may_use_every_model_the_gateway_lists():
    models = json.loads(run(f"ConvertTo-Json @(Get-GatewayModels '{ROOT / 'gateway' / 'models.yaml'}') -Compress"))
    assert models == ["claude-haiku-5-5", "qwen3.5:4b", "gemma4:12b", "qwen3.8:27b"]


def test_the_backend_key_gets_its_budget_and_limits():
    """BURSA_GATEWAY_BUDGET_USD for 30 days, an alert at 80% (soft budget), and request limits that stop a runaway
    loop but never a normal run (its calls are sent one after another)."""
    body = json.loads(run("Get-BackendKeySettings -Budget '12.5' -Models @('claude-haiku-5-5', 'qwen3.5:4b') | ConvertTo-Json -Compress"))
    assert body == {"key_alias": "bursa-backend", "models": ["claude-haiku-5-5", "qwen3.5:4b"], "max_budget": 12.5, "soft_budget": 10.0,
                    "budget_duration": "30d", "rpm_limit": 120, "tpm_limit": 2000000}
    assert json.loads(run("Get-BackendKeySettings -Budget '' -Models @('m') | ConvertTo-Json -Compress"))["max_budget"] == 5


def test_both_gateway_configs_share_the_models_file():
    import yaml
    gateway = ROOT / "gateway"
    full, basic = (yaml.safe_load((gateway / name).read_text(encoding="utf-8")) for name in ("litellm.config.yaml", "litellm.basic.config.yaml"))
    for config in (full, basic):
        assert config["include"] == ["models.yaml"] and "model_list" not in config and "router_settings" not in config
        assert config["general_settings"]["master_key"] == "os.environ/LITELLM_MASTER_KEY"
    # Only the full config has the database, the stored prompts and the budget alerts; neither has a cache.
    assert full["general_settings"]["database_url"] == "os.environ/DATABASE_URL" and full["general_settings"]["alerting"] == ["webhook"]
    assert "database_url" not in basic["general_settings"] and "alerting" not in basic["general_settings"]
    assert "cache" not in full["litellm_settings"] and "cache" not in basic["litellm_settings"]
    models = yaml.safe_load((gateway / "models.yaml").read_text(encoding="utf-8"))
    assert models["router_settings"] == {"num_retries": 2, "retry_after": 1, "retry_policy": {"TimeoutErrorRetries": 0}}
    for entry in models["model_list"]:
        assert entry["litellm_params"]["timeout"] > 0
        if entry["litellm_params"]["model"].startswith("ollama_chat/"):
            assert entry["model_info"]["health_check_max_tokens"] == 5


class FakeKeyGateway:
    """The gateway's key endpoints, as LiteLLM answers them: it stores a key's SHA-256 hash, never the key."""

    def __init__(self, stored=None):
        import hashlib
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urlsplit

        self.stored = hashlib.sha256(stored.encode()).hexdigest() if stored else None
        self.calls = []
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, body):
                data = json.dumps(body).encode()
                gateway.calls.append((self.command, urlsplit(self.path).path, status))
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urlsplit(self.path)
                gateway.urls.append(self.path)
                if url.path == "/key/list" and parse_qs(url.query).get("key_alias") == ["bursa-backend"]:
                    keys = [{"token": gateway.stored, "key_alias": "bursa-backend"}] if gateway.stored else []
                    return self.answer(200, {"keys": keys, "total_count": len(keys)})
                self.answer(404, {"error": "not found"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                gateway.urls.append(self.path)
                hashed = hashlib.sha256(body.get("key", "").encode()).hexdigest()
                if self.path == "/key/update":
                    return self.answer(200, {}) if hashed == gateway.stored else self.answer(404, {"detail": "Key not found."})
                if self.path == "/key/delete":
                    if gateway.stored and body.get("key_aliases") == ["bursa-backend"]:
                        gateway.stored = None
                        return self.answer(200, {})
                    return self.answer(404, {"error": "No keys found"})
                if self.path == "/key/generate":
                    gateway.stored = hashed
                    return self.answer(200, {"key": body["key"]})
                self.answer(404, {})

        self.urls = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def register(self, key):
        settings = "Get-BackendKeySettings -Budget '5' -Models @('claude-haiku-5-5')"
        try:
            return run(f"Register-BackendKey '{self.url}' 'sk-master' '{key}' ({settings})")
        finally:
            self.server.shutdown()


@pytest.mark.parametrize("stored, outcome, calls", [
    (None, "registered", [("GET", "/key/list"), ("POST", "/key/generate")]),
    ("sk-bursa-key", "updated", [("GET", "/key/list"), ("POST", "/key/update")]),
    ("sk-bursa-old", "replaced", [("GET", "/key/list"), ("POST", "/key/delete"), ("POST", "/key/generate")]),
], ids=["new", "same key", "key changed in .env"])
def test_the_backend_key_is_registered_without_a_failed_request(stored, outcome, calls):
    """The gateway logs every failed key request as an ERROR with a traceback, which reads like a fault on a normal
    first start. The script looks the alias up first and compares the key's hash, so no request fails; the key itself
    is never part of a URL, which the gateway's access log shows."""
    import hashlib
    gateway = FakeKeyGateway(stored)
    assert gateway.register("sk-bursa-key") == outcome
    assert [(method, path) for method, path, _ in gateway.calls] == calls
    assert all(status == 200 for _, _, status in gateway.calls)
    assert gateway.stored == hashlib.sha256(b"sk-bursa-key").hexdigest()
    assert not any("sk-bursa" in url for url in gateway.urls)
