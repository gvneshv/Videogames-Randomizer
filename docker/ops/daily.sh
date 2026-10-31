#!/usr/bin/env bash
# Run a command once a day at a fixed time of day (UTC), forever.
# A very small stand-in for cron inside a container.
#
#   daily.sh 03:30 python -m app.account.cleanup_exports
#
# Why not cron: a cron daemon in a container needs its own user, PID 1 handling and a way to pass the environment to its jobs.
# A container that does exactly one thing every day needs none of that; this loop is the whole feature, and `docker compose logs` shows what it did.
#
# Behaviour worth knowing before changing it:
# - The time is UTC (the containers have no time zone), so "03:30" is the same instant on every host.
# - A failing command is reported and the loop continues: tomorrow's run still happens.
#   Exit codes are NOT the alarm here, so whoever needs to know about failures has to look at the service's healthcheck or log
#   (the backup service does: see docker-compose.prod.yml).
# - Starting the container does not run the command.
#   Only the next HH:MM does.
#   To run it now: `docker compose exec <service> <command>`.
# - If the machine was asleep or the container was stopped at HH:MM, that day's run is skipped, not replayed.
# - Uses GNU `date -d`, which both images carry (Debian).
#   It would not work with BusyBox's date.

set -u

if [ "$#" -lt 2 ]; then
    echo "usage: daily.sh HH:MM command [argument...]" >&2
    exit 64
fi

at="$1"
shift

# Fail on a typo now instead of after sleeping for hours: `date -d` is the judge of what a valid time is.
if ! [[ "$at" =~ ^([01][0-9]|2[0-3]):[0-5][0-9]$ ]] || ! date -u -d "today $at" +%s > /dev/null 2>&1; then
    echo "daily.sh: '$at' is not a time of day in HH:MM form (00:00-23:59)" >&2
    exit 64
fi

echo "daily.sh: will run '$*' every day at $at UTC"

while true; do
    now=$(date -u +%s)
    next=$(date -u -d "today $at" +%s)
    if [ "$next" -le "$now" ]; then
        next=$(date -u -d "tomorrow $at" +%s)
    fi
    sleep $((next - now))

    echo "daily.sh: $(date -u +%Y-%m-%dT%H:%M:%SZ) running '$*'"
    "$@"
    status=$?
    if [ "$status" -ne 0 ]; then
        echo "daily.sh: '$*' failed with exit code $status; the next run is tomorrow" >&2
    fi
    # Landing exactly on the same second again (a command that took no time at all) would make `next <= now` false for the same minute.
    # Sleeping past the boundary makes the next iteration pick tomorrow.
    sleep 1
done
