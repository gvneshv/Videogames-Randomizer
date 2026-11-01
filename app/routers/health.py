"""`/healthz`: one cheap request that answers "is this process able to serve users?" for Docker, Nginx and uptime monitors."""

import logging

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.db.errors import describe
from app.db.session import get_db

logger = logging.getLogger(__name__)

router = APIRouter()

# A cached "ok" would defeat the point of a health check.
_NO_STORE = {"Cache-Control": "no-store"}


# GET and HEAD: monitors differ in which one they send.
@router.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
async def healthz(db: Session = Depends(get_db)):
    """200 when the app can run a query through its own connection pool (so through PgBouncer in production), 503 when it cannot.

    The database is part of the check on purpose: without it the app only serves the 404 page and the Steam error pages,
    so "the process is up" alone would report healthy while every real request fails.
    The price is one `SELECT 1` per probe.
    Keep the probe interval in the tens of seconds, not the hundreds of milliseconds.

    The response never contains the database error: it can name hosts and users, and this endpoint is meant for machines.
    The details go to the server log instead, as ONE line without a traceback (`describe`):
    Docker and monitors probe every few seconds, and a traceback per probe is what used to bury the log whenever the database was down.
    """
    try:
        await run_in_threadpool(db.execute, text("SELECT 1"))
    except SQLAlchemyError as exc:
        logger.error("Health check: the database did not answer (%s)", describe(exc))
        return JSONResponse({"status": "database_unavailable"}, status_code=503, headers=_NO_STORE)
    return JSONResponse({"status": "ok"}, headers=_NO_STORE)