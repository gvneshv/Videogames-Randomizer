<#
.SYNOPSIS
    Run the checks that must be green before every commit.

.DESCRIPTION
    1. pytest   - the whole test suite.
    2. pyright  - type check (skipped with a warning if pyright is not installed in the project environment).
    3. alembic  - migrations apply to an EMPTY database and then match the models, so a forgotten migration is caught here.
    4. import   - `app.main` imports, i.e. the application wiring is not broken.

    Run it from anywhere: it moves to the project root itself, restores your environment variables afterwards,
    and exits with 0 only if every step that ran passed (a skipped pyright does not fail the run).

    Why the environment variables are handled explicitly: tests/conftest.py fills in test values with `setdefault`,
    so a real SESSION_SECRET_KEY / STEAM_API_KEY / DATABASE_URL exported in your shell would win over them and cause a wave of confusing failures.
    The test step therefore runs with those three removed;
    the migration steps run with throwaway values and a temporary SQLite file, so they can never touch your real gamepicker.db.

.PARAMETER SkipTypes
    Skip pyright (it is the slowest step).

.EXAMPLE
    pwsh scripts/check.ps1

.EXAMPLE
    pwsh scripts/check.ps1 -SkipTypes
#>
[CmdletBinding()]
param(
    [switch]$SkipTypes
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# The script lives in <root>/scripts, and `poetry run` and the relative paths in the app both expect the project root.
Set-Location (Split-Path -Parent $PSScriptRoot)

$managedVars = 'SESSION_SECRET_KEY', 'STEAM_API_KEY', 'DATABASE_URL'
$savedEnv = @{}
foreach ($name in $managedVars) { $savedEnv[$name] = [Environment]::GetEnvironmentVariable($name) }

$results = New-Object System.Collections.Generic.List[object]

function Add-Result([string]$Step, [string]$Outcome) {
    $results.Add([pscustomobject]@{ Step = $Step; Outcome = $Outcome })
}

# Native commands do not throw on a non-zero exit code, so every step reports through $LASTEXITCODE.
function Invoke-Step([string]$Name, [scriptblock]$Body) {
    Write-Host "`n=== $Name" -ForegroundColor Cyan
    $global:LASTEXITCODE = 0
    & $Body
    Add-Result $Name $(if ($LASTEXITCODE -eq 0) { 'ok' } else { 'FAILED' })
}

$tempDb = $null
try {
    # 1. Tests, with no real settings leaking in (see .DESCRIPTION).
    foreach ($name in $managedVars) { [Environment]::SetEnvironmentVariable($name, $null) }
    Invoke-Step 'pytest' { poetry run pytest -q }

    # 2. Types.
    if ($SkipTypes) {
        Add-Result 'pyright' 'skipped (-SkipTypes)'
    }
    else {
        $global:LASTEXITCODE = 0
        poetry run pyright --version *> $null
        if ($LASTEXITCODE -ne 0) {
            Write-Host "`n=== pyright" -ForegroundColor Cyan
            Write-Warning 'pyright is not installed in the project environment; run: poetry add --group dev pyright'
            Add-Result 'pyright' 'skipped (not installed)'
        }
        else {
            Invoke-Step 'pyright' { poetry run pyright app tests }
        }
    }

    # 3 and 4.
    # Throwaway settings and a temporary database file.
    # Forward slashes: SQLAlchemy URLs want them, also on Windows.
    $tempDb = Join-Path ([System.IO.Path]::GetTempPath()) ("check-{0}.db" -f [guid]::NewGuid().ToString('N'))
    $env:DATABASE_URL = 'sqlite:///' + ($tempDb -replace '\\', '/')
    $env:SESSION_SECRET_KEY = 'check-only-secret'
    $env:STEAM_API_KEY = 'check-only-key'

    Invoke-Step 'alembic (upgrade + drift check)' {
        poetry run alembic upgrade head
        if ($LASTEXITCODE -eq 0) { poetry run alembic check }
    }
    Invoke-Step 'import app.main' { poetry run python -c "import app.main; print('import ok')" }
}
finally {
    foreach ($name in $managedVars) { [Environment]::SetEnvironmentVariable($name, $savedEnv[$name]) }
    if ($tempDb -and (Test-Path $tempDb)) { Remove-Item $tempDb -Force }
}

Write-Host "`n=== Summary" -ForegroundColor Cyan
# Plain formatted lines instead of Format-Table: that cmdlet prints nothing when the host has no console width (CI, redirected output).
foreach ($r in $results) {
    $color = if ($r.Outcome -eq 'FAILED') { 'Red' } elseif ($r.Outcome -eq 'ok') { 'Green' } else { 'Yellow' }
    Write-Host ('{0,-34} {1}' -f $r.Step, $r.Outcome) -ForegroundColor $color
}

$failed = @($results | Where-Object { $_.Outcome -eq 'FAILED' })
# An empty result list must never read as success (it would mean the script itself is broken).
if ($results.Count -eq 0 -or $failed.Count -gt 0) {
    Write-Host "`nChecks failed." -ForegroundColor Red
    exit 1
}
Write-Host "`nAll checks passed." -ForegroundColor Green
exit 0