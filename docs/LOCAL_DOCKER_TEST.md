# Trying the production stack on your own computer (Windows 11 or Linux)

This page is for testing `docker-compose.prod.yml` (Nginx, the app, PgBouncer, PostgreSQL, backups, log rotation) on a laptop, before there is a server.
It is **not** the daily development setup: for that, keep running `uvicorn` from Poetry and `docker compose up -d` for the database, as in the README.
`docs/DEPLOYMENT.md` is the reference for a real host; this page only translates it to a laptop and lists what a laptop can and cannot prove.

Every step has two forms, **PowerShell** (Windows 11, PowerShell 7, `pwsh`) and **bash** (Linux; tried on Ubuntu). Use the one for your system, in a terminal started in the repository root.
Where there is only one block, it works in both.

**Which Docker, on Linux:** install **Docker Engine** with the Compose plugin (Docker's own apt repository, or `docker.io` plus `docker-compose-v2` from Ubuntu), not Docker Desktop.
**Never the snap package.** `sudo snap install docker` (and the "Docker" offered by some Ubuntu installers) runs the daemon under its own AppArmor profile, which refuses to start any container that has `no-new-privileges` on: the containers die at once with `exec /bin/sh: operation not permitted` (exit code 255) and restart forever. This stack sets `no-new-privileges` on purpose (`docker-compose.prod.yml`, `x-hardening`), so it cannot run there.
Check what you have: `docker info --format '{{.DockerRootDir}}'` must NOT contain `/snap/` (and `snap list | grep docker` must print nothing). If it does: `sudo snap remove docker` (this also removes its images, containers and volumes), install Docker Engine from Docker's apt repository ([install guide](https://docs.docker.com/engine/install/ubuntu/)) or `sudo apt install docker.io docker-compose-v2`, then `sudo usermod -aG docker $USER` and log in again.
(Found on the author's Ubuntu laptop; the kernel log said `apparmor="DENIED" operation="exec" info="no new privs" profile="snap.docker.dockerd"`, and only `docker run --security-opt no-new-privileges:true ...` failed. `--cap-drop ALL` alone was fine.)
Docker Desktop on Linux runs everything inside a virtual machine, which brings its own sharing and networking problems; the author spent an hour just installing it on Ubuntu (the checks below were then run on it and passed). Docker Engine is my advice for being simpler, not something measured or tried.
After installing, let your user talk to the daemon, then log out and in again: `sudo usermod -aG docker $USER`.

## 1. What a local run proves, and what it cannot

| It can show | It cannot show |
|---|---|
| Every image builds and every service starts, in the right order (`migrate` before `app`) | The real TLS certificate and its renewal |
| The Nginx -> app -> PgBouncer -> PostgreSQL chain answers, and the themed 502/503 pages appear | That the client address is the real public one on a real host (on the laptops it showed local or public addresses, see section 7, check 5) |
| Backups are encrypted and written; log rotation, export clean-up and the "no query string in the log" promise work | Behaviour of your future host's firewall or IPv6 |
| `read_only` / `cap_drop` hardening does not stop the app | Real traffic: for that see "Load test" in the README (it does not use this stack) |

A check that fails here is information, not a verdict: write down the output and bring it back.

## 2. Once: prepare Docker

1. **Windows:** Docker Desktop must be running (the whale icon in the tray stops animating). Settings -> General -> **Use the WSL 2 based engine** should be ticked.
   **Linux:** the daemon must be running (`systemctl is-active docker` prints `active`) and `docker ps` must work without `sudo` (otherwise: the `usermod` line above, then log in again).
2. In the terminal:

   ```
   docker version
   docker compose version
   ```

   Both must print a client and a server part; Compose must be v2 (`v2.x`).
3. Ports 80 and 443 must be free. This prints nothing when they are:

   ```
   # PowerShell
   Get-NetTCPConnection -LocalPort 80,443 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalPort, OwningProcess
   # bash
   ss -ltnp '( sport = :80 or sport = :443 )'
   ```

   If something is listed, find it (Windows: `Get-Process -Id <OwningProcess>`; typical culprits: IIS, "World Wide Web Publishing Service", Skype, another web server. Linux: the `users:(...)` part of the line; typical culprits: Apache or Nginx installed as a service) and stop it.
   If Docker later says a port is "not available" although nothing is listed, Windows has reserved it: `netsh interface ipv4 show excludedportrange protocol=tcp`.
4. The stack's private network is `172.29.250.0/24`. See whether it collides with one you already have:

   ```
   # PowerShell
   docker network ls -q | ForEach-Object { docker network inspect $_ --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' }
   # bash
   docker network ls -q | xargs -r docker network inspect --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}'
   ```

   Nothing may mention `172.29.250`. (If it does, the subnet and the address `172.29.250.10` in `docker-compose.prod.yml` must change together; a test guards that they agree.)
5. The images the stack pulls must exist under the tags written in the compose file. The author could not check this (no Docker daemon, no access to the registry), so check it now; each line must print JSON, not an error:

   ```
   # PowerShell: append  | Select-Object -First 3      bash: append  | head -3
   docker manifest inspect nginx:1.30-alpine
   docker manifest inspect postgres:17-bookworm
   docker manifest inspect edoburu/pgbouncer:v1.26.0-p0
   ```

   If one says "no such manifest", stop and report the tag; do not guess a replacement.

The development database (`docker compose up -d` in this folder) can stay running: the production stack has its own project name (`videogames-randomizer-prod`), its own volumes and publishes only ports 80 and 443.
It never touches your development data. (`docker compose down -v` in this folder still deletes the *development* volume, as always; add `-f docker-compose.prod.yml` for the production one.)

## 3. Once: line endings (Windows; on Linux just run the test line)

On Linux Git writes LF and nothing here applies: run the pytest line below once to be sure and go on to section 4 (the Ubuntu run passed it, 18 tests).

Files that run inside Linux containers must have LF line endings, not Windows' CRLF. A CR at the end of a line breaks a shell script's first line (`bash^M: no such file`), logrotate's configuration
("lines must begin with a keyword or a filename") and PgBouncer's password file. `.gitattributes` forces LF for exactly these files, but it only applies to files Git writes **after** the rule exists:
the first real run of this guide found CRLF in `docker/nginx/conf.d/site.conf` and logrotate refusing `logrotate.conf` inside the image.

Since then the three images strip CRs from what they copy in, so a CRLF checkout no longer breaks the build. The test suite still reports it, because the same files are also read from your disk (PgBouncer's file is mounted, not copied):

```
poetry run pytest tests/ops/test_deployment_files.py -q -k line_endings      # all must pass
```

If any fail, find out why first (it takes a second, changes nothing):

```
git ls-files --eol docker Dockerfile .dockerignore
```

Read the columns: `i/lf` = stored with LF (good), `w/crlf` = your disk has CRLF (the problem), `attr/text eol=lf` = the rule is in force; **an empty `attr/` means your `.gitattributes` lacks the rules** (compare it with the repository's: it must contain the `*.sh`, `Dockerfile`, `.dockerignore`, `docker/nginx/**`, `docker/ops/**` and `docker/pgbouncer/*` lines).
With the rule in force and `w/crlf` still showing, the files were only written before the rule applied. Make Git rewrite them, **only when** `git status --short docker Dockerfile .dockerignore` prints nothing (everything is committed, so nothing is lost):

```
Remove-Item -Recurse -Force docker, Dockerfile, .dockerignore
git checkout -- docker Dockerfile .dockerignore
```

and run the pytest line above again.

## 4. Once: create the two secret files, and keep them LF

`.env.production` and `.env.backup` are read by Docker, not by Windows tools. A CR at the end of a value would become part of the value (a secret ending in an invisible character), and the example files in your working tree may have CRLF.
On Windows create the copies like this (it converts them), and later edit them with Notepad or VS Code, both of which keep the line endings they find. On Linux a plain copy is enough:

```
# bash
cp .env.production.example .env.production
cp .env.backup.example .env.backup
```

```
# PowerShell
foreach ($name in "production", "backup") {
    $text = (Get-Content ".env.$name.example" -Raw) -replace "`r`n", "`n"
    [IO.File]::WriteAllText((Join-Path $PWD ".env.$name"), $text, (New-Object Text.UTF8Encoding $false))
}
```

Generate the secrets (the first two need the Poetry environment; the third is a one-liner per system). Each command prints one value: copy it into `.env.production`.

```
poetry run python -c "import secrets; print(secrets.token_hex(32))"                                          # SESSION_SECRET_KEY
poetry run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"       # USER_ID_ENCRYPTION_KEY
[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLower()                # POSTGRES_PASSWORD (PowerShell)
openssl rand -hex 24                                                                                         # POSTGRES_PASSWORD (bash)
```

Then edit `.env.production` (`notepad .env.production` on Windows, any editor on Linux) and fill in:

| Key | For a local test |
|---|---|
| `STEAM_API_KEY` | Your real key if you want to try "Fetch my games"; any non-empty text otherwise (login and sync then fail, everything else works) |
| `APP_BASE_URL` | `https://localhost` (no trailing slash) |
| `SESSION_SECRET_KEY`, `USER_ID_ENCRYPTION_KEY`, `POSTGRES_PASSWORD` | the three values above. These are throwaway for a test, but the Fernet key still protects the test database's account IDs: if you keep that database, keep the key |
| `CONTACT_EMAIL` | any address |

### The backup file, for a test without a cloud account

The backup service refuses to start without an encryption key and an off-site target. For a test, make the key with the tools inside the ops image and let "off-site" be a folder inside the backup volume (a real off-site copy is a server-day job).

```
docker build -f docker/ops/Dockerfile -t videogames-randomizer-ops:prod .
docker run --rm --entrypoint age-keygen videogames-randomizer-ops:prod
```

It prints `# public key: age1...` and a line `AGE-SECRET-KEY-...`. Save the whole output in a file **outside the repository** (it is the private key: with it, backups can be opened; without it, never).
Then edit `.env.backup`: set `BACKUP_AGE_RECIPIENT=age1...` (the public key), `BACKUP_RCLONE_REMOTE=OFFSITE:/backups/offsite-test`, `RCLONE_CONFIG_OFFSITE_TYPE=local`,
and **delete** the other `RCLONE_CONFIG_OFFSITE_*` lines (provider, keys, endpoint): they belong to S3 and mean nothing to a local target.

## 5. Once: a certificate for `localhost`

Nginx will not start without `certs/fullchain.pem` and `certs/privkey.pem` (the `certs` folder is git-ignored). A self-signed one is enough here; the `alpine/openssl` image saves you from installing OpenSSL on Windows (on Linux `openssl` is usually installed: use it directly with the same options and `certs/...` paths, or the image as below with `$PWD`):

```
# PowerShell
New-Item -ItemType Directory -Force certs/acme | Out-Null
docker run --rm -v "${PWD}/certs:/certs" alpine/openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost" -keyout /certs/privkey.pem -out /certs/fullchain.pem

# bash
mkdir -p certs/acme
docker run --rm -v "$PWD/certs:/certs" alpine/openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost" -keyout /certs/privkey.pem -out /certs/fullchain.pem
```

On Linux the files may end up owned by root (the container wrote them); if Nginx cannot read them, `sudo chown -R "$USER" certs`.

(If that image is unavailable, Git for Windows ships the same program: `& "C:\Program Files\Git\usr\bin\openssl.exe" req ...` with the same options and `certs/...` paths.)

**Do not add this certificate to Windows' trusted certificates.** The stack sends an HSTS header for one year. Browsers ignore HSTS from a connection with a certificate error (which is what you want here),
but a *trusted* certificate would make your browser remember "`localhost` is HTTPS only" and then refuse `http://localhost:8000`, your development server, for a year. Click through the browser's warning instead.
If it has happened anyway: Chrome/Edge -> `chrome://net-internals/#hsts` -> "Delete domain security policies" -> `localhost`.

## 6. Start it

A shortcut for the long command (valid for this terminal window only):

```
# PowerShell
function dc { docker compose -f docker-compose.prod.yml --env-file .env.production @args }
# bash
dc() { docker compose -f docker-compose.prod.yml --env-file .env.production "$@"; }
```

Then, the first time (several minutes: it builds three images and downloads the base images):

```
dc up -d --build
dc ps
```

What a good result looks like: `postgres`, `pgbouncer`, `app`, `nginx` say `healthy` (the app takes up to a minute), `migrate` says `Exited (0)` (in Docker Desktop's window it is the one empty circle: it did its work and left; `dc ps -a` lists it on Linux), `exports-cleanup` and `logrotate` just say `Up` (they have no health check),
and `backup` shows `starting` until its first backup is written, then `healthy`.
If something is not right, in this order:

```
dc logs migrate          # a failed migration stops everything after it
dc logs app --tail 50
dc logs nginx --tail 50
dc logs backup --tail 50 # must end with "backup: done"
```

**If you started the stack before the log fix** (the Nginx image used to link its logs to the container output, so `tail` and `grep` on the log "file" hung and logrotate had nothing to rotate), the log volume still holds those links. Remove just that volume, then start again; nothing else is lost:

```
dc down
docker volume rm videogames-randomizer-prod_nginx-logs
dc up -d --build
```

Open `https://localhost/` in the browser, click through the certificate warning ("Advanced" -> "Continue to localhost"). You should see the app's login page.

## 7. The acceptance checks

These are the 14 checks of `docs/DEPLOYMENT.md`, section 8, translated. The commands are written for PowerShell, with the bash form where it differs. In PowerShell use `curl.exe` (with `.exe`: plain `curl` is a different command); in bash `curl`.
`-k` accepts the self-signed certificate. `NUL` (Windows) is `/dev/null` on Linux, and `` `n `` (PowerShell newline) is `\n`.
All 14 passed on Windows 11 with Docker Desktop, on Ubuntu with Docker Desktop for Linux, and on Ubuntu with a correctly installed Docker Engine (the setup recommended above; checks 12 skipped as written). The first Engine attempt had failed because of the snap package, not because of the project (see the top of this page). Every bash form below was run on Ubuntu; on Linux, replace `curl.exe` by `curl`, `NUL` by `/dev/null`, and `` `n `` by `\n`.

1. **Everything is up.** `dc ps` as above.
2. **HTTPS and HSTS.**
   `curl.exe -sk -o NUL -D - https://localhost/` (bash: `curl -sk -o /dev/null -D - https://localhost/`; a real GET that prints only the headers) -> `HTTP/2 200` and a `strict-transport-security` header. (`curl -I` sends HEAD, which the app's pages answer with `405 Method Not Allowed`; that is not a fault, and Nginx's own answers such as the redirect below do accept HEAD.)
   `curl.exe -sI "http://localhost/x?y=1"` -> `301` with `Location: https://localhost/x?y=1`.
3. **Only 80 and 443 are published.** `docker ps --format "table {{.Names}}\t{{.Ports}}"`: only the `nginx` row may show `0.0.0.0:80->80` and `0.0.0.0:443->443`. A bare `5432/tcp` or `8000/tcp` on other rows is only what the image declares, not a published port. (Do not test with `Test-NetConnection localhost -Port 5432`: if the development database is running, that port is open for a different reason.)
4. **`/healthz` is hidden.**
   `curl.exe -sk -o NUL -w "%{http_code}`n" https://localhost/healthz` -> `404`. (bash: `curl -sk -o /dev/null -w "%{http_code}\n" https://localhost/healthz`)
   `dc exec app python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/healthz').status)"` -> `200`.
5. **The client address.** Informational only here: `dc exec nginx tail -n 3 /var/log/nginx/access.log`. On Docker Desktop the first column is normally the virtual network's gateway (`172.29.250.1`) or another internal address, not yours; that is how Docker Desktop forwards ports.
   On the test runs (Windows 11 and Ubuntu) the line was reported as showing local or public addresses, not only the gateway; the exact values were not recorded, so treat what Docker Desktop shows as unpredictable. Either way it is **not** a verdict on your future host (there it must show the real public address; this check is repeated by hand on the server). If the command hangs, the log "file" is still the old link to the container output: see "If you started the stack before the log fix" above.
   What you can check here is that forged headers do not help. The login route allows 10 requests a minute per address **per worker process**, and there are two workers, so a handful of requests may all pass; send 40, slowly enough that Nginx's own limit does not answer:
   `1..40 | ForEach-Object { curl.exe -sk -X POST -d accept=1 -o NUL -w "%{http_code} " -H "X-Forwarded-For: 9.9.9.$_" https://localhost/auth/steam/login; Start-Sleep -Milliseconds 150 }`
   bash: `for i in $(seq 1 40); do curl -sk -X POST -d accept=1 -o /dev/null -w "%{http_code} " -H "X-Forwarded-For: 9.9.9.$i" https://localhost/auth/steam/login; sleep 0.15; done; echo`
   -> between 10 and 20 times `303` (each worker lets its own first 10 through), and `429` for all the rest. If **all 40** are `303`, the forged addresses are being believed: report it. (An earlier version of this page asked for 12 requests and "ten `307`, then `429`"; with two workers that was wrong, and the first real run rightly got twelve `307`.)
6. **No query strings in the access log.**
   `curl.exe -sk -o NUL "https://localhost/?probe=SHOULD-NOT-APPEAR"` (bash: `curl -sk -o /dev/null "https://localhost/?probe=SHOULD-NOT-APPEAR"`), then `dc exec nginx grep -c SHOULD-NOT-APPEAR /var/log/nginx/access.log` -> `0`.
7. **Static files come from Nginx.** `curl.exe -skI https://localhost/static/css/app.css` -> `cache-control: no-cache`, an `etag`, no `set-cookie`. Then ask again with that ETag (the first line stores it, the second sends it back): `$etag = ((curl.exe -skI https://localhost/static/css/app.css | Select-String '^etag:').Line -split ' ', 2)[1].Trim()` and `curl.exe -skI -H "If-None-Match: $etag" https://localhost/static/css/app.css` -> `304 Not Modified`.
   bash: `etag=$(curl -skI https://localhost/static/css/app.css | awk 'tolower($1)=="etag:" {print $2}' | tr -d '\r')`, then `curl -skI -H "If-None-Match: $etag" https://localhost/static/css/app.css`. (Typing the placeholder text itself as the header gets `200`, as it should: that is not a match.)
8. **Log rotation.** First `dc exec nginx ls -l /var/log/nginx`: `access.log` and `error.log` must be **regular files** (a line with `->` is the old link to the container output). Then `dc exec logrotate logrotate --force /etc/logrotate.conf` (silent when it works), and `dc exec nginx ls -l /var/log/nginx` again: a dated copy (`access.log-<date>`) appears and `access.log` is small again.
9. **A backup exists, is encrypted, and restores.** `dc logs backup --tail 5` ends in `backup: done`; `dc exec backup ls -l /backups /backups/offsite-test` shows the same `gamepicker-*.dump.age` file twice (the second is the "off-site" copy).
   The restore practice (DEPLOYMENT.md, section 4) needs `pg_restore` and `age` on your computer; on Windows (and on Linux without those tools) the simplest way is the ops image: mount the private-key file and the backup folder into `docker run --rm ... videogames-randomizer-ops:prod` and run the same two commands inside. Compare the row counts.
10. **Export clean-up.** Needs a real account in the database (log in once first, or skip): `dc exec app python -m app.account.export --account-id <steamid>` (the ID, the same 17 digits; it prints where the ZIP went and must not print an error), then `dc exec app touch -d '8 days ago' /data/exports/<steamid>.zip`, then `dc exec exports-cleanup python -m app.account.cleanup_exports` -> `1 copy deleted`. (An earlier version of this page passed the ID without `--account-id`: the export refused, `touch` then created an empty file, and the clean-up deleted that, which proved nothing.)
11. **The app-down page.** `dc stop app`; `curl.exe -sk -o NUL -w "%{http_code}`n" https://localhost/` (bash: `curl -sk -o /dev/null -w "%{http_code}\n" https://localhost/`) -> `502` and, in the browser, the "We'll be right back" page; `/static/css/app.css` still `200`. `dc start app`; the site is back within about 10 seconds.
12. **A migration failure stops the deploy.** Optional; skip it locally.
13. **No secrets in the images.** `docker run --rm --entrypoint sh videogames-randomizer-app:prod -c "ls -a /app; env | grep -c -E 'KEY|PASSWORD'"` shows no `.env*` file and `0`.
14. **A real Steam login.** Works with `APP_BASE_URL=https://localhost` and a real `STEAM_API_KEY` (tried on Windows 11 and on Ubuntu: it worked on both; the first login was slow on Windows, which was not investigated, and noticeably faster on Ubuntu). The second login 10+ minutes later is still worth doing.

### The database outage page, for real

`dc stop pgbouncer`, then open `https://localhost/` in the browser (signed in, or any page that reads the database): the themed "Database unavailable" page with HTTP 503 must appear, and `dc logs app --tail 5` must show **one line** per request, no traceback.
`dc start pgbouncer`; the site recovers by itself within seconds.

## 8. Stop, restart, start over

```
dc stop                 # stop everything, keep the data (the next `dc up -d` continues)
dc down                 # remove the containers, keep the data volumes
dc down -v              # remove the containers AND the production test data (volumes pgdata, appdata, backups, nginx-logs of this stack only)
docker image ls "videogames-randomizer-*"          # the three images this stack built (bash: the same, the quotes are fine)
```

After editing `.env.production` run `dc up -d` again: Compose recreates what changed. After pulling new code, `dc up -d --build`.

## 9. The load test is separate

Load numbers come from `scripts/load_test.py` against `uvicorn` and the *development* PgBouncer, with the rate limits off; see the README, "Load test". It deliberately does not go through this stack: Nginx's own per-IP limit
would answer 429, and a laptop running Docker Desktop's virtual machine, the load generator and the servers at once says more about the laptop than about the design.

What the first real runs (Windows 11, then Ubuntu) taught:

- **The big stalls were the application's, and are fixed.** Both machines showed the same pattern at 15-50 people: medians of 10+ s, timeouts, 503s and `QueuePool limit ... reached` in the server log, with a healthy database path and no event-loop block.
  The cause was requests holding database connections while they waited for a worker thread (details and measurements: `docs/ARCHITECTURE.md`, "Database sessions and connections"). The fix is `run_db` in `app/db/session.py`. It is confirmed in the author's sandbox (50 people on fresh data: p95 16 s -> 207 ms, no errors);
  **not yet confirmed on your machine: repeat the ladder below after pulling the change and report the tables, good or bad.**
- **Start the server with one worker on Windows**: `poetry run uvicorn app.main:app --no-access-log`. With `--workers 2` one worker crashed at start-up (`OSError: [WinError 10022]` from `sock.listen`; uvicorn restarted it, so the run went on). I do not know the cause (it may be Windows with Python 3.14). On Linux add `--workers 2`; production runs on Linux.
- **Do not run 50 people first.** Climb, and keep every table. The seed now runs `ANALYZE` (without it a run right after the seed was 5 times slower in the sandbox), and the library page does real work for every game (about 25-35 ms of CPU for 1500 games in the sandbox, more on a laptop that is also running Docker):

```
poetry run python -m scripts.db_latency                                   # first: how slow is opening a connection / one query? (a healthy machine: ~10 ms and ~1 ms)
poetry run python -m scripts.load_test run --users 1 --duration 20      # one person alone: the cost of a single request on this machine
poetry run python -m scripts.load_test run --users 5 --duration 30
poetry run python -m scripts.load_test run --users 15 --duration 30
poetry run python -m scripts.load_test run --users 30 --duration 30
poetry run python -m scripts.load_test run --users 50 --duration 60
```

  If a run is bad, repeat it before believing it, and while it is bad look at the database as well as the application:
  `docker compose exec postgres psql -U gamepicker -d gamepicker -c "select state, wait_event_type, now() - query_start as running, left(query, 50) from pg_stat_activity where datname = 'gamepicker' order by running desc nulls last limit 15"` and
  `docker compose exec pgbouncer psql -p 5432 -U gamepicker pgbouncer -c "show pools"` (the user and port may differ with your PgBouncer image; a growing `cl_waiting` means requests are waiting for a database connection, and many `idle in transaction` rows mean a request is holding a connection while it waits: the thing the fix removes).
  The server log is the other half: `QueuePool limit ... reached` lines mean requests waited for a connection.

  The row where the 95th percentile jumps is the knee of the curve: that is the number worth knowing, and a knee near 10 people on a laptop is not a verdict on a server.
