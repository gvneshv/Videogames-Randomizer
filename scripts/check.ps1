<#
.SYNOPSIS
    Run the checks that must be green before every commit.

.DESCRIPTION
    1. pytest (SQLite)     - the whole test suite on in-memory SQLite.
                             Fast, and needs no Docker.
                             Skip it with -SkipSqlite when you only care about PostgreSQL (the run that counts for anything touching the database).
    2. pytest (PostgreSQL) - the same suite on a real PostgreSQL server (`-p tests.pg_shim`, in the `gamepicker_test` database).
                             SQLite is forgiving about types, time zones and locking, so this is the run that counts for anything touching the database.
    3. pyright             - type check (skipped with a warning if pyright is not installed in the project environment).
    4. alembic             - migrations apply to an EMPTY PostgreSQL database and then match the models, so a forgotten migration is caught here.
                             The database is a scratch one (`gamepicker_check`), recreated on every run; your `gamepicker` database is never touched.
    5. import              - `app.main` imports, i.e. the application wiring is not broken.

    Steps 2 and 4 need the PostgreSQL container: the script starts it (`docker compose up -d --wait postgres`) and waits until it is healthy.
    It talks to PostgreSQL directly (port 5432), not through PgBouncer.
    Without Docker, use -SkipPostgres: step 4 then runs on a temporary SQLite file instead, and step 2 is skipped (reported, never silent).

    Run it from anywhere: it moves to the project root itself, restores your environment variables afterwards,
    and exits with 0 only if every step that ran passed (a skipped step does not fail the run).

    Environment variables: the test steps need no special handling, because tests/conftest.py forces its own test settings whatever your shell or .env contain.
    The migration and import steps run with throwaway values, so they can never touch your real database; your own variables are restored afterwards.
    CHECK_PG_URL (optional) points the PostgreSQL steps at another server instead of the compose one, and then Docker is not used at all.

.PARAMETER SkipTypes
    Skip pyright (it is the slowest step).

.PARAMETER SkipPostgres
    Skip everything that needs a PostgreSQL server (see above).

.PARAMETER SkipSqlite
    Skip the SQLite test run.
    Cannot be combined with -SkipPostgres (that would run no tests at all).

.EXAMPLE
    pwsh scripts/check.ps1

.EXAMPLE
    pwsh scripts/check.ps1 -SkipTypes

.EXAMPLE
    pwsh scripts/check.ps1 -SkipSqlite
#>
[CmdletBinding()]
param(
    [switch]$SkipTypes,
    [switch]$SkipPostgres,
    [switch]$SkipSqlite
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Skipping both test runs would let a "green" result mean nothing was tested.
if ($SkipSqlite -and $SkipPostgres) { throw '-SkipSqlite and -SkipPostgres together would run no tests at all.' }

# The script lives in <root>/scripts, and `poetry run` and the relative paths in the app both expect the project root.
Set-Location (Split-Path -Parent $PSScriptRoot)

$managedVars = 'SESSION_SECRET_KEY', 'USER_ID_ENCRYPTION_KEY', 'STEAM_API_KEY', 'DATABASE_URL', 'MIGRATION_DATABASE_URL', 'PG_TEST_URL'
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
    # 1. Tests on SQLite.
    # conftest.py pins the test settings itself, so nothing from your environment can leak in.
    if ($SkipSqlite) { Add-Result 'pytest (SQLite)' 'skipped (-SkipSqlite)' }
    else { Invoke-Step 'pytest (SQLite)' { poetry run pytest -q } }

    # The direct PostgreSQL port of the compose stack, with its throwaway development credentials.
    # 127.0.0.1, not `localhost`: on Windows `localhost` tries IPv6 first, which Docker does not serve, and each new connection waits ~2 s for the refusal.
    $pgUrl = if ($env:CHECK_PG_URL) { $env:CHECK_PG_URL } else { 'postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker' }
    $pgReady = $false
    if ($SkipPostgres) {
        Add-Result 'pytest (PostgreSQL)' 'skipped (-SkipPostgres)'
    }
    else {
        if ($env:CHECK_PG_URL) { $pgReady = $true }
        else {
            # --wait returns only when the container's healthcheck passes; it fails loudly if Docker is not running.
            Invoke-Step 'docker compose (postgres)' { docker compose up -d --wait postgres }
            $pgReady = ($results[$results.Count - 1].Outcome -eq 'ok')
            if (-not $pgReady) { Write-Warning 'PostgreSQL is not reachable: is Docker running? (Use -SkipPostgres to skip these steps.)' }
        }
        if ($pgReady) {
            # 2. The same tests on PostgreSQL.
            # The plugin works in its own `<name>_test` database.
            $env:PG_TEST_URL = $pgUrl
            Invoke-Step 'pytest (PostgreSQL)' { poetry run pytest -q -p tests.pg_shim }
            $env:PG_TEST_URL = $null
        }
        else {
            Add-Result 'pytest (PostgreSQL)' 'FAILED (no server)'
        }
    }

    # 3. Types.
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
            Invoke-Step 'pyright' { poetry run pyright app tests scripts }
        }
    }

    # 4 and 5.
    # Throwaway settings, and a database that is not yours.
    $env:SESSION_SECRET_KEY = 'check-only-secret'
    $env:USER_ID_ENCRYPTION_KEY = 'dGVzdC1rZXktZm9yLXRoZS10ZXN0LXN1aXRlLW9ubHk='   # a valid Fernet key that protects nothing; the settings refuse to load without one
    $env:STEAM_API_KEY = 'check-only-key'
    $env:MIGRATION_DATABASE_URL = $null   # a value from your .env/shell must not redirect the migrations

    if ($SkipPostgres) {
        # Forward slashes: SQLAlchemy URLs want them, also on Windows.
        $tempDb = Join-Path ([System.IO.Path]::GetTempPath()) ("check-{0}.db" -f [guid]::NewGuid().ToString('N'))
        $env:DATABASE_URL = 'sqlite:///' + ($tempDb -replace '\\', '/')
    }
    elseif ($pgReady) {
        $global:LASTEXITCODE = 0
        $scratchUrl = poetry run python scripts/reset_scratch_database.py $pgUrl | Select-Object -Last 1
        if ($LASTEXITCODE -eq 0 -and $scratchUrl) { $env:DATABASE_URL = $scratchUrl }
        else { $env:DATABASE_URL = $null; Write-Warning 'Could not create the scratch database.' }
    }
    else {
        $env:DATABASE_URL = $null
    }

    if ($env:DATABASE_URL) {
        Invoke-Step 'alembic (upgrade + drift check)' {
            poetry run alembic upgrade head
            if ($LASTEXITCODE -eq 0) { poetry run alembic check }
        }
        Invoke-Step 'import app.main' { poetry run python -c "import app.main; print('import ok')" }
    }
    else {
        Add-Result 'alembic (upgrade + drift check)' 'FAILED (no database)'
        Add-Result 'import app.main' 'skipped (no database)'
    }
}
finally {
    foreach ($name in $managedVars) { [Environment]::SetEnvironmentVariable($name, $savedEnv[$name]) }
    if ($tempDb -and (Test-Path $tempDb)) { Remove-Item $tempDb -Force }
}

Write-Host "`n=== Summary" -ForegroundColor Cyan
# Plain formatted lines instead of Format-Table: that cmdlet prints nothing when the host has no console width (CI, redirected output).
foreach ($r in $results) {
    $color = if ($r.Outcome -like 'FAILED*') { 'Red' } elseif ($r.Outcome -eq 'ok') { 'Green' } else { 'Yellow' }
    Write-Host ('{0,-34} {1}' -f $r.Step, $r.Outcome) -ForegroundColor $color
}

$failed = @($results | Where-Object { $_.Outcome -like 'FAILED*' })
# An empty result list must never read as success (it would mean the script itself is broken).
if ($results.Count -eq 0 -or $failed.Count -gt 0) {
    Write-Host "`nChecks failed." -ForegroundColor Red
    exit 1
}
Write-Host "`nAll checks passed." -ForegroundColor Green
exit 0