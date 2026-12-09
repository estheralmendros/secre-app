"""Generic named lists (``in_list`` rule conditions): GET /api/v1/lists, GET/PUT /api/v1/lists/{name}."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from app import db
from app.api.deps import get_conn
from app.api.schemas import ListName, ListValues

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


@router.put("/{name}")
def put_list(name: ListName, body: ListValues, conn: sqlite3.Connection = Depends(get_conn)):
    unique = sorted(set(body.values))
    with db.transaction(conn):
        conn.execute("DELETE FROM lists WHERE name=?", (name,))
        conn.executemany("INSERT INTO lists (name, value) VALUES (?,?)", [(name, v) for v in unique])
    return {"name": name, "values": unique}
