"""Generic named lists (``in_list`` rule conditions): GET /api/v1/lists, GET/PUT /api/v1/lists/{name}."""

from __future__ import annotations

import sqlite3

import regex
from fastapi import APIRouter, Depends, Request

from app import db
from app.api.deps import get_conn
from app.api.errors import ApiError, validation
from app.api.schemas import LIST_MAX_VALUES, ListChange, ListName, ListValues
from app.mail.classifier import compile_pattern
from app.rules import conditions

router = APIRouter(prefix="/api/v1/lists", tags=["lists"])


def _values(conn: sqlite3.Connection, name: str) -> dict:
    rows = conn.execute("SELECT value FROM lists WHERE name=? ORDER BY value", (name,)).fetchall()
    return {"name": name, "values": [r[0] for r in rows]}


@router.get("")
def list_names(conn: sqlite3.Connection = Depends(get_conn)):
    rows = conn.execute("SELECT name, COUNT(*) FROM lists GROUP BY name ORDER BY name").fetchall()
    return {"lists": [{"name": r[0], "count": r[1]} for r in rows]}


@router.get("/{name}")
def get_list(name: ListName, conn: sqlite3.Connection = Depends(get_conn)):
    return _values(conn, name)


def _pattern_error(index: int, value: str, field: str) -> ApiError:
    return ApiError(
        422,
        "VALIDATION_ERROR",
        f"Patrón no válido en la posición {index}: «{value}»",
        {"fields": {f"{field}.{index}": "expresión regular no válida"}},
    )


def _check_patterns(values: list[str], field: str = "values") -> None:
    """Every ``patterns`` value must compile with the classifier's flags (positions are request indexes)."""
    for index, value in enumerate(values):
        if len(value) > conditions.REGEX_MAX_LEN:
            raise _pattern_error(index, value, field)
        try:
            compile_pattern(value)
        except (regex.error, ValueError, OverflowError):
            raise _pattern_error(index, value, field) from None


@router.put("/{name}")
def put_list(
    name: ListName, body: ListValues, request: Request, conn: sqlite3.Connection = Depends(get_conn)
):
    if name == "patterns":
        _check_patterns(body.values)
    unique = sorted(set(body.values))
    with db.transaction(conn):
        conn.execute("DELETE FROM lists WHERE name=?", (name,))
        conn.executemany("INSERT INTO lists (name, value) VALUES (?,?)", [(name, v) for v in unique])
    request.app.state.changes.touch("lists")
    return {"name": name, "values": unique}


@router.post("/{name}/values")
def change_list(
    name: ListName, body: ListChange, request: Request, conn: sqlite3.Connection = Depends(get_conn)
):
    add, remove = list(dict.fromkeys(body.add)), list(dict.fromkeys(body.remove))
    if not add and not remove:
        raise validation("Indica valores en «add» o «remove»", "add")
    if overlap := set(add) & set(remove):
        raise validation(f"Valor en «add» y «remove»: {sorted(overlap)[0]}", "add")
    if name == "patterns":
        _check_patterns(add, "add")
    added: list[str] = []
    removed: list[str] = []
    with db.transaction(conn):
        for value in remove:
            if conn.execute("DELETE FROM lists WHERE name=? AND value=?", (name, value)).rowcount:
                removed.append(value)
        for value in add:
            if conn.execute(
                "INSERT INTO lists (name, value) VALUES (?,?) ON CONFLICT(name, value) DO NOTHING",
                (name, value),
            ).rowcount:
                added.append(value)
        total = conn.execute("SELECT COUNT(*) FROM lists WHERE name=?", (name,)).fetchone()[0]
        if total > LIST_MAX_VALUES:
            raise validation(f"La lista supera {LIST_MAX_VALUES} valores", "add")
    if added or removed:
        request.app.state.changes.touch("lists")
    return {**_values(conn, name), "added": added, "removed": removed}
