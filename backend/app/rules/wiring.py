"""Glue between the RuleStore (worker threads) and the event loop: ``apply_ruleset`` and ``on_change``.

Plugging the scheduler (slice 3): append an ``async def rebuild(ruleset: RuleSet)`` to
``app.state.ruleset_hooks`` in the lifespan (``apply_ruleset`` awaits each hook on the loop thread)."""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
from collections.abc import Awaitable, Callable

from fastapi import FastAPI

from app.api.deps import db_slot
from app.bus import Event
from app.context.state import STATE_EVENT_TYPES
from app.rules.loader import RuleSet

log = logging.getLogger(__name__)

APPLY_TIMEOUT_S = 5.0


async def apply_ruleset(app: FastAPI, ruleset: RuleSet) -> None:
    """Runs on the loop: publish the snapshot and run every hook (scheduler rebuild)."""
    app.state.ruleset = ruleset
    for hook in list(app.state.ruleset_hooks):
        try:
            await hook(ruleset)
        except Exception:
            log.exception("ruleset hook failed")


def make_on_change(app: FastAPI) -> Callable[[RuleSet], None]:
    """``RuleStore.on_change``: hands the snapshot to the loop and waits (5 s) so a write returns live.

    Called from a non-loop thread under the store lock. On timeout the file is already on disk: it is
    logged, and the loop applies the snapshot when it catches up."""

    def on_change(ruleset: RuleSet) -> None:
        loop: asyncio.AbstractEventLoop | None = getattr(app.state, "loop", None)
        if loop is None or loop.is_closed():  # no lifespan running: nothing to rebuild
            app.state.ruleset = ruleset
            return
        future = asyncio.run_coroutine_threadsafe(apply_ruleset(app, ruleset), loop)
        try:
            future.result(timeout=APPLY_TIMEOUT_S)
        except concurrent.futures.TimeoutError:
            log.error("applying the ruleset took more than %ss; it will be applied late", APPLY_TIMEOUT_S)

    return on_change


def make_event_handler(app: FastAPI) -> Callable[[Event], Awaitable[None]]:
    """The bus default handler: context state first, then the voice dispatcher, then the rules.

    A failure in the first two steps is logged and never prevents the rules from running. The
    ``context.changed`` events that ``apply_event`` publishes queue behind the current event."""

    async def handle_event(event: Event) -> None:
        if event.type in STATE_EVENT_TYPES:
            try:
                await app.state.services["context"].apply_event(event, lambda: db_slot(app))
            except Exception:
                log.exception("context update failed for event %s", event.type)
        if event.type == "voice.command":  # like the step above: failures are logged, rules still run
            try:
                await app.state.voice.handle_event(event)
            except Exception:
                log.exception("voice dispatch failed for event %s", event.type)
        await app.state.runner.handle_event(event)

    return handle_event
