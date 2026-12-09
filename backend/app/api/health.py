"""GET /api/health: public liveness and readiness probe."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from app import __version__
from app.api.deps import get_conn

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health(request: Request, conn: sqlite3.Connection = Depends(get_conn)) -> JSONResponse:
    try:
        conn.execute("SELECT 1").fetchone()
        db_ok = True
    except sqlite3.Error:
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
