$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
uv run --cache-dir .cache/uv --frozen uvicorn bursa.app:app --host 127.0.0.1 --port 8000 --workers 1
