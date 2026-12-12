$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$env:HF_HOME = Join-Path (Get-Location) '.cache/huggingface'
uv run --cache-dir .cache/uv --frozen python -c "from pathlib import Path; from docling.utils.model_downloader import download_models; download_models(output_dir=Path('.cache/docling'), with_layout=True, with_tableformer=True, with_form_field_classifier=False, with_code_formula=False, with_picture_classifier=False, with_rapidocr=False)"
