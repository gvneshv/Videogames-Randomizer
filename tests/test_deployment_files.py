"""The production stack's files (docker-compose.prod.yml, docker/nginx, docker/ops, docker/pgbouncer, the env templates) keep the promises the rest of the project makes.

None of these files can be started by the test suite (it needs Docker), so what is guarded here is what can be checked by reading them:
the numbers and names that two files must agree on, and the rules that the privacy policy and docs/ARCHITECTURE.md rely on.
A red test means "two places that must say the same thing no longer do", and the message names both.
"""

import ipaddress
import re
from pathlib import Path

import pytest
import yaml

from app.config import Settings

ROOT = Path(__file__).resolve().parent.parent
DOCKER = ROOT / "docker"


def _text(path: str | Path) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def _code(path: str | Path) -> str:
    """A configuration file without its comment lines: a comment that explains why `$proxy_add_x_forwarded_for` is NOT used must not fail the check that it is not used."""
    return "\n".join(line for line in _text(path).splitlines() if not line.lstrip().startswith("#"))


def _compose() -> dict:
    return yaml.safe_load(_text("docker-compose.prod.yml"))


def _command(service: dict) -> list[str]:
    return [str(part) for part in service["command"]]


def _blocks(text: str, opener: re.Pattern[str]) -> list[str]:
    """The full text (braces included) of every `{ ... }` block whose header matches `opener`, nested blocks and all."""
    found = []
    for match in opener.finditer(text):
        depth, end = 0, match.end() - 1  # match.end() - 1 is the opening brace
        for index in range(end, len(text)):
            depth += {"{": 1, "}": -1}.get(text[index], 0)
            if depth == 0:
                found.append(text[match.start() : index + 1])
                break
    return found


def test_the_production_stack_never_shares_a_project_with_the_development_one():
    """Both compose files live in one folder, and Compose names a project after its folder: without an explicit name they would be ONE project,
    sharing the `pgdata` volume, so production would start on the development database and `down -v` on either stack would delete the other's data."""
    prod = _compose()
    dev = yaml.safe_load(_text("docker-compose.yml"))
    assert prod.get("name") and prod["name"] != dev.get("name"), "docker-compose.prod.yml needs its own top-level `name:`"
    # The checkout folder is called differently on different machines (here, on a laptop, in CI), so the repository's own name is checked as well.
    assert prod["name"] not in {ROOT.name.lower(), "videogames-randomizer"}, "the project name must not be the folder's name (the development stack's default)"
    assert set(prod["volumes"]) & set(dev["volumes"]) == {"pgdata"}, "this test documents WHY the name matters: both define pgdata"


# --- The address uvicorn trusts for X-Forwarded-For -------------------------------------------------------------------------------


def test_uvicorn_trusts_exactly_the_nginx_container_address_and_nothing_else():
    """The rate limits identify people by the address uvicorn reports.
    A `*` (or any other address) there lets a client forge it with its own header."""
    compose = _compose()
    command = _command(compose["services"]["app"])
    trusted = command[command.index("--forwarded-allow-ips") + 1]
    nginx_address = compose["services"]["nginx"]["networks"]["web"]["ipv4_address"]
    assert "--proxy-headers" in command
    assert trusted == nginx_address, f"the app trusts {trusted} but Nginx has the address {nginx_address} (docker-compose.prod.yml)"
    subnet = ipaddress.ip_network(compose["networks"]["web"]["ipam"]["config"][0]["subnet"])
    assert ipaddress.ip_address(nginx_address) in subnet, "Nginx's fixed address is outside the `web` network's subnet"


def test_nginx_states_the_client_address_itself_instead_of_appending_to_the_one_the_client_sent():
    proxy = _code("docker/nginx/snippets/proxy.conf")
    assert re.search(r"^proxy_set_header X-Forwarded-For \$remote_addr;", proxy, re.M)
    assert "proxy_add_x_forwarded_for" not in proxy  # appends to a client-supplied header: spoofable
    assert re.search(r"^proxy_set_header X-Forwarded-Proto \$scheme;", proxy, re.M)


def test_the_apps_own_error_pages_are_not_replaced_by_nginx():
    """The themed 404/429/500/503 pages explain what happened; the 404 even knows whether the person is signed in (docs/ARCHITECTURE.md, section 10, item 6)."""
    assert re.search(r"^proxy_intercept_errors off;", _code("docker/nginx/snippets/proxy.conf"), re.M)


# --- Logs: what is written, and for how long (the privacy policy's promise: at most 30 days) ------------------------------------------


def test_the_access_log_cannot_contain_a_query_string():
    """`$request`, `$request_uri`, `$args` and `$query_string` all include the query, which for the login callback is Steam's signed assertion.
    The Referer can hold one as well."""
    nginx = _code("docker/nginx/nginx.conf")
    match = re.search(r"log_format\s+privacy\s+(.*?);", nginx, re.S)
    assert match, "nginx.conf has no `log_format privacy`"
    fields = match.group(1)
    for forbidden in ("$request_uri", "$args", "$query_string", "$http_referer", "$request "):
        assert forbidden not in fields + " ", f"the access log format contains {forbidden.strip()}, which carries query strings"
    assert "$request_method $uri" in fields
    assert re.search(r"access_log\s+/var/log/nginx/access\.log\s+privacy;", nginx), "the access log must use the `privacy` format"


def test_nginx_log_rotation_keeps_less_than_the_thirty_days_the_policy_promises():
    config = _code("docker/ops/logrotate.conf")
    rotate = int(re.search(r"^\s*rotate (\d+)", config, re.M).group(1))  # type: ignore[union-attr]
    maxage = int(re.search(r"^\s*maxage (\d+)", config, re.M).group(1))  # type: ignore[union-attr]
    assert re.search(r"^\s*daily\s*$", config, re.M), "rotation must be by time, not by size: a quiet site would keep a few megabytes for months"
    # today's file (1 day) + `rotate` daily files; rotation itself runs once a day, so keep a day of margin below 30.
    assert rotate + 1 <= 29, f"{rotate} rotated files + today is more than 29 days of logs"
    assert maxage <= 29
    privacy = _text("app/templates/privacy.html")
    assert "at most 30 days" in privacy, "the privacy policy sentence about logs changed: re-check this test and docker/ops/logrotate.conf against it"


def test_the_rotation_service_covers_exactly_the_logs_nginx_writes():
    compose = _compose()
    assert "nginx-logs:/var/log/nginx" in compose["services"]["nginx"]["volumes"]
    assert "nginx-logs:/var/log/nginx" in compose["services"]["logrotate"]["volumes"]
    assert "/var/log/nginx/*.log" in _code("docker/ops/logrotate.conf")
    # No network for the service that runs as root and holds the log files.
    assert compose["services"]["logrotate"]["network_mode"] == "none"


def test_uvicorn_writes_no_access_log_and_the_app_no_log_file():
    """Nginx's log is the one request log (it is the one that is rotated by time); a second copy of every address would be kept by size only."""
    compose = _compose()
    assert "--no-access-log" in _command(compose["services"]["app"])
    assert compose["x-app-environment"]["LOG_FILE"] == ""  # several workers must not share one rotating file (app/log/setup.py)


# --- Backups ---------------------------------------------------------------------------------------------------------------------------


def test_backups_default_to_seven_days_and_can_never_be_configured_past_the_policy():
    script = _text("docker/ops/backup.sh")
    assert 'keep_days="${BACKUP_KEEP_DAYS:-7}"' in script
    assert '"$keep_days" -gt 29' in script, "the upper bound must stay below the 30 days the privacy policy promises"
    assert "BACKUP_KEEP_DAYS=7" in _text(".env.backup.example")
    assert "at most 30 days after the deletion" in _text("app/templates/privacy.html")


def test_the_backup_is_encrypted_with_a_public_key_and_leaves_the_machine():
    script = _text("docker/ops/backup.sh")
    assert "age --recipient" in script and "--decrypt" not in script, "the backup service must only be able to encrypt"
    assert "rclone copyto" in script
    # Pruning only after the upload, so a broken night never deletes the good older backups.
    assert script.index("rclone copyto") < script.index("-delete") < script.index("rclone delete")
    assert "pipefail" in script


def test_the_fernet_key_and_the_backup_services_secrets_stay_apart():
    """The Fernet key is backed up SEPARATELY from the database backups (docs/ARCHITECTURE.md, section 9): the service that stores backups must not hold it,
    and the app must not hold the off-site storage credentials."""
    compose = _compose()
    backup = compose["services"]["backup"]
    backup_env = set(backup["environment"])
    assert "USER_ID_ENCRYPTION_KEY" not in backup_env and "SESSION_SECRET_KEY" not in backup_env and "STEAM_API_KEY" not in backup_env
    assert backup["env_file"] == ".env.backup"
    for name in ("app", "migrate", "exports-cleanup"):
        env = set(compose["services"][name]["environment"])
        assert not [key for key in env if key.startswith(("BACKUP_", "RCLONE_", "PG"))], f"{name} receives backup or database-admin settings"
    assert "USER_ID_ENCRYPTION_KEY" not in _text(".env.backup.example")


def test_the_backup_dumps_through_postgres_directly_and_its_ops_image_matches_the_server_version():
    compose = _compose()
    assert compose["services"]["backup"]["environment"]["PGHOST"] == "postgres"  # pg_dump's long transaction does not suit PgBouncer
    server = compose["services"]["postgres"]["image"]
    ops = _text("docker/ops/Dockerfile")
    major = re.match(r"postgres:(\d+)", server).group(1)  # type: ignore[union-attr]
    assert re.search(rf"^FROM postgres:{major}\b", ops, re.M), f"pg_dump must come from the same major version as the server ({server})"


# --- Connections: workers x pool must fit under PgBouncer's limit -----------------------------------------------------------------------------


def test_the_default_workers_times_the_pool_fit_under_pgbouncers_client_limit():
    compose = _compose()
    command = _command(compose["services"]["app"])
    workers = int(re.search(r"\$\{WEB_WORKERS:-(\d+)\}", command[command.index("--workers") + 1]).group(1))  # type: ignore[union-attr]
    per_worker = Settings.model_fields["db_pool_size"].default + Settings.model_fields["db_max_overflow"].default
    limit = int(re.search(r"^max_client_conn\s*=\s*(\d+)", _text("docker/pgbouncer/pgbouncer.prod.ini"), re.M).group(1))  # type: ignore[union-attr]
    assert workers * per_worker < limit
    # The documented ceiling for WEB_WORKERS in .env.production.example (4 workers = 80 connections) must still be true as well.
    assert 4 * per_worker < limit


def test_the_production_pgbouncer_keeps_transaction_pooling_and_has_no_password_in_it():
    ini = _text("docker/pgbouncer/pgbouncer.prod.ini")
    assert re.search(r"^pool_mode\s*=\s*transaction", ini, re.M)  # the app is written for it (app/db/session.py)
    assert re.search(r"^auth_file\s*=\s*/tmp/userlist\.txt", ini, re.M)
    assert not list((DOCKER / "pgbouncer").glob("userlist.prod*")), "a credentials file for production must be generated at start-up, never committed"
    entry = "\n".join(_compose()["services"]["pgbouncer"]["entrypoint"])
    assert "$$POSTGRES_PASSWORD" in entry and "exec pgbouncer /etc/pgbouncer/pgbouncer.ini" in entry


# --- What is exposed ---------------------------------------------------------------------------------------------------------------------


def test_only_nginx_publishes_ports_and_only_80_and_443():
    services = _compose()["services"]
    published = {name: svc["ports"] for name, svc in services.items() if "ports" in svc}
    assert list(published) == ["nginx"], f"these services publish ports: {list(published)} (the app's own port must not be reachable from outside, docs/ARCHITECTURE.md, section 10, item 3)"
    assert published["nginx"] == ["80:80", "443:443"]


def test_the_database_side_has_no_route_to_the_internet_and_the_app_is_not_on_the_edge_network_alone():
    compose = _compose()
    assert compose["networks"]["backend"]["internal"] is True
    services = compose["services"]
    for name in ("postgres", "pgbouncer", "migrate"):
        assert services[name]["networks"] == ["backend"], f"{name} must only be on the internal `backend` network"
    assert "backend" in services["app"]["networks"] and "web" in services["app"]["networks"]  # needs the database AND Steam
    assert services["exports-cleanup"]["network_mode"] == "none"


def test_healthz_is_not_reachable_from_the_internet():
    """Every call runs a database query (docs/ARCHITECTURE.md, section 10, item 6).
    Docker's own healthcheck talks to the app directly."""
    site = _text("docker/nginx/conf.d/site.conf")
    blocks = _blocks(site, re.compile(r"location = /healthz\s*\{"))
    assert blocks and "return 404;" in blocks[0] and "proxy_pass" not in blocks[0]
    assert "127.0.0.1:8000/healthz" in "".join(_compose()["services"]["app"]["healthcheck"]["test"])


def test_every_nginx_location_that_sets_headers_repeats_hsts():
    """`add_header` is not inherited into a location that has its own: such a location silently loses the server-level HSTS."""
    site = _code("docker/nginx/conf.d/site.conf")
    offenders = []
    for block in _blocks(site, re.compile(r"^\s*location [^{]*\{", re.M)):
        header, _, rest = block.strip().partition("{")
        body = rest[: rest.rindex("}")]
        # Only the block's own directives count: a nested location is checked on its own turn.
        for nested in _blocks(body, re.compile(r"^\s*location [^{]*\{", re.M)):
            body = body.replace(nested, "")
        if "add_header" in body and "snippets/hsts.conf" not in body:
            offenders.append(header.strip())
    assert not offenders, f"these locations set headers but do not include snippets/hsts.conf: {offenders}"
    assert "max-age=31536000" in _code("docker/nginx/snippets/hsts.conf")
    # The 443 server itself (outside every location) must carry it too.
    server_level = site
    for block in _blocks(site, re.compile(r"^\s*location [^{]*\{", re.M)):
        server_level = server_level.replace(block, "")
    assert "include snippets/hsts.conf;" in server_level


def test_static_files_are_not_cached_for_a_year_unless_they_are_fonts():
    """app.css and the scripts keep their names between deploys, so a long cache would show people the previous version."""
    site = _text("docker/nginx/conf.d/site.conf")
    static = _blocks(site, re.compile(r"location /static/ \{"))[0]
    outer = static.split("location /static/fonts/")[0]
    assert "immutable" not in outer and 'Cache-Control "no-cache"' in outer
    fonts = _blocks(site, re.compile(r"location /static/fonts/ \{"))[0]
    assert "immutable" in fonts


# --- Files that must agree with the app --------------------------------------------------------------------------------------------------


def test_the_compose_environment_supplies_every_required_setting_and_only_real_ones():
    """A new required setting in app/config.py must reach the container, or the first deploy fails at start-up; a misspelt key is silently ignored by pydantic."""
    env = _compose()["x-app-environment"]
    fields = Settings.model_fields
    required = {name.upper() for name, field in fields.items() if field.is_required()}
    assert required <= set(env), f"docker-compose.prod.yml does not pass these required settings to the app: {sorted(required - set(env))}"
    known = {name.upper() for name in fields} | {"RATELIMIT_ENABLED"}  # SlowAPI reads this one itself (app/ratelimit.py)
    assert set(env) <= known, f"not a setting of the app: {sorted(set(env) - known)}"
    assert env["RATELIMIT_ENABLED"] == "true"
    assert env["MEDIA_DIR"].startswith("/data/") and env["EXPORT_DIR"].startswith("/data/")


def test_every_required_variable_of_the_compose_file_is_in_the_env_template_and_nothing_else_is():
    compose_text = _text("docker-compose.prod.yml")
    required = set(re.findall(r"\$\{([A-Z_]+):\?", compose_text))
    template = _text(".env.production.example")
    uncommented = set(re.findall(r"^([A-Z_]+)=", template, re.M))
    assert required <= uncommented, f".env.production.example lacks: {sorted(required - uncommented)}"
    used = set(re.findall(r"\$\{([A-Z_]+)[:?\-}]", compose_text))
    documented = uncommented | set(re.findall(r"^# ([A-Z_]+)=", template, re.M))
    assert documented <= used, f".env.production.example documents settings the compose file never reads: {sorted(documented - used)}"
    assert not re.search(r"^(STEAM_API_KEY|SESSION_SECRET_KEY|USER_ID_ENCRYPTION_KEY|POSTGRES_PASSWORD)=\S", template, re.M), "a real-looking secret in a committed template"


def test_the_daily_jobs_have_valid_times_and_do_not_collide_with_the_backup():
    compose = _compose()
    times = {}
    for name in ("exports-cleanup", "logrotate"):
        command = _command(compose["services"][name])
        assert command[0] == "daily.sh" and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", command[1])
        times[name] = command[1]
    assert "daily.sh 03:00 backup.sh" in "".join(_command(compose["services"]["backup"]))
    # Log rotation copies and truncates the logs; it must not run at the same minute as anything that is busy.
    assert len({*times.values(), "03:00"}) == 3
    assert "app.account.cleanup_exports" in _command(compose["services"]["exports-cleanup"])


# --- The images -------------------------------------------------------------------------------------------------------------------------


def test_the_app_image_runs_as_a_non_root_user_and_installs_only_the_locked_main_dependencies():
    dockerfile = _text("Dockerfile")
    assert re.search(r"^USER app$", dockerfile, re.M)
    assert "poetry install --only main --no-root" in dockerfile
    assert re.search(r"^FROM python:3\.\d+-slim-bookworm AS builder", dockerfile, re.M), "pin the Debian release as well as the Python version"
    assert dockerfile.count("slim-bookworm") == 2, "both stages must use the same base image"
    assert "COPY .env" not in dockerfile and "COPY . " not in dockerfile


def test_the_docker_context_is_a_whitelist_that_never_lets_secrets_in():
    """A blacklist must remember every future secret file; a whitelist fails safe."""
    lines = [line.strip() for line in _text(".dockerignore").splitlines() if line.strip() and not line.startswith("#")]
    assert lines[0] == "*"
    allowed = {line[1:] for line in lines if line.startswith("!")}
    for secret in (".env", ".env.production", ".env.backup", "certs", "exports", "media", "logs", ".git", "tests"):
        assert not any(entry.rstrip("/") == secret for entry in allowed), f".dockerignore lets {secret} into the image"
    assert {"app/", "alembic/", "docker/nginx/", "docker/ops/"} <= allowed


def test_the_nginx_image_pins_a_stable_branch_and_carries_the_static_files_and_their_licences():
    dockerfile = _text("docker/nginx/Dockerfile")
    assert re.search(r"^FROM nginx:1\.\d*[02468]-alpine$", dockerfile, re.M), "use a STABLE (even minor) Nginx branch, pinned: `latest` would move on its own"
    assert "COPY app/static /srv/static" in dockerfile
    assert "alias /srv/static/;" in _text("docker/nginx/conf.d/site.conf")


def test_files_built_into_linux_containers_keep_unix_line_endings():
    """A CR at the end of a line in a shell script or a Dockerfile continuation is a bug that only shows up inside the container."""
    rules = _text(".gitattributes")
    for pattern in ("Dockerfile", "docker/nginx/**", "docker/ops/**", "*.sh", "docker/pgbouncer/*"):
        assert re.search(rf"^{re.escape(pattern)}\s+text eol=lf", rules, re.M), f".gitattributes has no LF rule for {pattern}"


@pytest.mark.parametrize("name", ["daily.sh", "backup.sh", "restore.sh"])
def test_the_ops_scripts_are_strict_and_start_with_a_shebang(name):
    script = _text(f"docker/ops/{name}")
    assert script.startswith("#!/usr/bin/env bash\n")
    assert "\r" not in script
    assert re.search(r"^set -(Eeuo pipefail|u)$", script, re.M)


def test_the_real_secret_files_and_the_certificates_are_git_ignored():
    ignore = _text(".gitignore")
    for entry in (".env.production", ".env.backup", "certs/"):
        assert re.search(rf"^{re.escape(entry)}$", ignore, re.M), f"{entry} must be in .gitignore"


# --- Found on the first real run (Docker Desktop on Windows) ---------------------------------------------------------------------------


def test_the_nginx_image_does_not_link_its_logs_to_the_container_output():
    """The official image links access.log to /dev/stdout.
    The `nginx-logs` volume copies that link from the image on its first mount, so the "log files" would be pipes:
    IP addresses would live in Docker's own log (which is capped by size, not by the 30 days the policy promises),
    `tail` would hang and logrotate would have nothing to rotate.
    The Dockerfile must delete both links so that Nginx creates real files."""
    run_lines = [line for line in _code("docker/nginx/Dockerfile").splitlines() if line.startswith("RUN ")]
    removing = [line for line in run_lines if "rm -f" in line and "/var/log/nginx/access.log" in line and "/var/log/nginx/error.log" in line]
    assert removing, "docker/nginx/Dockerfile must `rm -f /var/log/nginx/access.log /var/log/nginx/error.log` (the image's links to stdout/stderr)"
    assert "/var/log/nginx" in _code("docker/nginx/nginx.conf") and _compose()["services"]["nginx"]["volumes"].count("nginx-logs:/var/log/nginx") == 1


def test_an_image_that_only_another_service_builds_is_never_pulled():
    """`up --build` pulls what it cannot find locally BEFORE the build has produced it: the first start printed `pull access denied for videogames-randomizer-app`.
    A service that names one of our own images without building it must say `pull_policy: never`."""
    services = _compose()["services"]
    ours = {name: s for name, s in services.items() if str(s.get("image", "")).startswith("videogames-randomizer-")}
    assert ours, "no service uses our own images any more: this test has nothing to guard"
    offenders = [name for name, s in ours.items() if "build" not in s and s.get("pull_policy") != "never"]
    assert not offenders, f"{offenders} use an image that is built by another service but would be pulled from Docker Hub: add `pull_policy: never`"


CONTAINER_FILES = [*sorted(p for p in DOCKER.rglob("*") if p.is_file()), ROOT / "Dockerfile", ROOT / ".dockerignore"]


@pytest.mark.parametrize("path", CONTAINER_FILES, ids=lambda p: str(p.relative_to(ROOT)).replace("\\", "/"))
def test_files_that_run_inside_linux_containers_have_unix_line_endings(path: Path):
    """A CR at the end of a line breaks a shell script's first line (`bash^M`), logrotate's configuration and PgBouncer's password file.
    `.gitattributes` forces LF for these paths; a red test here means the working tree was checked out before that rule applied (docs/LOCAL_DOCKER_TEST.md, section 3)."""
    assert b"\r" not in path.read_bytes(), f"{path.relative_to(ROOT)} has Windows line endings (CRLF); see docs/LOCAL_DOCKER_TEST.md, section 3"


@pytest.mark.parametrize(
    "dockerfile, marker",
    [
        ("Dockerfile", "sed -i 's/\\r$//' /usr/local/bin/daily.sh"),
        ("docker/ops/Dockerfile", "sed -i 's/\\r$//' /usr/local/bin/daily.sh /usr/local/bin/backup.sh /usr/local/bin/restore.sh /etc/logrotate.conf"),
        ("docker/nginx/Dockerfile", 'tr -d "\\015"'),
    ],
)
def test_every_image_strips_carriage_returns_from_the_files_it_copies_in(dockerfile: str, marker: str):
    """Defence in depth: even a CRLF checkout must not end up inside an image (the first run on Windows had logrotate refusing its own configuration)."""
    assert marker in _code(dockerfile), f"{dockerfile} no longer strips CRs from the files it copies in"