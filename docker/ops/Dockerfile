# The "ops" image: what the backup and log-rotation services need, and nothing the application needs.
# Two compose services run it (docker-compose.prod.yml): `backup` (backup.sh, daily) and `logrotate` (logrotate.conf, daily).
#
# Based on the postgres image, not on a plain Debian: pg_dump must be the same major version as the server or newer,
# and the one way to guarantee that is to take the tools from the image that the server itself comes from.
# `17` matches the server in docker-compose.prod.yml; change both together.
FROM postgres:17

# age: the encryption.
# rclone: the off-site copy.
# logrotate: the time-based rotation.
# ca-certificates: rclone talks HTTPS to the storage provider.
RUN apt-get update \
    && apt-get install -y --no-install-recommends age rclone logrotate ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY docker/ops/daily.sh docker/ops/backup.sh docker/ops/restore.sh /usr/local/bin/
COPY docker/ops/logrotate.conf /etc/logrotate.conf
# A Windows checkout has no executable bit, and logrotate refuses a configuration file that anyone but root can write.
# It can also turn LF into CRLF, which breaks both kinds of file here:
# a script's first line becomes `#!/usr/bin/env bash^M`, and logrotate stops with "lines must begin with a keyword or a filename" (seen on the first run on Docker Desktop).
# Stripping is harmless when there is nothing to strip.
RUN sed -i 's/\r$//' /usr/local/bin/daily.sh /usr/local/bin/backup.sh /usr/local/bin/restore.sh /etc/logrotate.conf \
    && chmod 0755 /usr/local/bin/daily.sh /usr/local/bin/backup.sh /usr/local/bin/restore.sh \
    && chmod 0644 /etc/logrotate.conf

# Where the backup service keeps its local copies (a volume, see docker-compose.prod.yml).
# Owned by the postgres user, which the backup service runs as: a new named volume copies the ownership of the directory it is mounted on.
RUN mkdir -p /backups && chown postgres:postgres /backups

# The postgres image's entrypoint is a database server start-up script; this image only runs the commands compose gives it.
ENTRYPOINT []
CMD ["daily.sh", "03:00", "backup.sh"]