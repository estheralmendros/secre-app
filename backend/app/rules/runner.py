"""Rule runner (the bus consumer): evaluates an event, records ``rule_events`` and ``rule_runs``."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI

from app import db
from app.api.deps import db_slot
from app.bus import Event
from app.changes import touch_from
from app.notifier import NotifyError, record_notifications
from app.rules import engine, templates
from app.rules.actions import ActionError
from app.rules.engine import RuleOutcome
from app.rules.model import ActionCall, Rule
from app.rules.registry import ActionContext, EvalContext, Registry
from app.timeutil import MADRID, iso_utc

log = logging.getLogger(__name__)

PROVIDER_TIMEOUT_S = 2.0
INTERRUPTED = "interrupted: service stopped during the run"


# --- DB helpers (synchronous; call from a worker thread). Also used by the scheduler (dropped events) ---


def insert_rule_event(conn: sqlite3.Connection, event: Event, ts) -> int:
    cur = conn.execute(
        "INSERT INTO rule_events (event, ts) VALUES (?, ?)",
        (json.dumps(event.to_json(), ensure_ascii=False), iso_utc(ts)),
    )
    return int(cur.lastrowid)


def insert_rule_run(
    conn: sqlite3.Connection,
    *,
    rule: str,
    event_id: int,
    status: str,
    ts,
    result: Mapping[str, Any] | None = None,
    dry_run: bool = False,
    skipped_by: str | None = None,
    late: bool = False,
    error: str | None = None,
) -> int:
    cur = conn.execute(
        "INSERT INTO rule_runs (rule, event_id, status, result, dry_run, skipped_by, late, error, ts) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            rule,
            event_id,
            status,
            None if result is None else json.dumps(result, ensure_ascii=False),
            int(dry_run),
            skipped_by,
            int(late),
            error,
            iso_utc(ts),
        ),
    )
    return int(cur.lastrowid)


def mark_interrupted_runs(conn: sqlite3.Connection) -> int:
    """Startup, before the bus consumer: rows still 'running' become errors, their actions kept."""
    with db.transaction(conn):
        cur = conn.execute(
            "UPDATE rule_runs SET status='error', error=? WHERE status='running'", (INTERRUPTED,)
        )
        return cur.rowcount


def _fmt_timeout(seconds: float) -> str:
    return f"{seconds:g}s"


class RuleRunner:
    """``app.state`` must provide: settings, pool, clock, rules (RuleStore), notifier, ntfy_http."""

    def __init__(self, app: FastAPI, registry: Registry):
        self._app = app
        self._registry = registry

    # --- DB ------------------------------------------------------------------------------------------

    async def _db(self, fn, *args):
        def run():
            with self._app.state.pool.connection() as conn:
                return fn(conn, *args)

        async with db_slot(self._app):
            return await asyncio.to_thread(run)

    def _write(self, fn, *args):
        def tx(conn, *a):
            with db.transaction(conn):
                return fn(conn, *a)

        return self._db(tx, *args)

    # --- context -------------------------------------------------------------------------------------

    async def _provide(self, name: str, provider, now) -> Any:
        try:
            return await asyncio.wait_for(provider(now), PROVIDER_TIMEOUT_S)
        except Exception as exc:
            log.warning("context provider %s failed: %s", name, f"{type(exc).__name__}: {exc}".rstrip(": "))
            return None

    async def _eval_context(self, now) -> EvalContext:
        providers = self._registry.contexts
        lists_task = asyncio.create_task(self._db(_load_lists))
        values = await asyncio.gather(*(self._provide(n, p, now) for n, p in providers.items()))
        lists = await lists_task
        return EvalContext(lists=lists, now=now, extras=dict(zip(providers, values, strict=True)))

    # --- handling ------------------------------------------------------------------------------------

    async def handle_event(self, event: Event) -> None:
        state = self._app.state
        now_utc = state.clock()
        now = now_utc.astimezone(MADRID)
        rules = state.rules.current.rules
        if not any(r.enabled and r.when.matches(event) for r in rules):
            return
        ctx = await self._eval_context(now)
        plan = await asyncio.to_thread(engine.evaluate, event, rules, ctx)
        if not plan.outcomes:
            return
        event_id = await self._write(insert_rule_event, event, now_utc)
        late = bool(event.data.get("late", False))
        for outcome in plan.outcomes:
            try:
                await self._record(outcome, event, event_id, now_utc, now, late, ctx.extras)
            except Exception:
                log.exception("recording rule=%s failed for event %s", outcome.rule.id, event.type)

    async def _record(self, outcome: RuleOutcome, event, event_id, now_utc, now, late, extras) -> None:
        try:
            await self._record_outcome(outcome, event, event_id, now_utc, now, late, extras)
        finally:
            touch_from(self._app.state.services, "runs")

    async def _record_outcome(
        self, outcome: RuleOutcome, event, event_id, now_utc, now, late, extras
    ) -> None:
        rule = outcome.rule
        base = {"rule": rule.id, "event_id": event_id, "ts": now_utc, "late": late}
        if outcome.status == "skipped":
            await self._write(
                lambda c: insert_rule_run(c, status="skipped", skipped_by=outcome.skipped_by, **base)
            )
        elif outcome.status == "no_match":
            status = "error" if outcome.error else "no_match"
            await self._write(lambda c: insert_rule_run(c, status=status, error=outcome.error, **base))
        elif rule.dry_run:
            await self._dry_run(outcome, event, now, base, extras)
        else:
            await self._live_run(outcome, event, now, base, extras)

    def _render(self, call: ActionCall, rule: Rule, event: Event, now, extras: Mapping[str, Any]) -> Any:
        return templates.render_params(call.compiled, templates.build_context(event, rule, now, extras))

    async def _dry_run(self, outcome, event, now, base, extras) -> None:
        rule = outcome.rule
        entries, error = [], None
        for call in rule.then:
            try:
                params = self._render(call, rule, event, now, extras)
            except templates.TemplateError as exc:
                entries.append(
                    {"action": call.name, "params": call.params, "status": "error", "error": str(exc)}
                )
                error = error or str(exc)
                continue
            log.info("dry run rule=%s would run %s", rule.id, call.name)
            entries.append({"action": call.name, "params": params, "status": "would_run"})
        result = {"actions": entries, "would_stop": outcome.would_stop}
        status = "error" if error else "dry_run"
        await self._write(
            lambda c: insert_rule_run(c, status=status, result=result, dry_run=True, error=error, **base)
        )

    async def _live_run(self, outcome, event, now, base, extras) -> None:
        rule = outcome.rule
        result: dict[str, Any] = {"actions": [], "would_stop": False}
        run_id = await self._write(lambda c: insert_rule_run(c, status="running", result=result, **base))
        first_error = None
        for call in rule.then:
            entry = await self._run_action(call, rule, event, now, extras)
            result["actions"].append(entry)
            if entry["status"] == "error" and first_error is None:
                first_error = f"{call.name}: {entry['error']}"
            await self._write(
                lambda c: c.execute(
                    "UPDATE rule_runs SET result=? WHERE id=?",
                    (json.dumps(result, ensure_ascii=False), run_id),
                )
            )
        await self._write(
            lambda c: c.execute(
                "UPDATE rule_runs SET status=?, error=? WHERE id=?",
                ("error" if first_error else "ok", first_error, run_id),
            )
        )

    async def _run_action(
        self, call: ActionCall, rule: Rule, event: Event, now, extras: Mapping[str, Any]
    ) -> dict[str, Any]:
        state = self._app.state
        actx = ActionContext(
            event=event,
            rule=rule,
            now=now,
            settings=state.settings,
            notifier=state.notifier,
            http=state.ntfy_http,
            rule_writer=state.rules,
            pool=state.pool,
            db_slot=lambda: db_slot(self._app),
            services=state.services,
        )
        return await execute_action(
            self._registry, call, templates.build_context(event, rule, now, extras), actx
        )


async def execute_action(
    registry: Registry, call: ActionCall, template_ctx: Mapping[str, Any], actx: ActionContext
) -> dict[str, Any]:
    """Render, run (with timeout and suppression marks) one action; returns the run-result entry.
    Shared by the rule runner and the voice dispatcher."""
    entry: dict[str, Any] = {"action": call.name, "params": call.params}
    rule = actx.rule
    try:
        params = templates.render_params(call.compiled, template_ctx)
    except templates.TemplateError as exc:
        return {**entry, "status": "error", "error": str(exc)}
    entry["params"] = params
    spec = registry.get_action(call.name)
    if spec is None:
        return {**entry, "status": "error", "error": f"unknown action '{call.name}'"}
    try:
        async with asyncio.timeout(spec.timeout_s) as deadline:
            with record_notifications() as records:
                detail = await spec.execute(params, actx)
    except TimeoutError:
        if not deadline.expired():
            log.exception("action %s raised TimeoutError rule=%s", call.name, rule.id)
            return {**entry, "status": "error", "error": "unexpected error: TimeoutError"}
        return {**entry, "status": "error", "error": f"timeout after {_fmt_timeout(spec.timeout_s)}"}
    except (ActionError, NotifyError) as exc:
        return {**entry, "status": "error", "error": str(exc)}
    except Exception as exc:
        log.exception("action %s failed rule=%s", call.name, rule.id)
        return {**entry, "status": "error", "error": f"unexpected error: {type(exc).__name__}"}
    try:
        safe = json.loads(json.dumps(dict(detail or {}), default=str, ensure_ascii=False))
    except (TypeError, ValueError, RecursionError):
        log.exception("action %s returned an unserialisable detail rule=%s", call.name, rule.id)
        return {**entry, "status": "error", "error": "action detail is not serialisable"}
    held = next((r for r in records if r.suppressed), None)
    if held is not None:
        entry = {**entry, "suppressed": True, "suppressed_mode": held.mode}
    return {**entry, "status": "ok", "detail": safe}


def _load_lists(conn: sqlite3.Connection) -> dict[str, frozenset[str]]:
    lists: dict[str, set[str]] = {}
    for name, value in conn.execute("SELECT name, value FROM lists"):
        lists.setdefault(name, set()).add(str(value).casefold())
    return {k: frozenset(v) for k, v in lists.items()}
