# Deploying and operating the production stack

`docker-compose.prod.yml` runs everything on one Linux host with Docker (Compose v2). The development stack (`docker-compose.yml`, only PostgreSQL and PgBouncer) is separate and is not touched by anything here.
The two files sit in one folder, and Compose names a project after its folder, so without care they would be one project sharing the `pgdata` volume. `docker-compose.prod.yml` therefore sets its own project name (`name: videogames-randomizer-prod`), and a test fails if that line is removed. A consequence worth knowing: `docker volume ls` shows `videogames-randomizer_pgdata` (development) and `videogames-randomizer-prod_pgdata` (production) as different volumes, and `docker compose down -v` deletes only the one of the file you pass.

**To try the stack on a Windows 11 or Linux laptop first, follow `docs/LOCAL_DOCKER_TEST.md`.** It covers a self-signed certificate, a local folder instead of off-site storage and the checks of section 8 in PowerShell and bash.

**Status: started as a whole on Windows 11 (Docker Desktop) and on Ubuntu (both Docker Desktop for Linux and a correctly installed Docker Engine), by following `docs/LOCAL_DOCKER_TEST.md`, with all 14 checks passing on each; never yet on a real Linux server.** That first run found four faults, all fixed here (see section 9 for what is still unverified):
Docker Hub being asked for an image that only the build produces (`pull access denied`), Nginx's logs being links to the container output instead of files (so the 30-day log promise was not kept, `tail` hung and logrotate had nothing to rotate),
CRLF line endings from a Windows checkout reaching the images (logrotate refused its configuration), and acceptance checks 2, 5, 7 and 10 below having been written wrongly. Everything else in the stack worked first time: build, start-up order, migrations, HTTPS and HSTS, the redirect, the hidden `/healthz`,
backups with an off-site copy, the app-down page, the database-outage page and a real Steam login. **Do the acceptance checks at the end of this page after the first `up` on any new host, and treat a failure there as information.**

```
internet ──80/443──> nginx ──(web network)──> app (uvicorn, 2 workers) ──(backend network, no internet)──> pgbouncer ──> postgres
                       │                                                                                       ^
                       └─ static files, TLS, HSTS, per-IP limit, error pages                      backup (daily, encrypted, off-site)
logrotate (daily, nginx logs)      exports-cleanup (daily, no network)      migrate (once per deploy, then exits)
```

Only Nginx publishes ports (80 and 443). Docker publishes ports **around** host firewalls such as `ufw`, so never add a `ports:` entry to another service on the assumption that the firewall will protect it.

## 1. Before the first deploy

1. A Linux host with Docker and the Compose plugin, a DNS name pointing at it, and ports 80 and 443 reachable.
2. Copy the repository to the host (`git clone`; the host only ever pulls).
3. Create the two secret files from the templates. They are git-ignored; never commit them.

   ```
   cp .env.production.example .env.production
   cp .env.backup.example .env.backup
   chmod 600 .env.production .env.backup
   ```

4. Fill in `.env.production`. Generate the secrets on the host or your own computer:

   | Setting | How | If it is lost |
   |---|---|---|
   | `SESSION_SECRET_KEY` | `python -c "import secrets; print(secrets.token_hex(32))"` | Replace it; everyone is signed out, nothing else happens. |
   | `USER_ID_ENCRYPTION_KEY` | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` | **Every stored account ID becomes unreadable for good.** The IDs can only be re-issued, which breaks the "I already have my ID" promise. Keep a copy that is **not** stored with the database backups (password manager, a printout in a safe). |
   | `POSTGRES_PASSWORD` | `openssl rand -hex 24` (letters and digits only: it is placed in a URL) | Changing it later means changing it inside PostgreSQL as well (`ALTER ROLE`), then redeploying. |
   | `APP_BASE_URL` | `https://your.domain` (no trailing slash) | - |
   | `CONTACT_EMAIL` | a mailbox you read | The privacy policy sends people there. |

5. Prepare the backups (section 4 below) **before** the first start, because the backup service runs once immediately and fails loudly without them.

## 2. TLS

Nginx reads `certs/fullchain.pem` and `certs/privkey.pem` (the `certs/` folder next to the compose file; git-ignored) and will not start without them.
Certificates are issued by `certbot` on the host in webroot mode; Nginx serves the challenge from `certs/acme/` on port 80.

First time, a placeholder lets Nginx start so that the challenge can be answered:

```
mkdir -p certs/acme
openssl req -x509 -newkey rsa:2048 -nodes -days 7 -subj "/CN=placeholder" -keyout certs/privkey.pem -out certs/fullchain.pem
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
certbot certonly --webroot -w "$PWD/certs/acme" -d your.domain
```

Then copy the real files in and reload (use the same two lines as certbot's `--deploy-hook` so every renewal does it too; certbot's `live/` files are symlinks, so they must be copied, not mounted):

```
cp -L /etc/letsencrypt/live/your.domain/fullchain.pem certs/fullchain.pem
cp -L /etc/letsencrypt/live/your.domain/privkey.pem certs/privkey.pem
docker compose -f docker-compose.prod.yml --env-file .env.production exec nginx nginx -s reload
```

HSTS (`max-age=31536000`, one year, no `includeSubDomains`, no preload) is sent from the first HTTPS response. If you are not yet sure HTTPS will keep working on this name, lower it in `docker/nginx/snippets/hsts.conf` first; a browser that has seen the header refuses plain HTTP for that long.

## 3. Deploy, update, roll back

```
docker compose -f docker-compose.prod.yml --env-file .env.production up -d --build
docker compose -f docker-compose.prod.yml --env-file .env.production ps
```

Order of events on every deploy: build, PostgreSQL and PgBouncer healthy, **`migrate` runs `alembic upgrade head` and exits**, only then the app is (re)created, then Nginx.
A failed migration leaves the previous app running and `migrate` in `Exited (1)`: read `docker compose ... logs migrate`.
Migrations bypass PgBouncer (`MIGRATION_DATABASE_URL`).

Rolling back is `git checkout <older commit>` and the same `up -d --build`. A migration is not undone by that; if a deploy included one, restore from a backup or write the downgrade by hand first.

**On the day of the first real deploy, set two calendar reminders.** The privacy policy (section 7) promises that inactive accounts are deleted after 12 months, but only from a date announced at least 30 days ahead, and nothing deletes by itself.
The 12 months are counted from the day the migration `b6e3a9d14c58` ran (every existing account was given that day; new accounts start from their creation), so write down the deploy date and set:

1. **Deploy + 11 months: announce.** Edit section 7 of `app/templates/privacy.html` with the start date, remove "This is not in effect yet" and its line in `tests/api/test_legal.py`, bump `LEGAL_UPDATED`, deploy. The notice must be public at least 30 days before the first deletion.
2. **Deploy + 12 months: look.** `dc exec app python -m app.account.purge_inactive` (a dry run) and read the list. Only then `--execute --notice-published <the day of step 1>` (see `docs/ARCHITECTURE.md`, "Inactive accounts").

If the date is lost, `select min(last_seen) from users;` is the migration day (or a little later, if the very first account was created after it).

Settings are read when a container starts. After editing `.env.production`, run the same `up -d` again; Compose recreates what changed.

A short alias saves typing (the commands below use the long form once, then `dc`):

```
alias dc='docker compose -f docker-compose.prod.yml --env-file .env.production'
```

## 4. Backups

**Decided:** daily, 7 days kept, automated, encrypted, off the host. The policy promises that deleted data leaves the backups within 30 days; 7 leaves a wide margin, and the script refuses anything above 29.

What the `backup` service does at 03:00 UTC (and once when it starts): `pg_dump` (custom format) -> encrypted with `age` to a **public** key -> kept in the `backups` volume -> copied off-site with `rclone` -> files older than `BACKUP_KEEP_DAYS` deleted locally and off-site.
It exits non-zero without pruning anything if a step fails. Its Docker healthcheck is "the newest backup is younger than 26 hours", so `dc ps` shows `unhealthy` after a missed night; nothing sends you an alert by itself.
Consider a dead-man's-switch monitor (a service that expects a ping every day) if you will not look at `dc ps` daily; it is not built.

**Setting it up** (on your own computer, not on the server):

1. `age-keygen -o backup-key.txt`. The file holds the **private** key; the line `Public key: age1...` is printed. Put the public key in `.env.backup` as `BACKUP_AGE_RECIPIENT`.
   Store `backup-key.txt` somewhere that is neither the server nor the backup storage. Without it no backup can ever be opened; with it, anyone holding a backup can read it.
2. Create a bucket (or SFTP target) at a provider and a credential that may only write and delete there. Describe it with `RCLONE_CONFIG_OFFSITE_*` variables in `.env.backup` (the template shows an S3-compatible one; see rclone's documentation for your provider).
3. Start the stack and read `dc logs backup`: it must end with `backup: done`, and the encrypted file must appear at the provider.

**What is deliberately not in the backup:** the Fernet key and the age private key (backing them up next to the data defeats their purpose), and the wallpapers (they can be regenerated).
A backup restored without the Fernet key gives you a database whose account IDs cannot be read.

**Practice the restore before you need it.** A backup nobody has restored is a hope. On your own computer, with a local PostgreSQL:

```
rclone copyto OFFSITE:bucket-name/videogames-randomizer/gamepicker-<stamp>.dump.age .       # or download it by hand
createdb restore_test
age --decrypt --identity backup-key.txt gamepicker-<stamp>.dump.age | pg_restore --no-owner --no-privileges --dbname restore_test
psql restore_test -c "select count(*) from users"                                          # does the number look right?
```

**A real restore** (the database is lost or damaged) - the order matters:

1. `dc stop app nginx exports-cleanup` (the site is down while you work).
2. Restore into the `gamepicker` database. `restore.sh` does `pg_restore --clean --single-transaction --exit-on-error`; it needs the private key on the server for the minutes it runs:
   `dc run --rm --no-deps -v "$PWD/backup-key.txt:/key.txt:ro" backup restore.sh /backups/<file> /key.txt` (add `-v` / `-e PGDATABASE=...` to point it elsewhere).
   The container runs it as the `postgres` user, so the key file must be readable by everyone while it is there (`chmod 644 backup-key.txt`). Delete it from the server afterwards.
3. `dc up -d --build` (runs `alembic upgrade head`, because the backup may be older than the code).
4. **Re-run every deletion request answered since the backup was taken** (`python -m app.account.delete ...`). The privacy policy promises exactly this; the backup is the one place that still held those people's data. Your mailbox is the record of who asked.

## 5. Operator commands (account deletion, export, ...)

Run inside the app container, which has the same `.env` values and volumes as the site. The ID prompt works because `exec` gives you a terminal:

```
dc exec app python -m app.account.delete        # asks for the account ID
dc exec app python -m app.account.export        # writes /data/exports/<steamid>.zip (volume `appdata`), or add --email person@example.com
dc exec app python -m app.account.show
dc exec app python -m app.wallpaper.delete
dc exec app python -m app.doesthedogdie.purge_stale  # stored DoesTheDogDie answers older than 30 days: a DRY RUN; add --execute to delete (schedule it daily on the host, e.g. with cron); `--appid N` or `--all` instead of by age forgets one game / every game, so the next press asks them again
dc exec app python -m app.account.purge_inactive    # inactive accounts: a DRY RUN; not in effect yet, see "Inactive accounts" in ARCHITECTURE.md before using --execute
```

Copies written by `export` are deleted after `EXPORT_RETENTION_DAYS` (7) by the `exports-cleanup` service at 03:30 UTC. To fetch one: `dc cp app:/data/exports/<steamid>.zip .` (and delete it afterwards: `dc exec app rm /data/exports/<steamid>.zip`).
The commands never touch backups (see the restore steps above).

## 6. Logs

| What | Where | How long |
|---|---|---|
| Every request (address, method, **path only**, status, size, time, user agent) | Nginx, volume `nginx-logs`: `access.log` | rotated daily at 04:00 UTC, **29 days at most** (`docker/ops/logrotate.conf`) |
| Nginx's own errors | same volume, `error.log` | same |
| The app's messages and tracebacks (no addresses) | `dc logs app` | Docker's json-file driver, 3 x 10 MB per container |

Read the access log with `dc exec nginx tail -f /var/log/nginx/access.log`. Because the logs are files in the volume (the image's links to the container output are deleted, see `docker/nginx/Dockerfile`), `dc logs nginx` shows only start-up messages and never an address: that is intended.

The access log has **no query strings** by design (the login callback's carries Steam's signed assertion). **Known residue:** if the app is down at the moment Steam sends someone back to the callback,
Nginx's *error* log line for the failed connection quotes the callback's query string. The assertion is refused by the app after 10 minutes and the line is deleted within 29 days; see the comment in `docker/nginx/nginx.conf`.

## 7. Promises of the privacy policy and what keeps them true

| Promise | Kept by | Check |
|---|---|---|
| Server logs: at most 30 days | `logrotate.conf` (29), `tests/ops/test_deployment_files.py` | acceptance check 8 |
| Backups: deleted data gone within 30 days | `backup.sh` (7, hard limit 29) | acceptance check 9 |
| No query string of the login callback in logs | access log format | acceptance check 6 |
| Data copies are short-lived | `exports-cleanup` | acceptance check 10 |
| `CONTACT_EMAIL` set | compose refuses to start without it | - |

## 8. Acceptance checks (run after the first `up`, and after changing anything in `docker/`)

Replace `your.domain`. "Outside" means from another machine, not from the host.

1. **Everything is up.** `dc ps`: `postgres`, `pgbouncer`, `app`, `nginx` are `healthy`, `migrate` is `Exited (0)`, `backup` becomes `healthy` within the first hour, the rest are `Up`.
2. **HTTPS and HSTS.** `curl -s -o /dev/null -D - https://your.domain/` (a GET that prints only the headers; `curl -I` sends HEAD, which the app's pages refuse with `405`) -> `200` and a `Strict-Transport-Security` header. `curl -sI http://your.domain/x?y=1` -> `301` to the same path on https.
3. **Only 80 and 443 are open.** From outside, `nc -vz your.domain 8000`, `5432` and `6432` must all fail.
4. **`/healthz` is hidden.** `curl -s -o /dev/null -w '%{http_code}\n' https://your.domain/healthz` -> `404`. Inside: `dc exec app python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8000/healthz').status)"` -> `200`.
5. **The real client address reaches the app.** Open the site from your phone (mobile data), then `dc exec nginx tail -n 3 /var/log/nginx/access.log`: the first column must be your phone's public address, **not** `172.29.250.1` (Docker's gateway).
   If it shows the gateway, Docker is hiding client addresses (typically IPv6 through the userland proxy, or a rootless Docker) and **every visitor shares one rate-limit bucket**: fix this before opening the site.
   Then `for i in $(seq 1 40); do curl -s -X POST -d accept=1 -o /dev/null -w '%{http_code} ' -H "X-Forwarded-For: 9.9.9.$i" https://your.domain/auth/steam/login; sleep 0.15; done`: the login route allows 10 a minute per address **per worker**, and there are 2 workers, so expect between 10 and 20 times `303` and then only `429`. Forged headers do not help.
   If all 40 are `303`, the forged addresses are being believed (or every request reports a different address): do not open the site. (The earlier wording, 12 requests and "ten `303`, then `429`", forgot the second worker.)
6. **No query strings in the access log.** `curl -s -o /dev/null "https://your.domain/?probe=SHOULD-NOT-APPEAR"`, then `dc exec nginx grep -c SHOULD-NOT-APPEAR /var/log/nginx/access.log` -> `0`.
7. **Static files come from Nginx.** `curl -sI https://your.domain/static/css/app.css` -> `Cache-Control: no-cache`, an `ETag`, **no** `Set-Cookie`; a repeat request with the ETag you just received in `If-None-Match: "..."` (the real value, not a placeholder) -> `304`.
8. **Log rotation works.** First `dc exec nginx ls -l /var/log/nginx`: `access.log` and `error.log` must be **regular files**; a line with `->` means they are links to the container output (then the promise of section 6 is not kept and everything below hangs or does nothing). Then `dc exec logrotate logrotate --force /etc/logrotate.conf` (silent when it works) and `ls` again: a dated copy appears and `access.log` is small again.
9. **A backup exists, is encrypted, and restores.** `dc logs backup | tail` ends in `backup: done`; the file is at the provider; do the restore practice in section 4 and compare the row count.
10. **Export clean-up.** `dc exec app python -m app.account.export --account-id <steamid>` (any real account; it must not print an error), `dc exec app touch -d '8 days ago' /data/exports/<steamid>.zip`, `dc exec exports-cleanup python -m app.account.cleanup_exports` -> `1 copy deleted`. If the export printed an error, the `touch` makes an empty file and the clean-up check proves nothing.
11. **The app-down page.** `dc stop app`, `curl -s -o /dev/null -w '%{http_code}\n' https://your.domain/` -> `502` with the "We'll be right back" page, `/static/...` still `200`; `dc start app` -> the site returns within about 10 seconds without touching Nginx.
12. **A migration failure stops the deploy.** (Optional, on a copy.) Break a migration on purpose, `up -d`: `migrate` is `Exited (1)` and the old app keeps serving.
13. **No secrets in the images.** `docker run --rm --entrypoint sh videogames-randomizer-app:prod -c 'ls -a /app; env | grep -c -E "KEY|PASSWORD"'` shows no `.env*` files and `0`.
14. **Real Steam login** over HTTPS on the real domain (docs/ARCHITECTURE.md, section 10, item 1), then a second login 10+ minutes later still works (cookie `Secure` and `SameSite` behave behind Nginx).

## 9. What has and has not been verified

**Verified by a real start on Docker Desktop (Windows 11), reported by the person who ran it:** all images build and the three tags exist; the services start in the right order; HTTPS, HSTS and the HTTP -> HTTPS redirect;
`/healthz` hidden from outside and answering inside; only Nginx publishes ports; static files with an ETag; an encrypted backup written and copied to a local "off-site" folder; the app-down page (502) and the database-outage page (503) with one log line;
no secrets in the images; a real Steam login on `https://localhost`. That also covers, indirectly, Docker's embedded DNS as the Nginx resolver, `read_only: true` and `cap_drop: ALL` on the app, PgBouncer 1.26 and the `.dockerignore` whitelist (the images built and ran).

**Fixed after that run, and not run again by the author (no Docker daemon here): repeat checks 5, 6, 8 and 10 after pulling the fixes.** The removal of Nginx's log links, `pull_policy: never`, and the CR stripping in the three Dockerfiles are covered by tests that read the files, not by a build.

**Never verified:** a real server (the Engine run was on a laptop; the first Engine attempt used the snap package, whose AppArmor profile refuses `no-new-privileges`, so the containers never started: see `docs/LOCAL_DOCKER_TEST.md`); the client-address line of check 5 on a real host (it must show the real public address; on the laptops it was reported as showing local or public addresses, exact values not recorded); HTTP/2 explicitly (`http2 on;`; the Nginx configuration was run on 1.24 without that line);
a real certificate and its renewal; an S3/SFTP off-site target; the restore of a backup *on the server* (the scripts were exercised, not the server procedure); a failed migration (check 12); `docker compose` behaviour under a different version than the one used.
