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
