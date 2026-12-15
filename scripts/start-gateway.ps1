# Starts the LiteLLM gateway that every model call goes through (design decisions §14).
# The first run installs the pinned LiteLLM into .cache\gateway. Settings come from the project-root .env.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$version = '1.113.5'
$venv = '.cache\gateway'
$python = Join-Path $venv 'Scripts\python.exe'
$litellm = Join-Path $venv 'Scripts\litellm.exe'

# Load .env into this process: KEY=VALUE lines; comments and blank lines are skipped.
if (Test-Path -LiteralPath .env) {
  foreach ($line in Get-Content -LiteralPath .env) {
    if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
      [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2].Trim('"').Trim("'"), 'Process')
    }
  }
}
if (-not $env:LITELLM_MASTER_KEY -or -not $env:LITELLM_MASTER_KEY.StartsWith('sk-')) {
  throw 'Set LITELLM_MASTER_KEY (starting with sk-) in the .env file in the project root; see .env.example. The backend sends the same key.'
}
if (-not $env:OLLAMA_API_BASE) { $env:OLLAMA_API_BASE = 'http://127.0.0.1:11434' }
$url = [Uri]$(if ($env:BURSA_GATEWAY_URL) { $env:BURSA_GATEWAY_URL } else { 'http://127.0.0.1:4000' })

# The check prints nothing when LiteLLM is missing (an interrupted install): in Windows PowerShell 5.1 any stderr
# output here would stop the script under ErrorActionPreference Stop, before the reinstall below.
$installed = if (Test-Path -LiteralPath $python) {
  try { & $python -c "import importlib.metadata as m; print(next((d.version for d in m.distributions(name='litellm')), ''))" 2>$null } catch { '' }
} else { '' }
if ($installed -ne $version) {
  Write-Host "Installing LiteLLM $version into $venv (first run only)..."
  uv venv --cache-dir .cache/uv --python 3.13 --allow-existing $venv
  if ($LASTEXITCODE -ne 0) { throw 'Could not create the gateway environment.' }
  uv pip install --cache-dir .cache/uv --link-mode copy --python $python "litellm[proxy]==$version"
  if ($LASTEXITCODE -ne 0) { throw 'Could not install LiteLLM. Run this script again; on Windows a file being scanned can block the first attempt.' }
}
Write-Host "Gateway on $($url.Host):$($url.Port). Haiku key set: $([bool]$env:ANTHROPIC_API_KEY). Ollama at $env:OLLAMA_API_BASE."
& $litellm --config gateway\litellm.config.yaml --host $url.Host --port $url.Port
