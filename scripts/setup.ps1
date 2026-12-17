<#
SetuForge local setup helper.

Uses uv when available and otherwise creates a standard .venv. It copies only
the non-secret environment template; real provider credentials must be added by
the developer locally.
#>

$ErrorActionPreference = "Stop"

if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv venv
    uv sync
} else {
    python -m venv .venv
    & ".\.venv\Scripts\python.exe" -m pip install -e .
}

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
}

Write-Host "Setup complete. Add provider credentials to .env, then run:"
Write-Host "uv run uvicorn setuforge_app.api:app --app-dir codebase --reload"
Write-Host "or .\.venv\Scripts\uvicorn.exe setuforge_app.api:app --app-dir codebase --reload"
