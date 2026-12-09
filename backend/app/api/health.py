"""GET /api/health: public liveness and readiness probe."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app import __version__
from app.api.deps import get_conn

router = APIRouter(prefix="/api", tags=["health"])


@router.get("/health")
def health(conn: sqlite3.Connection = Depends(get_conn)) -> JSONResponse:
    try:
        conn.execute("SELECT 1").fetchone()
        db_ok = True
    except sqlite3.Error:
        db_ok = False
    body = {
        "status": "ok" if db_ok else "error",
        "version": __version__,
        "db": db_ok,
        "scheduler": None,  # prd2 fills these in
        "rules": {"loaded": 0, "invalid": 0},
    }
    return JSONResponse(body, status_code=200 if db_ok else 503)
