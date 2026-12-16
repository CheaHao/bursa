# Starts the LiteLLM gateway that every model call goes through (design decisions §14).
# The first run installs the pinned LiteLLM into .cache\gateway. Settings come from the project-root .env.
# With Docker running, it also starts the gateway's database (gateway\docker-compose.yml, data in
# .cache\gateway-db) and registers the backend's key (BURSA_GATEWAY_KEY) with its budget and limits.
# Without Docker, the gateway runs without its database: no request log, portal, budget or alerts.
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

function Get-PackageVersion([string]$Python, [string]$Name) {
  # Prints nothing when the package is missing (an interrupted install): in Windows PowerShell 5.1 any stderr output
  # here would stop the script under ErrorActionPreference Stop, before the reinstall.
  if (-not (Test-Path -LiteralPath $Python)) { return '' }
  try { "$(& $Python -c "import importlib.metadata as m; print(next((d.version for d in m.distributions(name='$Name')), ''))" 2>$null)".Trim() } catch { '' }
}

function Get-LiteLLMVersion([string]$Python) { Get-PackageVersion $Python 'litellm' }

function Get-GatewayModels([string]$Path) {
  # The model_name of every model in gateway\models.yaml: the backend's key may use each of them.
  foreach ($line in Get-Content -LiteralPath $Path) {
    if ($line -match '^\s*-\s*model_name:\s*(\S+)') { $Matches[1] }
  }
}

function Get-BackendKeySettings([string]$Budget, [string[]]$Models) {
  # The backend key's budget (BURSA_GATEWAY_BUDGET_USD, US$5 by default) for 30 days, with an alert at 80% (its
  # soft budget), and request limits that stop a runaway loop but never a normal run (calls go one at a time).
  $usd = if ($Budget) { [double]::Parse($Budget, [Globalization.CultureInfo]::InvariantCulture) } else { 5 }
  [ordered]@{ key_alias = 'bursa-backend'; models = @($Models); max_budget = $usd; soft_budget = [math]::Round($usd * 0.8, 2)
              budget_duration = '30d'; rpm_limit = 120; tpm_limit = 2000000 }
}

function Invoke-Native([scriptblock]$Command) {
  # Runs a native command and shows its output. Docker writes progress to stderr, which Windows PowerShell 5.1
  # would take for an error under ErrorActionPreference Stop. Returns whether it succeeded.
  $previous = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { & $Command 2>&1 | ForEach-Object { "  $_" } | Out-Host; $LASTEXITCODE -eq 0 } catch { $false } finally { $ErrorActionPreference = $previous }
}

function Test-Docker {
  if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { return $false }
  $previous = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try { docker info --format '{{.ServerVersion}}' 2>$null | Out-Null; $LASTEXITCODE -eq 0 } catch { $false } finally { $ErrorActionPreference = $previous }
}

function Wait-Gateway([string]$BaseUrl, [System.Diagnostics.Process]$Process) {
  # The first start with the database applies LiteLLM's migrations, which can take a few minutes.
  for ($i = 0; $i -lt 300; $i++) {
    if ($Process.HasExited) { return $false }
    try { if ((Invoke-RestMethod "$BaseUrl/health/readiness" -TimeoutSec 2).db -eq 'connected') { return $true } } catch { }
    Start-Sleep -Seconds 2
  }
  $false
}

function Get-KeyHash([string]$Key) {
  # The gateway stores a key as its SHA-256 hash (hex), never the key itself.
  $sha = [Security.Cryptography.SHA256]::Create()
  try { -join ($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($Key)) | ForEach-Object { $_.ToString('x2') }) } finally { $sha.Dispose() }
}

function Register-BackendKey([string]$BaseUrl, [string]$MasterKey, [string]$Key, $Settings) {
  # The key is the value in .env. Updating keeps its spend so far; a key that was replaced in .env is removed first,
  # as two keys cannot share the alias. The alias is looked up first, because the gateway logs every failed key
  # request as an error. The key never appears in a URL, so it stays out of the gateway's access log.
  $headers = @{ Authorization = "Bearer $MasterKey" }
  $body = [ordered]@{ key = $Key }
  foreach ($name in $Settings.Keys) { $body[$name] = $Settings[$name] }
  $json = 'application/json'
  $alias = [uri]::EscapeDataString($Settings.key_alias)
  $stored = @((Invoke-RestMethod "$BaseUrl/key/list?key_alias=$alias&return_full_object=true" -Headers $headers).keys)
  if (@($stored | Where-Object { $_.token -eq (Get-KeyHash $Key) }).Count -gt 0) {
    Invoke-RestMethod "$BaseUrl/key/update" -Method Post -Headers $headers -ContentType $json -Body ($body | ConvertTo-Json) | Out-Null
    return 'updated'
  }
  $outcome = 'registered'
  if ($stored.Count -gt 0) {
    Invoke-RestMethod "$BaseUrl/key/delete" -Method Post -Headers $headers -ContentType $json -Body (@{ key_aliases = @($Settings.key_alias) } | ConvertTo-Json) | Out-Null
    $outcome = 'replaced'
  }
  Invoke-RestMethod "$BaseUrl/key/generate" -Method Post -Headers $headers -ContentType $json -Body ($body | ConvertTo-Json) | Out-Null
  $outcome
}

if ($MyInvocation.InvocationName -eq '.') { return }

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$root = (Get-Location).Path
$version = '1.113.5'
$prismaVersion = '0.15.0'           # LiteLLM's database client; not part of litellm[proxy]
$venv = '.cache\gateway'
$python = Join-Path $venv 'Scripts\python.exe'
$litellm = Join-Path $venv 'Scripts\litellm.exe'
# LiteLLM prints a banner that a cp1252 console cannot encode.
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
# Prisma keeps its engines and its Node.js in these folders, inside the project rather than the user profile.
$env:PRISMA_HOME_DIR = Join-Path $root '.cache\prisma'
$env:PRISMA_NODEENV_CACHE_DIR = Join-Path $root '.cache\prisma\nodeenv'
$env:npm_config_cache = Join-Path $root '.cache\npm'

Import-DotEnv '.env'
if (-not $env:LITELLM_MASTER_KEY -or -not $env:LITELLM_MASTER_KEY.StartsWith('sk-')) {
  throw 'Set LITELLM_MASTER_KEY (starting with sk-) in the .env file in the project root; see .env.example.'
}
if ($env:BURSA_GATEWAY_KEY -and -not $env:BURSA_GATEWAY_KEY.StartsWith('sk-')) {
  throw 'BURSA_GATEWAY_KEY in the .env file must start with sk- (or be empty); see .env.example.'
}
if (-not $env:OLLAMA_API_BASE) { $env:OLLAMA_API_BASE = 'http://127.0.0.1:11434' }
$url = [Uri]$(if ($env:BURSA_GATEWAY_URL) { $env:BURSA_GATEWAY_URL } else { 'http://127.0.0.1:4000' })
$baseUrl = "http://$($url.Host):$($url.Port)"

if ((Get-LiteLLMVersion $python) -ne $version -or (Get-PackageVersion $python 'prisma') -ne $prismaVersion) {
  Write-Host "Installing LiteLLM $version into $venv (first run only)..."
  uv venv --cache-dir .cache/uv --python 3.13 --allow-existing $venv
  if ($LASTEXITCODE -ne 0) { throw 'Could not create the gateway environment.' }
  uv pip install --cache-dir .cache/uv --link-mode copy --python $python "litellm[proxy]==$version" "prisma==$prismaVersion"
  if ($LASTEXITCODE -ne 0) { throw 'Could not install LiteLLM. Run this script again; on Windows a file being scanned can block the first attempt.' }
}

$database = Test-Docker
if ($database) {
  Write-Host 'Starting the gateway database (Docker)...'
  if (-not (Invoke-Native { docker compose -f gateway\docker-compose.yml up -d --wait })) {
    throw 'Could not start the gateway database. See the Docker output above; port 5442 must be free.'
  }
  $env:DATABASE_URL = 'postgresql://litellm:bursa-local-only@127.0.0.1:5442/litellm'
  # Budget alerts go to the backend, which shows the latest one in Admin.
  if (-not $env:WEBHOOK_URL) { $env:WEBHOOK_URL = 'http://127.0.0.1:8000/gateway/alerts' }
  $previous = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  & $python -c 'from prisma import Prisma' 2>$null
  $generated = $LASTEXITCODE -eq 0
  $ErrorActionPreference = $previous
  if (-not $generated) {
    Write-Host 'Preparing the database client (first run only)...'
    Push-Location $venv
    $path = $env:PATH
    $env:PATH = "$(Join-Path $root "$venv\Scripts");$path"     # prisma generate runs prisma-client-py from here
    try { $ok = Invoke-Native { .\Scripts\python.exe -m prisma generate --schema Lib\site-packages\litellm\proxy\schema.prisma } }
    finally { $env:PATH = $path; Pop-Location }
    if (-not $ok) { throw 'Could not prepare the database client. Run this script again.' }
  }
  $config = 'gateway\litellm.config.yaml'
} else {
  Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue
  $config = 'gateway\litellm.basic.config.yaml'
  Write-Host 'Docker is not running: the gateway starts without its database.'
  Write-Host '  On:  every model call, retries, timeouts, the cost of each call, token counting.'
  Write-Host '  Off: the request log and portal (/ui), the backend key with its budget and limits, budget alerts.'
  if ($env:BURSA_GATEWAY_KEY) {
    Write-Warning 'BURSA_GATEWAY_KEY is set, but without its database the gateway accepts only LITELLM_MASTER_KEY. Start Docker and run this script again, or empty BURSA_GATEWAY_KEY and restart the backend.'
  }
}

Write-Host "Gateway on $baseUrl. Haiku key set: $([bool]$env:ANTHROPIC_API_KEY). Ollama at $env:OLLAMA_API_BASE."
$gateway = Start-Process -FilePath $litellm -ArgumentList @('--config', $config, '--host', $url.Host, '--port', $url.Port) -NoNewWindow -PassThru
try {
  if ($database) {
    if (-not (Wait-Gateway $baseUrl $gateway)) { throw 'The gateway did not become ready. See its output above.' }
    if ($env:BURSA_GATEWAY_KEY) {
      $settings = Get-BackendKeySettings $env:BURSA_GATEWAY_BUDGET_USD @(Get-GatewayModels 'gateway\models.yaml')
      $done = Register-BackendKey $baseUrl $env:LITELLM_MASTER_KEY $env:BURSA_GATEWAY_KEY $settings
      Write-Host "Backend key $done`: US`$$($settings.max_budget) per 30 days, alert at US`$$($settings.soft_budget); models $($settings.models -join ', ')."
    } else {
      Write-Warning 'BURSA_GATEWAY_KEY is empty: the backend sends the master key, with no budget or limits. Set it in .env (see .env.example) and run this script again.'
    }
    Write-Host "Portal: $baseUrl/ui (sign in with the user name admin and LITELLM_MASTER_KEY as the password)."
  }
  $gateway.WaitForExit()
} finally {
  if (-not $gateway.HasExited) { Stop-Process -Id $gateway.Id -Force }
}
