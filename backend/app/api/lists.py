"""Generic named lists (``in_list`` rule conditions): GET /api/v1/lists, GET/PUT /api/v1/lists/{name}."""

from __future__ import annotations

import sqlite3

import regex
from fastapi import APIRouter, Depends

from app import db
from app.api.deps import get_conn
from app.api.errors import ApiError
from app.api.schemas import ListName, ListValues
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


def _pattern_error(index: int, value: str) -> ApiError:
    return ApiError(
        422,
        "VALIDATION_ERROR",
        f"Patrón no válido en la posición {index}: «{value}»",
        {"fields": {f"values.{index}": "expresión regular no válida"}},
    )


def _check_patterns(values: list[str]) -> None:
    """Every ``patterns`` value must compile with the classifier's flags (positions are request indexes)."""
    for index, value in enumerate(values):
        if len(value) > conditions.REGEX_MAX_LEN:
            raise _pattern_error(index, value)
        try:
            compile_pattern(value)
        except (regex.error, ValueError, OverflowError):
            raise _pattern_error(index, value) from None


@router.put("/{name}")
def put_list(name: ListName, body: ListValues, conn: sqlite3.Connection = Depends(get_conn)):
    if name == "patterns":
        _check_patterns(body.values)
    unique = sorted(set(body.values))
    with db.transaction(conn):
        conn.execute("DELETE FROM lists WHERE name=?", (name,))
        conn.executemany("INSERT INTO lists (name, value) VALUES (?,?)", [(name, v) for v in unique])
    return {"name": name, "values": unique}
