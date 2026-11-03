# Trying the production stack on your own Windows 11 machine

This page is for testing `docker-compose.prod.yml` (Nginx, the app, PgBouncer, PostgreSQL, backups, log rotation) on a laptop with Docker Desktop, before there is a server.
It is **not** the daily development setup: for that, keep running `uvicorn` from Poetry and `docker compose up -d` for the database, as in the README.
`docs/DEPLOYMENT.md` is the reference for a real host; this page only translates it to Windows and lists what a laptop can and cannot prove.

Commands are for **PowerShell 7** (`pwsh`), started in the repository root.

## 1. What a local run proves, and what it cannot

| It can show | It cannot show |
|---|---|
| Every image builds and every service starts, in the right order (`migrate` before `app`) | The real TLS certificate and its renewal |
| The Nginx -> app -> PgBouncer -> PostgreSQL chain answers, and the themed 502/503 pages appear | The real client address (Docker Desktop hides it, see section 6) |
| Backups are encrypted and written; log rotation, export clean-up and the "no query string in the log" promise work | Behaviour of your future host's firewall, Docker engine or IPv6 |
| `read_only` / `cap_drop` hardening does not stop the app | Real traffic: for that see "Load test" in the README (it does not use this stack) |

A check that fails here is information, not a verdict: write down the output and bring it back.

## 2. Once: prepare Docker Desktop

1. Docker Desktop must be running (the whale icon in the tray stops animating). Settings -> General -> **Use the WSL 2 based engine** should be ticked.
2. In the terminal:

   ```
   docker version
   docker compose version
   ```

   Both must print a client and a server part; Compose must be v2 (`v2.x`).
3. Ports 80 and 443 must be free. This prints nothing when they are:

   ```
   Get-NetTCPConnection -LocalPort 80,443 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalPort, OwningProcess
   ```

   If something is listed, find it with `Get-Process -Id <OwningProcess>` (typical culprits: IIS, "World Wide Web Publishing Service", Skype, another web server) and stop it.
   If Docker later says a port is "not available" although nothing is listed, Windows has reserved it: `netsh interface ipv4 show excludedportrange protocol=tcp`.
4. The stack's private network is `172.29.250.0/24`. See whether it collides with one you already have:

   ```
   docker network ls -q | ForEach-Object { docker network inspect $_ --format '{{.Name}} {{range .IPAM.Config}}{{.Subnet}} {{end}}' }
   ```

   Nothing may mention `172.29.250`. (If it does, the subnet and the address `172.29.250.10` in `docker-compose.prod.yml` must change together; a test guards that they agree.)
5. The images the stack pulls must exist under the tags written in the compose file. The author could not check this (no Docker daemon, no access to the registry), so check it now; each line must print JSON, not an error:

   ```
   docker manifest inspect nginx:1.30-alpine | Select-Object -First 3
   docker manifest inspect postgres:17-bookworm | Select-Object -First 3
   docker manifest inspect edoburu/pgbouncer:v1.26.0-p0 | Select-Object -First 3
   ```

   If one says "no such manifest", stop and report the tag; do not guess a replacement.

The development database (`docker compose up -d` in this folder) can stay running: the production stack has its own project name (`videogames-randomizer-prod`), its own volumes and publishes only ports 80 and 443.
It never touches your development data. (`docker compose down -v` in this folder still deletes the *development* volume, as always; add `-f docker-compose.prod.yml` for the production one.)

## 3. Once: line endings

Files that run inside Linux containers must have LF line endings, not Windows' CRLF; a CR at the end of a shell script's first line makes the container fail with `no such file or directory`.
`.gitattributes` forces LF for exactly these files. Check after the latest `git pull`:

```
(Get-Content docker/ops/backup.sh -Raw) -match "`r"      # must print False
(Get-Content docker/nginx/conf.d/site.conf -Raw) -match "`r"   # must print False
```

If either prints `True`, do not fix files by hand: report it, because the checkout rules are not working as intended.

## 4. Once: create the two secret files, and keep them LF

`.env.production` and `.env.backup` are read by Docker, not by Windows tools. A CR at the end of a value would become part of the value (a secret ending in an invisible character), and the example files in your working tree have CRLF.
So create the copies like this (it converts them), and later edit them with Notepad or VS Code, both of which keep the line endings they find:

```
foreach ($name in "production", "backup") {
    $text = (Get-Content ".env.$name.example" -Raw) -replace "`r`n", "`n"
    [IO.File]::WriteAllText((Join-Path $PWD ".env.$name"), $text, (New-Object Text.UTF8Encoding $false))
}
```

Generate the secrets (the first two need the Poetry environment; the third is plain PowerShell). Each command prints one value: copy it into `.env.production`.

```
poetry run python -c "import secrets; print(secrets.token_hex(32))"                                          # SESSION_SECRET_KEY
poetry run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"       # USER_ID_ENCRYPTION_KEY
[Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(24)).ToLower()                # POSTGRES_PASSWORD
```

Then `notepad .env.production` and fill in:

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

Nginx will not start without `certs/fullchain.pem` and `certs/privkey.pem` (the `certs` folder is git-ignored). A self-signed one is enough here; the `alpine/openssl` image saves you from installing OpenSSL on Windows:

```
New-Item -ItemType Directory -Force certs/acme | Out-Null
docker run --rm -v "${PWD}/certs:/certs" alpine/openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=localhost" -addext "subjectAltName=DNS:localhost" -keyout /certs/privkey.pem -out /certs/fullchain.pem
```

(If that image is unavailable, Git for Windows ships the same program: `& "C:\Program Files\Git\usr\bin\openssl.exe" req ...` with the same options and `certs/...` paths.)

**Do not add this certificate to Windows' trusted certificates.** The stack sends an HSTS header for one year. Browsers ignore HSTS from a connection with a certificate error (which is what you want here),
but a *trusted* certificate would make your browser remember "`localhost` is HTTPS only" and then refuse `http://localhost:8000`, your development server, for a year. Click through the browser's warning instead.
If it has happened anyway: Chrome/Edge -> `chrome://net-internals/#hsts` -> "Delete domain security policies" -> `localhost`.

## 6. Start it

A shortcut for the long command (valid for this PowerShell window only):

```
function dc { docker compose -f docker-compose.prod.yml --env-file .env.production @args }
```

Then, the first time (several minutes: it builds three images and downloads the base images):

```
dc up -d --build
dc ps
```

What a good result looks like: `postgres`, `pgbouncer`, `app`, `nginx` say `healthy` (the app takes up to a minute), `migrate` says `Exited (0)`, the others say `Up`; `backup` becomes `healthy` only once its first backup is written and shows `starting` until then.
If something is not right, in this order:

```
dc logs migrate          # a failed migration stops everything after it
dc logs app --tail 50
dc logs nginx --tail 50
dc logs backup --tail 50 # must end with "backup: done"
```

Open `https://localhost/` in the browser, click through the certificate warning ("Advanced" -> "Continue to localhost"). You should see the app's login page.

## 7. The acceptance checks, in PowerShell

These are the 14 checks of `docs/DEPLOYMENT.md`, section 8, translated. Use `curl.exe` (with `.exe`: plain `curl` in PowerShell is a different command) and `-k` (accept the self-signed certificate).

1. **Everything is up.** `dc ps` as above.
2. **HTTPS and HSTS.**
   `curl.exe -skI https://localhost/` -> `200` and a `strict-transport-security` header.
   `curl.exe -sI "http://localhost/x?y=1"` -> `301` with `Location: https://localhost/x?y=1`.
3. **Only 80 and 443 are published.** `docker ps --format "table {{.Names}}\t{{.Ports}}"`: only the `nginx` row may show `0.0.0.0:80->80` and `0.0.0.0:443->443`. (Do not test with `Test-NetConnection localhost -Port 5432`: if the development database is running, that port is open for a different reason.)
4. **`/healthz` is hidden.**
   `curl.exe -sk -o NUL -w "%{http_code}`n" https://localhost/healthz` -> `404`.
   `dc exec app python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/healthz').status)"` -> `200`.
5. **The client address.** Informational only here: `dc exec nginx tail -n 3 /var/log/nginx/access.log`. On Docker Desktop the first column is normally the virtual network's gateway (`172.29.250.1`) or another internal address, not yours; that is how Docker Desktop forwards ports,
   and it is **not** a verdict on your future host (there it must show the real public address; this check is repeated by hand on the server). What you can check here is that forged headers do not help:
   `1..12 | ForEach-Object { curl.exe -sk -o NUL -w "%{http_code} " -H "X-Forwarded-For: 9.9.9.$_" https://localhost/auth/steam/login }` -> ten `307`, then `429`.
6. **No query strings in the access log.**
   `curl.exe -sk -o NUL "https://localhost/?probe=SHOULD-NOT-APPEAR"`, then `dc exec nginx grep -c SHOULD-NOT-APPEAR /var/log/nginx/access.log` -> `0`.
7. **Static files come from Nginx.** `curl.exe -skI https://localhost/static/css/app.css` -> `cache-control: no-cache`, an `etag`, no `set-cookie`. Repeat with `-H 'If-None-Match: <the etag, with its quotes>'` -> `304`.
8. **Log rotation.** `dc exec logrotate logrotate --force /etc/logrotate.conf`, then `dc exec nginx ls -l /var/log/nginx`: dated files appear, `access.log` is small again.
9. **A backup exists, is encrypted, and restores.** `dc logs backup --tail 5` ends in `backup: done`; `dc exec backup ls -l /backups /backups/offsite-test` shows the same `gamepicker-*.dump.age` file twice (the second is the "off-site" copy).
   The restore practice (DEPLOYMENT.md, section 4) needs `pg_restore` and `age` on your computer; on Windows the simplest way is the ops image: mount the private-key file and the backup folder into `docker run --rm ... videogames-randomizer-ops:prod` and run the same two commands inside. Compare the row counts.
10. **Export clean-up.** Needs a real account in the database (log in once first, or skip): `dc exec app python -m app.account.export <steamid>`, `dc exec app touch -d '8 days ago' /data/exports/<steamid>.zip`, `dc exec exports-cleanup python -m app.account.cleanup_exports` -> the file is deleted.
11. **The app-down page.** `dc stop app`; `curl.exe -sk -o NUL -w "%{http_code}`n" https://localhost/` -> `502` and, in the browser, the "We'll be right back" page; `/static/css/app.css` still `200`. `dc start app`; the site is back within about 10 seconds.
12. **A migration failure stops the deploy.** Optional; skip it locally.
13. **No secrets in the images.** `docker run --rm --entrypoint sh videogames-randomizer-app:prod -c "ls -a /app; env | grep -c -E 'KEY|PASSWORD'"` shows no `.env*` file and `0`.
14. **A real Steam login.** Possible with `APP_BASE_URL=https://localhost` and a real `STEAM_API_KEY`: Steam sends your browser back to `https://localhost/...`, and the app then asks Steam (from the server) to confirm. Whether Steam accepts `localhost` as the return address has not been tried; if it does not, this check waits for the real domain.

### The database outage page, for real

`dc stop pgbouncer`, then open `https://localhost/` in the browser (signed in, or any page that reads the database): the themed "Database unavailable" page with HTTP 503 must appear, and `dc logs app --tail 5` must show **one line** per request, no traceback.
`dc start pgbouncer`; the site recovers by itself within seconds.

## 8. Stop, restart, start over

```
dc stop                 # stop everything, keep the data (the next `dc up -d` continues)
dc down                 # remove the containers, keep the data volumes
dc down -v              # remove the containers AND the production test data (volumes pgdata, appdata, backups, nginx-logs of this stack only)
docker image ls "videogames-randomizer-*"          # the three images this stack built
```

After editing `.env.production` run `dc up -d` again: Compose recreates what changed. After pulling new code, `dc up -d --build`.

## 9. The load test is separate

Load numbers come from `scripts/load_test.py` against `uvicorn` and the *development* PgBouncer, with the rate limits off; see the README, "Load test". It deliberately does not go through this stack: Nginx's own per-IP limit
would answer 429, and a laptop running Docker Desktop's virtual machine, the load generator and the servers at once says more about the laptop than about the design.