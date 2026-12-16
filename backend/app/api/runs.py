"""GET /api/v1/runs (prd2 section 9): rule run history, newest first, keyset-paginated by run id."""

from __future__ import annotations

import json
import sqlite3
from typing import Annotated

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_conn
from app.api.errors import ApiError
from app.api.schemas import MAX_ID

router = APIRouter(prefix="/api/v1/runs", tags=["runs"])

RUN_STATUSES = frozenset({"running", "ok", "error", "no_match", "skipped", "dry_run"})


def _parse_statuses(raw: str) -> list[str]:
    values = raw.split(",")
    if not all(v in RUN_STATUSES for v in values):
        known = ", ".join(sorted(RUN_STATUSES))
        message = f"«status» admite una lista separada por comas de: {known}."
        raise ApiError(422, "VALIDATION_ERROR", message, {"fields": {"status": message}})
    return list(dict.fromkeys(values))


@router.get("")
def list_runs(
    rule: str | None = None,
    status: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[int | None, Query(le=MAX_ID)] = None,
    conn: sqlite3.Connection = Depends(get_conn),
):
    where, args = [], []
    if rule is not None:
        where.append("r.rule = ?")
        args.append(rule)
    if status is not None:
        statuses = _parse_statuses(status)
        where.append(f"r.status IN ({','.join('?' * len(statuses))})")
        args.extend(statuses)
    if before is not None:
        where.append("r.id < ?")
        args.append(before)
    sql = (
        "SELECT r.id, r.rule, r.ts, r.status, r.dry_run, r.late, r.skipped_by, r.error, r.result, e.event "
        "FROM rule_runs r JOIN rule_events e ON e.id = r.event_id"
        + (" WHERE " + " AND ".join(where) if where else "")
        + " ORDER BY r.id DESC LIMIT ?"
    )
    rows = conn.execute(sql, (*args, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]
    runs = [
        {
            "id": r["id"],
            "rule": r["rule"],
            "ts": r["ts"],
            "status": r["status"],
            "dry_run": bool(r["dry_run"]),
            "late": bool(r["late"]),
            "skipped_by": r["skipped_by"],
            "error": r["error"],
            "event": json.loads(r["event"]),
            "result": None if r["result"] is None else json.loads(r["result"]),
        }
        for r in rows
    ]
    return {"runs": runs, "next_before": runs[-1]["id"] if more else None}
