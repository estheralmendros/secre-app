"""Search feature plugin (specs/local-search/prd3.md section 6): the reconcile, queue and night jobs."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
from collections.abc import Mapping, Sequence
from typing import Any

from app.rules.actions import ActionError
from app.rules.model import RuleError
from app.rules.registry import ActionContext, JobContext, Registry
from app.search import store
from app.search.query import QueryError, parse_query
from app.timeutil import MADRID, parse_iso

log = logging.getLogger(__name__)

RECONCILE_EVERY_S = 300
QUEUE_EVERY_S = 60
BODY_MAX_BYTES = 3500  # ntfy's default limit is 4096 bytes (same budget as mail/digest.py)
ACTION_TIMEOUT_S = 10
KINDS = ("doc", "email", "event")
LIMIT_DEFAULT = 5
LIMIT_MAX = 20
TITLE_Q_MAX = 60
LINE_MAX_CHARS = 200
SNIPPET_MAX_CHARS = 160
_KEYS = ("q", "limit", "kinds")


def _service(ctx: JobContext):
    service = ctx.services.get("search")
    return service if service is not None and service.enabled else None


async def reconcile_job(ctx: JobContext) -> None:
    service = _service(ctx)
    if service is None:
        return
    result = await service.reconcile(ctx.pool, ctx.db_slot, ctx.now)
    summary = {kind: result[kind] for kind in ("email", "event") if kind in result}
    changed = any(stats["upserted"] or stats["deleted"] for stats in summary.values())
    log.log(logging.INFO if changed else logging.DEBUG, "search reconcile done %s", summary)
    await service.refresh_watcher()  # a disk mounted later is picked up within one period


async def queue_job(ctx: JobContext) -> None:
    service = _service(ctx)
    if service is not None:
        await service.drain(ctx.now)


async def night_job(ctx: JobContext) -> None:
    service = _service(ctx)
    if service is not None:
        await service.night(ctx.now)


# --- search.run action (specs/local-search/prd4.md section 2) -------------------------------------------


def validate(params: Any) -> None:
    if not isinstance(params, Mapping):
        raise RuleError("search.run needs a mapping with at least 'q'")
    for key in params:
        if key not in _KEYS:
            raise RuleError(f"unknown search.run key '{key}'")
    q = params.get("q")
    if not isinstance(q, str) or not q:
        raise RuleError("search.run needs a non-empty string 'q'")
    if "limit" in params:
        limit = params["limit"]
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= LIMIT_MAX:
            raise RuleError(f"search.run 'limit' must be an integer from 1 to {LIMIT_MAX}")
    if "kinds" in params:
        kinds = params["kinds"]
        if not isinstance(kinds, list) or not kinds or any(k not in KINDS for k in kinds):
            raise RuleError(f"search.run 'kinds' must be a non-empty list of {', '.join(KINDS)}")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _sender(raw: str) -> str:
    """'Ana <ana@example.com>' -> 'Ana'; a bare address stays."""
    name = raw.split("<", 1)[0].strip()
    return name or raw.strip("<> ")


def _local(stamp: str | None) -> dt.datetime | None:
    try:
        return parse_iso(stamp).astimezone(MADRID) if stamp else None
    except ValueError:
        return None


def _day(stamp: str | None) -> str:
    when = _local(stamp)
    return when.strftime("%d/%m") if when else "?"


def _block(hit: store.Hit) -> str:
    meta = hit.meta_json
    title = hit.title or "(sin título)"
    if hit.kind == "doc":
        head = f"[Doc] {title} · {hit.root}/{hit.path}"
    elif hit.kind == "email":
        head = f"[Correo] {title} · {_sender(str(meta.get('sender', '')))}, {_day(hit.modified_at)}"
    else:
        start = _local(meta.get("start"))
        if meta.get("all_day"):
            date = str(meta.get("start_date") or "")
            when = f"{date[8:10]}/{date[5:7]}" if len(date) >= 10 else _day(meta.get("start"))
            head = f"[Evento] {title} · {when} (todo el día)"
        else:
            head = f"[Evento] {title} · {start.strftime('%d/%m %H:%M') if start else '?'}"
    lines = [_cut(" ".join(head.split()), LINE_MAX_CHARS)]
    if hit.kind == "doc":
        snippet = " ".join(store.snippet_plain(hit.snippet).split())
        if snippet:
            lines.append("  " + _cut(snippet, SNIPPET_MAX_CHARS))
    return "\n".join(lines)


def format_results(q: str, hits: Sequence[store.Hit], now: dt.datetime) -> tuple[str, str]:
    """The notification (title, body); pure. The body never exceeds BODY_MAX_BYTES UTF-8 bytes: it is cut
    at a block boundary and ends with ``…y N más``. ``now`` is unused today (every date is the hit's own)."""
    del now
    if not hits:
        return f"Sin resultados: {_cut(q, TITLE_Q_MAX)}", f"No he encontrado nada para «{q}»."
    title = f"Resultados: {_cut(q, TITLE_Q_MAX)}"
    blocks = [_block(h) for h in hits]
    total = len(blocks)

    def render(shown: int) -> str:
        parts = blocks[:shown]
        if shown < total:
            parts.append(f"…y {total - shown} más")
        return "\n".join(parts)

    for shown in range(total, -1, -1):
        body = render(shown)
        if len(body.encode("utf-8")) <= BODY_MAX_BYTES:
            return title, body
    raise AssertionError("unreachable: the suffix alone always fits")  # pragma: no cover


def _doc_url(doc_id: int) -> str:
    return f"/api/v1/search/files/{doc_id}"


async def execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = ctx.services.get("search")
    if service is None or not service.enabled:
        raise ActionError("search disabled")
    q = str(params["q"])
    try:
        parsed = parse_query(q)
    except QueryError as exc:
        raise ActionError(f"invalid query: {exc}") from None
    limit = params.get("limit", LIMIT_DEFAULT)
    kinds = frozenset(params.get("kinds", KINDS))

    def run() -> list[store.Hit]:
        with service.pool.connection() as conn:
            return store.search(conn, parsed, kinds=kinds, limit=limit, offset=0)[0]

    try:
        async with service.slot():
            hits = await asyncio.to_thread(run)
    except QueryError as exc:
        raise ActionError(f"invalid query: {exc}") from None
    title, body = format_results(q, hits, ctx.now)
    await ctx.notifier.notify(title, body, "default", ["mag"], None, rule=ctx.rule.id)
    return {
        "count": len(hits),
        "hits": [
            {
                "kind": h.kind,
                "id": h.id,
                "title": h.title,
                "url": _doc_url(h.id) if h.kind == "doc" else h.meta_json.get("html_link"),
            }
            for h in hits
        ],
    }


def register(registry: Registry) -> None:
    registry.register_job("search:reconcile", reconcile_job, every_s=RECONCILE_EVERY_S)
    registry.register_job("search:queue", queue_job, every_s=QUEUE_EVERY_S)
    registry.register_action("search.run", validate, execute, timeout_s=ACTION_TIMEOUT_S)


def register_night_job(registry: Registry, cron: str) -> None:
    """Called by create_app with the configured ``night_cron`` (DEFAULT_NIGHT_CRON when documents are off);
    skipped when the registry already has ``search:night`` (custom test registries)."""
    if "search:night" in registry.jobs:
        return
    registry.register_job("search:night", night_job, cron=cron, catch_up=False)
