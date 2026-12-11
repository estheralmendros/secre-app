"""GET /api/health: public liveness and readiness probe."""

from __future__ import annotations

import logging

from anyio import to_thread
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.api.deps import db_slot

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["health"])


def _probe_db(app) -> None:
    with app.state.pool.connection() as conn:
        conn.execute("SELECT 1").fetchone()


@router.get("/health")
async def health(request: Request) -> JSONResponse:
    # The connection is borrowed here, not through get_conn: a pool or connect failure must answer
    # 503 {"db": false} like a failing query, not a 500.
    try:
        async with db_slot(request.app):
            await to_thread.run_sync(_probe_db, request.app)
        db_ok = True
    except Exception:
        log.warning("health: database check failed", exc_info=True)
        db_ok = False
    scheduler_ok = request.app.state.scheduler.running
    current = request.app.state.rules.current
    body = {
        "status": "ok" if db_ok and scheduler_ok else "error",
        "version": __version__,
        "db": db_ok,
        "scheduler": scheduler_ok,
        "rules": {"loaded": len(current.rules), "invalid": len(current.errors)},
    }
    return JSONResponse(body, status_code=200 if db_ok and scheduler_ok else 503)
