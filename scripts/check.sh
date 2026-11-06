#!/usr/bin/env bash
# Run the checks that must be green before every commit.
# The Linux/macOS twin of scripts/check.ps1: same steps, same order, same flags in bash spelling.
#
#   1. pytest (SQLite)     - the whole test suite on SQLite. Fast, and needs no Docker. Skip it with --skip-sqlite.
#   2. pytest (PostgreSQL) - the same suite on a real PostgreSQL server (`-p tests.pg_shim`, in the `gamepicker_test` database).
#                            SQLite is forgiving about types, time zones and locking, so this is the run that counts for anything touching the database.
#   3. pyright             - type check (skipped with a warning if pyright is not installed in the project environment).
#   4. alembic             - migrations apply to an EMPTY PostgreSQL database and then match the models, so a forgotten migration is caught here.
#                            The database is a scratch one (`gamepicker_check`), recreated on every run; your `gamepicker` database is never touched.
#   5. import              - `app.main` imports, i.e. the application wiring is not broken.
#
# Steps 2 and 4 need the PostgreSQL container: the script starts it (`docker compose up -d --wait postgres`) and waits until it is healthy.
# It talks to PostgreSQL directly (port 5432), not through PgBouncer.
# Without Docker, use --skip-postgres: step 4 then runs on a temporary SQLite file instead, and step 2 is skipped (reported, never silent).
#
# CHECK_PG_URL (optional) points the PostgreSQL steps at another server instead of the compose one, and then Docker is not used at all.
#
# Usage:  bash scripts/check.sh [--skip-types] [--skip-postgres] [--skip-sqlite] [-h|--help]
# Exit code: 0 only if every step that ran passed (a skipped step does not fail the run).
#
# Environment: the test steps need no special handling, because tests/conftest.py forces its own test settings whatever your shell or .env contain.
# The migration and import steps get throwaway values for the duration of ONE command each (a variable prefix, never `export`),
# so they can never touch your real database and there is nothing to restore afterwards.

set -u

skip_types=0 skip_postgres=0 skip_sqlite=0
for arg in "$@"; do
    case "$arg" in
        --skip-types) skip_types=1 ;;
        --skip-postgres) skip_postgres=1 ;;
        --skip-sqlite) skip_sqlite=1 ;;
        -h | --help) sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "Unknown option: $arg (see --help)" >&2; exit 2 ;;
    esac
done

# Skipping both test runs would let a "green" result mean nothing was tested.
if [ "$skip_sqlite" = 1 ] && [ "$skip_postgres" = 1 ]; then
    echo "--skip-sqlite and --skip-postgres together would run no tests at all." >&2
    exit 2
fi

# The script lives in <root>/scripts, and `poetry run` and the relative paths in the app both expect the project root.
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 2

# Colours only when a person is looking (not in CI logs or a redirected file).
if [ -t 1 ]; then cyan=$'\033[36m'; green=$'\033[32m'; yellow=$'\033[33m'; red=$'\033[31m'; reset=$'\033[0m'; else cyan='' green='' yellow='' red='' reset=''; fi

steps=() outcomes=()
add_result() { steps+=("$1"); outcomes+=("$2"); }

# Runs a command as one named step and records ok / FAILED from its exit code.
# Output goes straight to the terminal.
run_step() {
    local name="$1"; shift
    printf '\n%s=== %s%s\n' "$cyan" "$name" "$reset"
    if "$@"; then add_result "$name" ok; return 0; else add_result "$name" FAILED; return 1; fi
}

temp_db=""
# shellcheck disable=SC2317  # called through the EXIT trap, which shellcheck cannot see
cleanup() { [ -n "$temp_db" ] && rm -f "$temp_db"; }
trap cleanup EXIT

# 1. Tests on SQLite.
if [ "$skip_sqlite" = 1 ]; then add_result "pytest (SQLite)" "skipped (--skip-sqlite)"
else run_step "pytest (SQLite)" poetry run pytest -q; fi

# The direct PostgreSQL port of the compose stack, with its throwaway development credentials.
pg_url="${CHECK_PG_URL:-postgresql+psycopg://gamepicker:gamepicker@127.0.0.1:5432/gamepicker}"
pg_ready=0
if [ "$skip_postgres" = 1 ]; then
    add_result "pytest (PostgreSQL)" "skipped (--skip-postgres)"
else
    if [ -n "${CHECK_PG_URL:-}" ]; then
        pg_ready=1
    else
        # --wait returns only when the container's healthcheck passes; it fails loudly if Docker is not running.
        if run_step "docker compose (postgres)" docker compose up -d --wait postgres; then pg_ready=1
        else echo "${yellow}warning: PostgreSQL is not reachable: is Docker running? (Use --skip-postgres to skip these steps.)${reset}" >&2; fi
    fi
    if [ "$pg_ready" = 1 ]; then
        # 2. The same tests on PostgreSQL.
        # The plugin works in its own `<name>_test` database.
        run_step "pytest (PostgreSQL)" env PG_TEST_URL="$pg_url" poetry run pytest -q -p tests.pg_shim
    else
        add_result "pytest (PostgreSQL)" "FAILED (no server)"
    fi
fi

# 3.
# Types.
if [ "$skip_types" = 1 ]; then
    add_result "pyright" "skipped (--skip-types)"
elif ! poetry run pyright --version >/dev/null 2>&1; then
    printf '\n%s=== pyright%s\n' "$cyan" "$reset"
    echo "${yellow}warning: pyright is not installed in the project environment; run: poetry add --group dev pyright${reset}" >&2
    add_result "pyright" "skipped (not installed)"
else
    run_step "pyright" poetry run pyright app tests scripts
fi

# 4 and 5.
# Throwaway settings, and a database that is not yours.
# `env -u MIGRATION_DATABASE_URL`: a value from your .env/shell must not redirect the migrations.
# A valid Fernet key that protects nothing: the settings refuse to load without one.
throwaway=(
    env -u MIGRATION_DATABASE_URL
    SESSION_SECRET_KEY=check-only-secret
    USER_ID_ENCRYPTION_KEY=dGVzdC1rZXktZm9yLXRoZS10ZXN0LXN1aXRlLW9ubHk=
    STEAM_API_KEY=check-only-key
)
database_url=""
if [ "$skip_postgres" = 1 ]; then
    temp_db="$(mktemp "${TMPDIR:-/tmp}/check-XXXXXXXX.db")"
    database_url="sqlite:///$temp_db"
elif [ "$pg_ready" = 1 ]; then
    scratch="$(poetry run python scripts/reset_scratch_database.py "$pg_url" | tail -n 1)"
    if [ "${PIPESTATUS[0]}" = 0 ] && [ -n "$scratch" ]; then database_url="$scratch"
    else echo "${yellow}warning: Could not create the scratch database.${reset}" >&2; fi
fi

if [ -n "$database_url" ]; then
    # shellcheck disable=SC2317  # called by run_step below
    migrate() { "${throwaway[@]}" DATABASE_URL="$database_url" poetry run alembic upgrade head && "${throwaway[@]}" DATABASE_URL="$database_url" poetry run alembic check; }
    run_step "alembic (upgrade + drift check)" migrate
    run_step "import app.main" "${throwaway[@]}" DATABASE_URL="$database_url" poetry run python -c "import app.main; print('import ok')"
else
    add_result "alembic (upgrade + drift check)" "FAILED (no database)"
    add_result "import app.main" "skipped (no database)"
fi

printf '\n%s=== Summary%s\n' "$cyan" "$reset"
failed=0
for i in "${!steps[@]}"; do
    case "${outcomes[$i]}" in
        FAILED*) colour=$red; failed=1 ;;
        ok) colour=$green ;;
        *) colour=$yellow ;;
    esac
    printf '%s%-34s %s%s\n' "$colour" "${steps[$i]}" "${outcomes[$i]}" "$reset"
done

# An empty result list must never read as success (it would mean the script itself is broken).
if [ "${#steps[@]}" = 0 ] || [ "$failed" = 1 ]; then printf '\n%sChecks failed.%s\n' "$red" "$reset"; exit 1; fi
printf '\n%sAll checks passed.%s\n' "$green" "$reset"
exit 0