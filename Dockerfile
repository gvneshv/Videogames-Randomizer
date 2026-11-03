# The application image: FastAPI app + uvicorn, used by three compose services (docker-compose.prod.yml):
# `app` (the web server), `migrate` (alembic upgrade head, once per deploy) and `exports-cleanup` (the daily app.account.cleanup_exports).
#
# Two stages so that Poetry and the build tooling never reach the final image:
# the first one installs the locked dependencies into a virtualenv, the second one copies only that virtualenv and the code.
#
# The virtualenv lives at the SAME path (/app/.venv) in both stages on purpose.
# A virtualenv records absolute paths (pyvenv.cfg, script shebangs); copying it to another location leaves it half-broken.
#
# Build context is the repository root; .dockerignore is a whitelist, so a file only gets into the image if it is listed there.
# Not built or run during development (nothing in the dev setup needs it); CI builds it on every push (.github/workflows/ci.yml).

# Python 3.12: inside the project's ^3.11 range and the newest minor with a slim image that this file was written against.
# Debian "bookworm" is named on purpose: a bare `slim` tag moves to the next Debian release without asking.
FROM python:3.12-slim-bookworm AS builder

# The version that wrote poetry.lock (see its first line); a different major version may read the lock differently.
ARG POETRY_VERSION=2.4.3
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=1

RUN pip install "poetry==${POETRY_VERSION}"

WORKDIR /app
# Only the two dependency files first: Docker reuses this (slow) layer until a dependency actually changes, not on every code edit.
COPY pyproject.toml poetry.lock ./
# `package-mode = false` in pyproject.toml means there is no project package to install, only the dependencies.
# The dev group (pytest, pyright) stays out.
# psycopg[binary] and Pillow ship wheels, so no compiler or libpq is needed.
RUN poetry install --only main --no-root


FROM python:3.12-slim-bookworm

# PYTHONUNBUFFERED: log lines reach `docker logs` immediately instead of when a buffer fills.
# PYTHONDONTWRITEBYTECODE: nothing to cache on a disk that is rebuilt on every deploy anyway.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

# A fixed, non-login user without a home directory: a bug in the app must not be able to write to the image or become root.
# /data is where the volume lands (wallpapers in /data/media, copies of people's data in /data/exports; see MEDIA_DIR and EXPORT_DIR in docker-compose.prod.yml).
# It is created and owned here because a new named volume copies the ownership of the directory it is mounted on.
RUN useradd --system --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data/media /data/exports \
    && chown -R app:app /data \
    && chmod 0700 /data/exports

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
# The app reads app/static and app/templates relative to the working directory (see app/main.py), so the working directory must be /app.
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
# The small runner that the `exports-cleanup` service uses to do something every day (see the comment at the top of that script).
COPY docker/ops/daily.sh /usr/local/bin/daily.sh
# A Windows checkout has no executable bit, so it is set here instead of trusting the file mode.
# CRLF from a Windows checkout would make the script's first line `#!/usr/bin/env bash^M`; see docker/ops/Dockerfile.
RUN sed -i 's/\r$//' /usr/local/bin/daily.sh && chmod 0755 /usr/local/bin/daily.sh

USER app
EXPOSE 8000

# `python -m uvicorn` instead of the `uvicorn` script: it does not depend on the shebang line of a script in the virtualenv.
# This is only a default for `docker run`; docker-compose.prod.yml overrides it with the real flags (workers, proxy headers).
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]