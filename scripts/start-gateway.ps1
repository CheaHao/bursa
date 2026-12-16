# Starts the LiteLLM gateway that every model call goes through (design decisions §14).
# The first run installs the pinned LiteLLM into .cache\gateway. Settings come from the project-root .env.
# Dot-sourcing this file (tests/test_start_gateway.py) only defines the functions below.

function Read-DotEnv([string]$Path) {
  # KEY=VALUE lines, read as python-dotenv reads them (the backend reads .env through pydantic-settings), so the
  # gateway and the backend get the same LITELLM_MASTER_KEY: an optional "export ", a value in matching quotes kept
  # as written, otherwise trimmed and cut at " #" (a comment). Comment and blank lines are skipped.
  $values = [ordered]@{}
  foreach ($line in Get-Content -LiteralPath $Path) {
    if ($line -notmatch '^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_.]*)\s*=\s*(.*)$') { continue }
    $name, $value = $Matches[1], $Matches[2]
    if ($value -match '^"([^"]*)"' -or $value -match "^'([^']*)'") { $value = $Matches[1] }
    else { $value = ($value -replace '\s+#.*$', '').Trim() }
    $values[$name] = $value
  }
  $values
}

function Import-DotEnv([string]$Path) {
  # As in the backend, a variable already set in the environment wins over .env, and an empty value sets nothing.
  if (-not (Test-Path -LiteralPath $Path)) { return }
  $values = Read-DotEnv $Path
  foreach ($name in $values.Keys) {
    if ($values[$name] -and -not [Environment]::GetEnvironmentVariable($name, 'Process')) {
      [Environment]::SetEnvironmentVariable($name, $values[$name], 'Process')
    }
  }
}

function Get-LiteLLMVersion([string]$Python) {
  # Prints nothing when LiteLLM is missing (an interrupted install): in Windows PowerShell 5.1 any stderr output
  # here would stop the script under ErrorActionPreference Stop, before the reinstall.
  if (-not (Test-Path -LiteralPath $Python)) { return '' }
  try { "$(& $Python -c "import importlib.metadata as m; print(next((d.version for d in m.distributions(name='litellm')), ''))" 2>$null)".Trim() } catch { '' }
}

if ($MyInvocation.InvocationName -eq '.') { return }

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$version = '1.113.5'
$venv = '.cache\gateway'
$python = Join-Path $venv 'Scripts\python.exe'
$litellm = Join-Path $venv 'Scripts\litellm.exe'

Import-DotEnv '.env'
if (-not $env:LITELLM_MASTER_KEY -or -not $env:LITELLM_MASTER_KEY.StartsWith('sk-')) {
  throw 'Set LITELLM_MASTER_KEY (starting with sk-) in the .env file in the project root; see .env.example. The backend sends the same key.'
}
if (-not $env:OLLAMA_API_BASE) { $env:OLLAMA_API_BASE = 'http://127.0.0.1:11434' }
$url = [Uri]$(if ($env:BURSA_GATEWAY_URL) { $env:BURSA_GATEWAY_URL } else { 'http://127.0.0.1:4000' })

if ((Get-LiteLLMVersion $python) -ne $version) {
  Write-Host "Installing LiteLLM $version into $venv (first run only)..."
  uv venv --cache-dir .cache/uv --python 3.13 --allow-existing $venv
  if ($LASTEXITCODE -ne 0) { throw 'Could not create the gateway environment.' }
  uv pip install --cache-dir .cache/uv --link-mode copy --python $python "litellm[proxy]==$version"
  if ($LASTEXITCODE -ne 0) { throw 'Could not install LiteLLM. Run this script again; on Windows a file being scanned can block the first attempt.' }
}
Write-Host "Gateway on $($url.Host):$($url.Port). Haiku key set: $([bool]$env:ANTHROPIC_API_KEY). Ollama at $env:OLLAMA_API_BASE."
& $litellm --config gateway\litellm.config.yaml --host $url.Host --port $url.Port
