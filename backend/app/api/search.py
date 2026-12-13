"""GET /api/v1/search, /files/{id}, /status (specs/local-search/prd4.md section 1).

search.db access waits on the search service's own limiter (``services["search"].slot()``), never on the
main ``db_slot``: the two limiters count different pools."""

from __future__ import annotations

import contextlib
import datetime as dt
import os
import sqlite3
from collections.abc import AsyncIterator, Iterator
from pathlib import Path as FsPath
from pathlib import PurePosixPath
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query, Request
from fastapi.responses import FileResponse

from app import auth
from app.api.deps import get_now, require_device
from app.api.errors import ApiError, not_found, validation
from app.search import links, scanner, store
from app.search.query import QueryError, parse_query
from app.search.service import SearchService, SearchStatus

router = APIRouter(prefix="/api/v1/search", tags=["search"])

KINDS = ("doc", "email", "event")
MEDIA_TYPES = {
    "md": "text/markdown; charset=utf-8",
    "markdown": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
FILE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "private, no-store",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "sandbox",
}


def _service(request: Request) -> SearchService:
    service = request.app.state.services.get("search")
    if service is None or not service.enabled:
        raise ApiError(
            409,
            "SEARCH_DISABLED",
            "La búsqueda no está disponible (ver GET /api/v1/search/status).",
            {},
        )
    return service


async def _search_slot(service: SearchService = Depends(_service)) -> AsyncIterator[None]:
    """Like ``deps._db_slot`` but on the search service's limiter."""
    async with service.slot():
        yield


def _search_conn(
    service: SearchService = Depends(_service), _slot: None = Depends(_search_slot)
) -> Iterator[sqlite3.Connection]:
    with service.pool.connection() as conn:
        yield conn


def _parse_kinds(raw: str | None) -> list[str]:
    if raw is None:
        return list(KINDS)
    wanted = {k.strip() for k in raw.split(",")}
    if not wanted <= set(KINDS):
        raise validation("Tipos válidos: doc, email, event.", "kinds")
    return [k for k in KINDS if k in wanted]


def _hit(request: Request, device_id: int, now: dt.datetime, h: store.Hit) -> dict[str, Any]:
    meta = dict(h.meta_json)
    url: str | None = None
    if h.kind == "doc":
        url = links.sign_file_link(request.app.state.file_link_key, h.id, device_id, now)
    elif h.kind == "event":
        url = meta.pop("html_link", None)
    return {
        "kind": h.kind,
        "id": h.id,
        "title": h.title,
        "snippet": store.snippet_html(h.snippet),
        "score": h.score,
        "modified_at": h.modified_at,
        "url": url,
        "meta": meta,
    }


@router.get("")
def search(
    request: Request,
    q: str,
    kinds: str | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=1000)] = 0,
    conn: sqlite3.Connection = Depends(_search_conn),
    device: auth.Device = Depends(require_device),
    now: dt.datetime = Depends(get_now),
) -> dict[str, Any]:
    kind_list = _parse_kinds(kinds)
    try:
        parsed = parse_query(q)
        hits, has_more = store.search(conn, parsed, kinds=frozenset(kind_list), limit=limit, offset=offset)
    except QueryError as exc:
        raise validation(str(exc), "q") from None
    return {
        "q": q,
        "kinds": kind_list,
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "hits": [_hit(request, device.id, now, h) for h in hits],
    }


def _doc_file(service: SearchService, row: sqlite3.Row | None) -> str:
    """The real path of an indexed document, checked now: inside its folder, a readable regular file."""
    if row is None or row["kind"] != "doc":
        raise not_found("Documento")
    folder = service.config.folder(row["root"]) if service.config else None
    if folder is None:
        raise not_found("Documento")
    base = os.path.realpath(folder.path)
    candidate = os.path.realpath(os.path.join(folder.path, row["path"]))
    try:
        inside = os.path.commonpath([base, candidate]) == base
    except ValueError:  # different drives
        inside = False
    if not (inside and candidate != base and os.path.isfile(candidate) and os.access(candidate, os.R_OK)):
        raise not_found("Documento")
    # still eligible now (a new ignore rule or extension change hides it before the night run does)
    if scanner.entry_for(folder, FsPath(folder.path, row["path"]), service.config.extensions) is None:
        raise not_found("Documento")
    return candidate


@router.get("/files/{doc_id}")
def get_file(
    doc_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    download: bool = False,
    service: SearchService = Depends(_service),
    conn: sqlite3.Connection = Depends(_search_conn),
) -> FileResponse:
    row = store.get_doc(conn, doc_id)
    candidate = _doc_file(service, row)
    name = PurePosixPath(row["path"]).name
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    return FileResponse(
        candidate,
        media_type=MEDIA_TYPES.get(ext, "application/octet-stream"),
        filename=name,
        content_disposition_type="attachment" if download else "inline",
        headers=FILE_HEADERS,
    )


@contextlib.asynccontextmanager
async def _status_slot(service: SearchService):
    if service.enabled:
        async with service.slot():
            yield
    else:
        yield


async def _optional_slot(request: Request) -> AsyncIterator[None]:
    service = request.app.state.services.get("search")
    if service is None:
        yield
        return
    async with _status_slot(service):
        yield


@router.get("/status")
def status(request: Request, _slot: None = Depends(_optional_slot)) -> dict[str, Any]:
    service = request.app.state.services.get("search")
    if service is None:
        return SearchStatus.disabled().as_dict()
    return service.status().as_dict()
