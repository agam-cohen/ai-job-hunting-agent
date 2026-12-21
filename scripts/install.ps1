# One-time setup: creates .venv, installs packages, creates .env from the template.
# Run from PowerShell:   powershell -ExecutionPolicy Bypass -File scripts\install.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$py = $null
foreach ($cand in @("py -3", "python", "python3")) {
    try { $v = & ([scriptblock]::Create("$cand --version")) 2>$null; if ($LASTEXITCODE -eq 0) { $py = $cand; break } } catch {}
}
if (-not $py) { Write-Error "Python 3.10+ not found. Install it from https://www.python.org/downloads/ (tick 'Add to PATH')." }
Write-Host "Using $py ($v)"

if (-not (Test-Path ".venv")) { & ([scriptblock]::Create("$py -m venv .venv")) }
& .\.venv\Scripts\python.exe -m pip install --upgrade pip | Out-Null
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt

if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env"; Write-Host "Created .env: open it and fill in your values." }

& .\.venv\Scripts\python.exe -m jobagent check-env
Write-Host "`nNext:"
Write-Host "  1) Fill .env (Gmail App Password, optional ANTHROPIC_API_KEY)"
Write-Host "  2) .\.venv\Scripts\python.exe -m jobagent test-email"
Write-Host "  3) .\.venv\Scripts\python.exe -m jobagent check-scrapers"
Write-Host "  4) .\.venv\Scripts\python.exe -m jobagent run --no-notify   (writes output\digests\*.html)"
Write-Host "  5) powershell -ExecutionPolicy Bypass -File scripts\setup_task.ps1   (daily 08:30)"
