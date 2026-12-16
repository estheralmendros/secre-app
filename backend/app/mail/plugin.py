"""Email feature plugin: seven rule actions and the ``email:prune`` job (specs/email-triage/prd3.md)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import logging
import re
from collections.abc import Callable, Mapping
from typing import Any, TypeVar

from app import builtin_jobs, db
from app.changes import touch_from
from app.mail import digest, lookup, store
from app.mail.accounts import folder_problem, is_forbidden_folder
from app.mail.digest import DigestItem
from app.mail.mailbox import EmailRef, MailboxClient, MailboxError
from app.rules.actions import ActionError
from app.rules.model import RuleError
from app.rules.registry import ActionContext, JobContext, Registry
from app.timeutil import iso_utc
from app.voice.normalize import fold

log = logging.getLogger(__name__)

T = TypeVar("T")

LABEL_MAX = 100
SUMMARY_DAYS = 7
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SYSTEM_LABEL_PREFIXES = ("[gmail]/", "[google mail]/")


def _is_template(s: str) -> bool:
    return "{{" in s or "{%" in s


# ---- validation ------------------------------------------------------------------------------------


def label_problem(label: str) -> str | None:
    if not label or len(label) > LABEL_MAX:
        return f"a non-empty string of at most {LABEL_MAX} characters"
    if _CONTROL.search(label):
        return "no control characters"
    if label.startswith("\\"):
        return "system labels (starting with a backslash) cannot be set"
    if label.casefold().startswith(_SYSTEM_LABEL_PREFIXES):
        return "Gmail system labels cannot be set"
    if is_forbidden_folder(label):
        return "trash and spam labels are not allowed"
    return None


def _string_validator(action: str, what: str, problem: Callable[[str], str | None]):
    def validate(params: Any) -> None:
        if not isinstance(params, str):
            raise RuleError(f"{action} needs a string {what}")
        if _is_template(params):
            return  # checked again after rendering
        reason = problem(params)
        if reason:
            raise RuleError(f"invalid {what} for {action}: {reason}")

    return validate


def _empty_validator(action: str):
    def validate(params: Any) -> None:
        if not isinstance(params, Mapping):
            raise RuleError(f"{action} takes no parameters: use {{}}")
        for key in params:
            raise RuleError(f"unknown {action} key '{key}'")

    return validate


def _from_validator(params: Any) -> None:
    if not isinstance(params, Mapping):
        raise RuleError("email.from needs a mapping like {quien: Ana}")
    for key in params:
        if key != "quien":
            raise RuleError(f"unknown email.from key '{key}'")
    if not isinstance(params.get("quien"), str):
        raise RuleError("email.from needs a string 'quien'")


# ---- helpers ---------------------------------------------------------------------------------------


async def _db(ctx: ActionContext, fn: Callable[[Any], T], *, write: bool = False) -> T:
    if ctx.pool is None:
        raise ActionError("database not available")

    def run() -> T:
        with ctx.pool.connection() as conn:
            if write:
                with db.transaction(conn):
                    result = fn(conn)
                touch_from(ctx.services, "inbox")  # after the commit; any thread
                return result
            return fn(conn)

    slot = ctx.db_slot() if ctx.db_slot is not None else contextlib.nullcontext()
    async with slot:
        return await asyncio.to_thread(run)


async def _persist_after_imap(ctx: ActionContext, fn: Callable[[Any], Any], what: str) -> None:
    """The DB write that records an IMAP change already made.

    Shielded: an action deadline (or any cancellation) while waiting must not abandon the write and leave
    the row looking untouched. A failure is logged at ERROR (the operator can reconcile by hand) and
    re-raised so the run is recorded as an error."""
    task = asyncio.ensure_future(_db(ctx, fn, write=True))

    def report(done: asyncio.Future) -> None:
        if not done.cancelled() and done.exception() is not None:
            log.error("email %s: IMAP change done but the DB write failed", what, exc_info=done.exception())

    task.add_done_callback(report)
    await asyncio.shield(task)


async def _email_row(ctx: ActionContext) -> Mapping[str, Any]:
    if ctx.event.device_id is not None:
        raise ActionError("email actions only run on server events")
    email_id = ctx.event.data.get("email_id")
    if isinstance(email_id, bool) or not isinstance(email_id, int):
        raise ActionError("event has no email_id")
    row = await _db(ctx, lambda conn: store.get_email(conn, email_id))
    if row is None:
        raise ActionError(f"email not found: {email_id}")
    return row


def _mailbox(ctx: ActionContext, row: Mapping[str, Any]) -> MailboxClient:
    service = ctx.services.get("email")
    if service is None or not service.enabled:
        raise ActionError("email feature disabled")
    mailbox = service.mailbox(row["account"])
    if mailbox is None:
        raise ActionError(f"unknown account: {row['account']}")
    return mailbox


async def _mailbox_call(coro):
    try:
        return await coro
    except MailboxError as exc:
        raise ActionError(str(exc)) from None


def _ref(row: Mapping[str, Any]) -> EmailRef:
    return EmailRef(row["uidvalidity"], row["uid"])


# ---- actions ---------------------------------------------------------------------------------------


async def label_execute(params: str, ctx: ActionContext) -> Mapping[str, Any]:
    row = await _email_row(ctx)
    if label_problem(params):
        raise ActionError("invalid label")
    mailbox = _mailbox(ctx, row)
    await _mailbox_call(mailbox.add_label(_ref(row), params))
    await _db(ctx, lambda conn: store.add_label_to_row(conn, row["id"], params), write=True)
    return {"email_id": row["id"], "label": params}


async def move_execute(params: str, ctx: ActionContext) -> Mapping[str, Any]:
    row = await _email_row(ctx)
    if folder_problem(params):
        raise ActionError("invalid folder")
    mailbox = _mailbox(ctx, row)
    if row["archived_at"] is not None:
        return {"email_id": row["id"], "folder": row["folder"], "skipped": "already archived"}
    await _mailbox_call(mailbox.move(_ref(row), params))
    await _persist_after_imap(
        ctx,
        lambda conn: store.mark_archived(conn, row["id"], ctx.now, params),
        f"{row['id']} moved to {params!r}",
    )
    return {"email_id": row["id"], "folder": params}


async def archive_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    row = await _email_row(ctx)
    mailbox = _mailbox(ctx, row)
    if row["archived_at"] is not None:
        return {"email_id": row["id"], "folder": row["folder"], "skipped": "already archived"}
    folder = await _mailbox_call(mailbox.archive(_ref(row)))
    await _persist_after_imap(
        ctx,
        lambda conn: store.mark_archived(conn, row["id"], ctx.now, folder),
        f"{row['id']} archived to {folder!r}",
    )
    return {"email_id": row["id"], "folder": folder}


async def digest_add_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    row = await _email_row(ctx)
    queued = await _db(ctx, lambda conn: store.queue_digest(conn, row["id"], ctx.now), write=True)
    return {"email_id": row["id"], "queued": queued}


def _items(rows) -> list[DigestItem]:
    return [DigestItem(r["from_name"] or "", r["from_addr"] or "", r["subject"] or "") for r in rows]


async def digest_send_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    rows = await _db(ctx, store.pending_digest_rows)
    if not rows:
        return {"count": 0, "sent": False}
    title, body = digest.format_digest(_items(rows))
    await ctx.notifier.notify(title, body, "default", ["incoming_envelope"], None, rule=ctx.rule.id)
    ids = [r["id"] for r in rows]
    await _persist_after_imap(
        ctx,
        lambda conn: store.mark_digested(conn, ids, ctx.now),
        f"digest {ids} sent (notification delivered, rows not marked)",
    )
    return {"count": len(rows), "sent": True}


async def archived_summary_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    since = ctx.now - dt.timedelta(days=SUMMARY_DAYS)
    rows = await _db(ctx, lambda conn: store.archived_since_rows(conn, since))
    if not rows:
        return {"count": 0, "sent": False}
    title, body = digest.format_archived_summary(_items(rows))
    await ctx.notifier.notify(title, body, "low", ["file_folder"], None, rule=ctx.rule.id)
    return {"count": len(rows), "sent": True}


async def from_execute(params: Mapping[str, Any], ctx: ActionContext) -> Mapping[str, Any]:
    service = ctx.services.get("email")
    if service is None or not service.enabled:
        raise ActionError("email disabled")
    quien = " ".join(str(params["quien"]).split())
    needle = fold(quien)
    if not needle:
        await ctx.notifier.notify(
            "Correo",
            "¿De quién? Di, por ejemplo, «correos de Ana».",
            "default",
            ["incoming_envelope"],
            None,
            rule=ctx.rule.id,
        )
        raise ActionError("empty sender")
    since = ctx.now - dt.timedelta(days=lookup.LOOKUP_DAYS)
    # matching folds up to 2000 rows: keep it in the worker thread, off the event loop
    matches = await _db(ctx, lambda conn: lookup.match_sender(store.recent_for_lookup(conn, since), needle))
    title, body = lookup.format_from(quien, matches)
    await ctx.notifier.notify(title, body, "default", ["incoming_envelope"], None, rule=ctx.rule.id)
    return {"matches": len(matches), "shown": min(len(matches), lookup.SHOWN_MAX)}


# ---- prune job -------------------------------------------------------------------------------------


def _prune(ctx: JobContext) -> int:
    cutoff = ctx.now - dt.timedelta(days=ctx.settings.retention_days)
    with ctx.pool.connection() as conn:
        return builtin_jobs.delete_in_batches(conn, "emails", "ingested_at < ?", (iso_utc(cutoff),))


async def prune_job(ctx: JobContext) -> None:
    async with ctx.db_slot() if ctx.db_slot is not None else contextlib.nullcontext():
        deleted = await asyncio.to_thread(_prune, ctx)
    log.info("email prune done %s", {"emails": deleted})


def register(registry: Registry) -> None:
    registry.register_action(
        "email.label", _string_validator("email.label", "label", label_problem), label_execute, 60
    )
    registry.register_action(
        "email.move", _string_validator("email.move", "folder", folder_problem), move_execute, 60
    )
    registry.register_action("email.archive", _empty_validator("email.archive"), archive_execute, 60)
    registry.register_action("digest.add", _empty_validator("digest.add"), digest_add_execute, 10)
    registry.register_action("digest.send", _empty_validator("digest.send"), digest_send_execute, 15)
    registry.register_action(
        "email.archived_summary",
        _empty_validator("email.archived_summary"),
        archived_summary_execute,
        15,
    )
    registry.register_action("email.from", _from_validator, from_execute, 10)
    registry.register_job("email:prune", prune_job, cron="50 3 * * *")
