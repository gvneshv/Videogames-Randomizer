#!/usr/bin/env bash
# One backup run: dump the database, encrypt it, keep it locally, copy it off this machine, delete what is too old.
#
#   backup.sh                  (the backup service runs it at start-up and then daily, see docker-compose.prod.yml)
#
# The decisions this script implements (docs/ARCHITECTURE.md, section 10; docs/DEPLOYMENT.md has the operating side):
# - Daily, and backups older than BACKUP_KEEP_DAYS (7) are deleted.
#   The privacy policy promises that deleted data leaves the backups within 30 days, so this number must stay well below 30.
# - Encrypted with `age` to a PUBLIC key.
#   This container can write backups but cannot read one: the private key stays with the operator, off the server.
#   Someone who gets into the server (or the off-site storage) finds files they cannot open.
# - Off-site through rclone, so any storage rclone speaks to works (S3-compatible, SFTP, Backblaze B2, ...).
#   The remote is configured with RCLONE_CONFIG_<NAME>_* environment variables (docs/DEPLOYMENT.md), so there is no config file with credentials to protect.
#   A backup that exists only on the machine that fails is not a backup, so a run without a remote fails instead of quietly keeping files on the same disk.
# - Not in the backup, on purpose: the Fernet key USER_ID_ENCRYPTION_KEY (backing it up next to the data would defeat its purpose) and the age private key.
#   Both are kept by the operator somewhere else; docs/DEPLOYMENT.md says what to do and what happens if one is lost.
# - The wallpaper files are not backed up either: they are generated from the library and can be rebuilt (docs/ARCHITECTURE.md, section 4).
#
# The database is read through its own port (PGHOST=postgres), not through PgBouncer: pg_dump holds one long transaction, which is what transaction pooling is not for.
#
# Exit status: 0 only when the encrypted dump exists locally AND was copied off-site.
# The local file is kept when only the upload failed: it is still a valid backup, and the next run retries nothing, so look at the message.

set -Eeuo pipefail

: "${PGHOST:?PGHOST is not set (the database host, e.g. postgres)}"
: "${PGUSER:?PGUSER is not set}"
: "${PGDATABASE:?PGDATABASE is not set}"
: "${PGPASSWORD:?PGPASSWORD is not set}"
: "${BACKUP_AGE_RECIPIENT:?BACKUP_AGE_RECIPIENT is not set: the age PUBLIC key (starts with age1) that backups are encrypted to}"
: "${BACKUP_RCLONE_REMOTE:?BACKUP_RCLONE_REMOTE is not set: the off-site location as remote:path, see docs/DEPLOYMENT.md}"

dir="${BACKUP_DIR:-/backups}"
keep_days="${BACKUP_KEEP_DAYS:-7}"

# A mistyped retention must not turn into "keep nothing" or "delete everything".
if ! [[ "$keep_days" =~ ^[0-9]+$ ]] || [ "$keep_days" -lt 1 ] || [ "$keep_days" -gt 29 ]; then
    echo "backup: BACKUP_KEEP_DAYS must be a whole number from 1 to 29 (the policy promises 30 days at most), got '$keep_days'" >&2
    exit 64
fi

# The recipient is checked here, not by the first `age` call that happens to follow a half-written dump.
if ! [[ "$BACKUP_AGE_RECIPIENT" =~ ^age1[a-z0-9]+$ ]]; then
    echo "backup: BACKUP_AGE_RECIPIENT does not look like an age public key (age1...). Did the private key (AGE-SECRET-KEY-...) end up here by mistake?" >&2
    exit 64
fi

mkdir -p "$dir"

stamp="$(date -u +%Y%m%dT%H%M%SZ)"
name="gamepicker-${stamp}.dump.age"
# Written under a name that no cleanup or listing matches, then renamed: a crash halfway leaves no file that looks like a finished backup.
tmp="$dir/.${name}.tmp"
trap 'rm -f "$tmp"' EXIT

echo "backup: dumping $PGDATABASE on $PGHOST"
# --format=custom: compressed, and pg_restore can restore single tables or inspect the contents (restore.sh).
# --no-owner/--no-privileges: the dump must restore into any database, whatever role names it has there.
# `pipefail` makes a failing pg_dump fail the whole pipeline instead of leaving a valid-looking, truncated, encrypted file.
pg_dump --format=custom --no-owner --no-privileges | age --recipient "$BACKUP_AGE_RECIPIENT" --output "$tmp"

if [ ! -s "$tmp" ]; then
    echo "backup: the encrypted dump is empty, refusing to keep it" >&2
    exit 1
fi
mv "$tmp" "$dir/$name"
echo "backup: wrote $dir/$name ($(wc -c < "$dir/$name") bytes)"

echo "backup: copying off-site to $BACKUP_RCLONE_REMOTE"
# copyto: the destination is the exact file name (plain `copy` would treat it as a directory).
rclone copyto "$dir/$name" "${BACKUP_RCLONE_REMOTE%/}/$name"

# Pruning only runs after BOTH the local write and the upload succeeded, so a night when something is broken never also deletes the older, good backups.
# -mmin and not -mtime: -mtime rounds down to whole days, which would keep an eighth backup.
find "$dir" -maxdepth 1 -type f -name 'gamepicker-*.dump.age' -mmin "+$((keep_days * 1440))" -print -delete \
    | sed 's/^/backup: deleted old local backup /'
# Only our own file names: a remote shared with something else must never lose anything but backups made by this script.
rclone delete "${BACKUP_RCLONE_REMOTE%/}" --min-age "${keep_days}d" --include 'gamepicker-*.dump.age'

echo "backup: done"
