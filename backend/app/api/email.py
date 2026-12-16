"""GET /api/v1/email/status and GET /api/v1/inbox (specs/email-triage/prd3.md section 5)."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import get_conn
from app.api.errors import not_found
from app.api.schemas import MAX_ID, PathId
from app.mail import store
from app.mail.classifier import matching_list_values
from app.timeutil import iso_utc

status_router = APIRouter(prefix="/api/v1/email", tags=["email"])
inbox_router = APIRouter(prefix="/api/v1/inbox", tags=["email"])


@status_router.get("/status")
def email_status(request: Request):
    service = request.app.state.services.get("email")
    if service is None:  # no lifespan, or startup failed before the service was set
        return {"enabled": False, "accounts": []}
    accounts = [
        {
            "name": s.name,
            "provider": s.provider,
            "user": s.user,
            "state": s.state,
            "last_error": s.last_error,
            "last_connected_at": iso_utc(s.last_connected_at) if s.last_connected_at else None,
            "last_uid": s.last_uid,
        }
        for s in service.statuses()
    ]
    return {"enabled": service.enabled, "accounts": accounts}


@inbox_router.get("")
def list_inbox(
    level: Literal["vip", "normal", "noise"] | None = None,
    account: str | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before_id: Annotated[int | None, Query(le=MAX_ID)] = None,
    conn: sqlite3.Connection = Depends(get_conn),
):
    emails, next_before_id = store.inbox_page(conn, level, account, limit, before_id)
    return {"emails": emails, "next_before_id": next_before_id, "counts": store.level_counts(conn, account)}


@inbox_router.get("/{email_id}")
def get_email(email_id: PathId, conn: sqlite3.Connection = Depends(get_conn)):
    email = store.email_detail(conn, email_id)
    if email is None:
        raise not_found("Correo")
    values = {"vip": [], "muted": []}
    for name, value in conn.execute(
        "SELECT name, value FROM lists WHERE name IN ('vip', 'muted') ORDER BY value"
    ):
        values[name].append(value)
    vip, muted = matching_list_values(email["from_addr"], values["vip"], values["muted"])
    return {"email": email, "match": {"vip": vip, "muted": muted}}
