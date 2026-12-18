"""Rules API (prd2 section 9): GET /api/v1/rules, PUT /api/v1/rules/{id}, POST /api/v1/rules/{id}/toggle.

``RuleStore`` does blocking file I/O and refuses to run on the loop thread, so its calls go to a worker."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from typing import Annotated, Any

from anyio import to_thread
from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from ruamel.yaml import YAML

from app import db
from app.api.deps import db_slot, get_conn
from app.api.errors import ApiError, not_found
from app.rules.loader import LoadError, RuleNotFound
from app.rules.model import RULE_ID_RE, Rule, RuleError
from app.timeutil import iso_utc

router = APIRouter(prefix="/api/v1/rules", tags=["rules"])

MAX_RULE_BYTES = 64 * 1024
YAML_TYPES = ("application/yaml", "application/x-yaml", "text/yaml", "text/plain")
RuleId = Annotated[str, Path(pattern=RULE_ID_RE.pattern)]

INVALID_MESSAGE = "La regla no es válida."
INVALID_FILE_MESSAGE = "Corrige el fichero de la regla antes de activarla o desactivarla."


# Runs whose actions ran or would run; no_match and skipped do not count as "the rule did something".
_LAST_RUN_SQL = (
    "SELECT j.value AS rule, r.id, r.ts, r.status, r.dry_run FROM json_each(?) j "
    "JOIN rule_runs r ON r.id = (SELECT id FROM rule_runs WHERE rule = j.value "
    "AND status IN ('ok', 'error', 'dry_run', 'running') ORDER BY id DESC LIMIT 1)"
)


def last_runs(conn: sqlite3.Connection, rule_ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    """Newest run per rule id that did (or would do) something, in one statement."""
    rows = conn.execute(_LAST_RUN_SQL, (json.dumps(list(rule_ids)),)).fetchall()
    return {
        r["rule"]: {"id": r["id"], "ts": r["ts"], "status": r["status"], "dry_run": bool(r["dry_run"])}
        for r in rows
    }


def _last_run_of(pool, rule_id: str) -> dict[str, Any] | None:
    """Worker-thread read for the async routes."""
    with pool.connection() as conn:
        return last_runs(conn, [rule_id]).get(rule_id)


async def _last_run_async(request: Request, rule_id: str) -> dict[str, Any] | None:
    """Pooled read behind the db slot. The rule file is already written by now, so a busy pool must not
    turn the request into a 500: the run summary is just left out."""
    try:
        async with db_slot(request.app):
            return await to_thread.run_sync(_last_run_of, request.app.state.pool, rule_id)
    except db.PoolTimeoutError:
        return None


def rule_item(
    request: Request, rule: Rule, source: str, last_run: dict[str, Any] | None = None
) -> dict[str, Any]:
    next_run = request.app.state.scheduler.next_run(rule.id) if rule.enabled else None
    return {
        "id": rule.id,
        "description": rule.description,
        "enabled": rule.enabled,
        "dry_run": rule.dry_run,
        "priority": rule.priority,
        "stop": rule.stop,
        "when": rule.when.name,
        "file": rule.source_file,
        "next_run": None if next_run is None else iso_utc(next_run),
        "source": source,
        "last_run": last_run,
    }


def invalid_item(err: LoadError) -> dict[str, Any]:
    return {"file": err.file, "error": err.error, "line": err.line, "source": err.source}


@router.get("")
def list_rules(request: Request, conn: sqlite3.Connection = Depends(get_conn)):
    current = request.app.state.rules.current
    rules = sorted(current.rules, key=lambda r: (-r.priority, r.id))
    runs = last_runs(conn, (r.id for r in rules))
    return {
        "rules": [rule_item(request, r, current.sources.get(r.id, ""), runs.get(r.id)) for r in rules],
        "invalid": [invalid_item(e) for e in sorted(current.errors, key=lambda e: e.file)],
    }


def _declared_id(text: str) -> object:
    try:
        doc = YAML(typ="safe").load(text)
    except Exception:  # noqa: BLE001 - any parse problem is reported by the real parser
        return None
    return doc.get("id") if isinstance(doc, dict) else None


def _check_and_write(store, rule_id: str, text: str):
    """Worker-thread body of PUT: the YAML id pre-check (up to 64 KB to parse) and the write."""
    declared = _declared_id(text)
    if isinstance(declared, str) and declared != rule_id:
        raise ApiError(
            422,
            "RULE_ID_MISMATCH",
            "El id de la regla no coincide con el de la URL.",
            {"error": f"id '{declared}' must equal '{rule_id}'", "line": None},
        )
    return store.write_rule(rule_id, text)


@router.put("/{rule_id}")
async def put_rule(rule_id: RuleId, request: Request):
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype not in YAML_TYPES:
        raise ApiError(
            422, "VALIDATION_ERROR", "Datos no válidos", {"fields": {"_": "Content-Type no válido"}}
        )
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_RULE_BYTES:
            raise ApiError(413, "BODY_TOO_LARGE", "La petición supera el tamaño máximo permitido")
        chunks.append(chunk)
    try:
        text = b"".join(chunks).decode("utf-8")
    except UnicodeDecodeError:
        raise ApiError(
            422, "RULE_INVALID", INVALID_MESSAGE, {"error": "the file is not valid UTF-8", "line": None}
        ) from None
    store = request.app.state.rules
    try:
        rule, created = await to_thread.run_sync(_check_and_write, store, rule_id, text)
    except RuleError as exc:
        raise ApiError(
            422, "RULE_INVALID", INVALID_MESSAGE, {"error": exc.message, "line": exc.line}
        ) from None
    last_run = await _last_run_async(request, rule.id)
    return JSONResponse(
        {"rule": rule_item(request, rule, text, last_run)}, status_code=201 if created else 200
    )


@router.post("/{rule_id}/toggle")
async def toggle_rule(rule_id: RuleId, request: Request):
    store = request.app.state.rules
    current = store.current
    rule = next((r for r in current.rules if r.id == rule_id), None)
    if rule is None:
        if any(e.file == f"{rule_id}.yml" for e in current.errors):
            raise ApiError(409, "RULE_INVALID_FILE", INVALID_FILE_MESSAGE)
        raise not_found("Regla")
    try:
        updated = await to_thread.run_sync(store.set_enabled, rule_id, not rule.enabled)
    except RuleNotFound:
        # set_enabled reloads first: a hand edit the watcher had not seen may have made the file invalid
        if any(e.file == f"{rule_id}.yml" for e in store.current.errors):
            raise ApiError(409, "RULE_INVALID_FILE", INVALID_FILE_MESSAGE) from None
        raise not_found("Regla") from None
    except RuleError:
        raise ApiError(409, "RULE_INVALID_FILE", INVALID_FILE_MESSAGE) from None
    last_run = await _last_run_async(request, rule_id)
    return {"rule": rule_item(request, updated, store.current.sources.get(rule_id, ""), last_run)}
