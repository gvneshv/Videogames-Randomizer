#!/usr/bin/env bash
# Restore a backup made by backup.sh into a database.
# Run it by hand, never from a schedule.
#
#   restore.sh BACKUP_FILE AGE_PRIVATE_KEY_FILE
#
# It reads the connection from the usual PG* variables (PGHOST, PGUSER, PGPASSWORD, PGDATABASE) and restores into PGDATABASE.
# That database must already exist and should be empty or disposable: the restore DROPS and re-creates every object it contains (pg_restore --clean --if-exists).
#
# THE PRACTICE RUN MATTERS MORE THAN THE SCRIPT.
# A backup nobody has restored is a hope, not a backup.
# Do it into a scratch database first (docs/DEPLOYMENT.md has the exact commands), and check that the row counts look right.
#
# After a REAL restore of production, before the site is opened again:
# 1. Run `alembic upgrade head` (the backup may be older than the current code).
# 2. Re-run every deletion request answered since the backup was taken.
#    The privacy policy promises exactly this ("we delete again whatever was already deleted"),
#    and the backup is the one place that still holds those people's data.
#    Your mailbox is the record of who asked.
#
# The private key is read from a file on purpose: a key on the command line ends up in the shell history and in `ps`.

set -Eeuo pipefail

if [ "$#" -ne 2 ]; then
    echo "usage: restore.sh BACKUP_FILE AGE_PRIVATE_KEY_FILE" >&2
    exit 64
fi

backup_file="$1"
key_file="$2"

: "${PGHOST:?PGHOST is not set}"
: "${PGUSER:?PGUSER is not set}"
: "${PGDATABASE:?PGDATABASE is not set: the database to restore INTO}"
: "${PGPASSWORD:?PGPASSWORD is not set}"

[ -f "$backup_file" ] || { echo "restore: no such backup file: $backup_file" >&2; exit 66; }
[ -f "$key_file" ] || { echo "restore: no such key file: $key_file" >&2; exit 66; }

echo "restore: restoring $backup_file into $PGDATABASE on $PGHOST"
# --single-transaction: either everything is restored or nothing is, instead of a half-restored database after an error.
# --exit-on-error: stop at the first problem.
# With the default, pg_restore carries on and reports "errors ignored" at the end, which is easy to miss.
age --decrypt --identity "$key_file" "$backup_file" \
    | pg_restore --clean --if-exists --no-owner --no-privileges --single-transaction --exit-on-error --dbname "$PGDATABASE"

echo "restore: done. Now run 'alembic upgrade head' and re-run the deletions made since this backup (see the top of this script)."
