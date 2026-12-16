"""Voice dispatcher: text -> command -> actions -> answer (specs/phone-signals/prd3.md section 5)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol, TypeVar

from fastapi import FastAPI

from app import db
from app.api.deps import db_slot
from app.bus import Event
from app.changes import touch_from
from app.context.plugin import context_vars
from app.rules import templates
from app.rules.registry import ActionContext, Registry
from app.rules.runner import execute_action, insert_rule_event, insert_rule_run
from app.timeutil import MADRID, iso_utc
from app.voice.commands import TEXT_MAX_CHARS, match_command, suggest
from app.voice.normalize import Normalized, normalize

if TYPE_CHECKING:
    from app.notifier import WsHub
    from app.voice.commands import CommandSet

log = logging.getLogger(__name__)

BODY_MAX_BYTES = 3500
ANSWER_TITLE = "Asistente"
Via = Literal["api", "event"]
T = TypeVar("T")
NO_COMMANDS = "No hay comandos de voz configurados (commands.yml)."


class NotifierLike(Protocol):
    """What ``VoiceNotifier`` needs from the real ``Notifier``."""

    hub: WsHub

    @property
    def clock(self) -> Callable[[], dt.datetime]: ...

    async def notify(
        self,
        title: str,
        body: str,
        priority: str = "default",
        tags: Sequence[str] = (),
        topic: str | None = None,
        rule: str | None = None,
        *,
        bypass_mode: bool = False,
    ) -> str: ...


@dataclass(frozen=True)
class Answer:
    title: str
    body: str


@dataclass(frozen=True)
class VoiceResult:
    matched: bool
    command: str | None
    status: Literal["ok", "error", "no_match"]
    answer: Answer
    suggestions: tuple[str, ...]
    run_id: int


def _cut(text: str, limit: int = BODY_MAX_BYTES) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    head = raw[:limit].decode("utf-8", errors="ignore")
    nl = head.rfind("\n")
    return head[:nl] if nl > 0 else head


class VoiceNotifier:
    """Duck-types ``Notifier.notify`` for actions: records every call as an answer."""

    def __init__(self, notifier: NotifierLike, *, rule: str, forward_to_ntfy: bool):
        self._notifier = notifier
        self._rule = rule
        self._forward = forward_to_ntfy
        self.captured: list[Answer] = []

    async def notify(
        self,
        title: str,
        body: str,
        priority: str = "default",
        tags: Sequence[str] = (),
        topic: str | None = None,
        rule: str | None = None,
        *,
        bypass_mode: bool = False,
    ) -> str:
        self.captured.append(Answer(title, body))
        if self._forward:
            return await self._notifier.notify(
                title, body, priority, tags, topic, rule=self._rule, bypass_mode=True
            )
        await self._notifier.hub.broadcast(
            {
                "type": "notification",
                "ts": iso_utc(self._notifier.clock()),
                "rule": self._rule,
                "title": title,
                "body": body,
                "priority": priority,
                "tags": list(tags),
                "suppressed": False,
                "voice": True,
            }
        )
        return ""

    def answer(self) -> Answer | None:
        if not self.captured:
            return None
        first = self.captured[0]
        if len(self.captured) == 1:
            return Answer(first.title, _cut(first.body))
        parts = [first.body] + [f"{a.title}\n{a.body}" for a in self.captured[1:]]
        return Answer(first.title, _cut("\n\n".join(parts)))


def _no_match_body(commands: CommandSet, suggestions: tuple[str, ...]) -> str:
    if suggestions:
        return "No te he entendido. ¿Quizás: " + ", ".join(f"«{s}»" for s in suggestions) + "?"
    if not commands.commands:
        return NO_COMMANDS
    examples = [c.examples[0] for c in commands.commands[:2]]
    return "No te he entendido. Prueba, por ejemplo, " + " o ".join(f"«{e}»" for e in examples) + "."


class VoiceDispatcher:
    def __init__(self, app: FastAPI, registry: Registry):
        self._app = app
        self._registry = registry

    async def _write(self, fn: Callable[..., T], *args: Any) -> T:
        def run():
            with self._app.state.pool.connection() as conn, db.transaction(conn):
                return fn(conn, *args)

        async with db_slot(self._app):
            result = await asyncio.to_thread(run)
        touch_from(self._app.state.services, "runs")
        return result

    async def dispatch(
        self, text: str, *, device_id: int | None, via: Via, event: Event | None = None
    ) -> VoiceResult:
        state = self._app.state
        commands = state.commands_file.current  # once per call
        n = normalize(text[:TEXT_MAX_CHARS])
        now_utc = state.clock()
        now = now_utc.astimezone(MADRID)
        if event is None:
            event = Event("voice.command", now_utc, device_id, {"text": text, "via": "api"})
        match = await asyncio.to_thread(match_command, commands, n)
        if match is None:
            return await self._no_match(commands, n, text, via, event, now_utc)

        cmd = match.command
        vnotifier = VoiceNotifier(state.notifier, rule=cmd.rule.id, forward_to_ntfy=via == "event")
        voice_info = {"text": text, "via": via, "groups": dict(match.groups)}
        result: dict[str, Any] = {"actions": [], "would_stop": False, "voice": voice_info}

        def start(conn):  # one transaction: no orphan event if the run row cannot be written
            event_id = insert_rule_event(conn, event, now_utc)
            return insert_rule_run(
                conn, rule=cmd.rule.id, event_id=event_id, status="running", ts=now_utc, result=result
            )

        run_id = await self._write(start)
        extras = {"context": context_vars(state.services["context"], now)}
        tctx = templates.build_context(event, cmd.rule, now, extras)
        tctx.update(match.groups)
        tctx["text"] = text
        actx = ActionContext(
            event=event,
            rule=cmd.rule,
            now=now,
            settings=state.settings,
            notifier=vnotifier,  # type: ignore[arg-type]  # duck-types Notifier.notify, see NotifierLike
            http=state.ntfy_http,
            rule_writer=state.rules,
            pool=state.pool,
            db_slot=lambda: db_slot(self._app),
            services=state.services,
        )
        status: Literal["ok", "error"] = "error"
        error: str | None = "unexpected error"  # what stays recorded if an exception escapes
        answer: Answer | None = None
        try:
            first_error = None
            for call in cmd.then:
                entry = await execute_action(self._registry, call, tctx, actx)
                result["actions"].append(entry)
                if entry["status"] == "error" and first_error is None:
                    first_error = f"{call.name}: {entry['error']}"
            status = "error" if first_error else "ok"
            error = first_error
            answer = vnotifier.answer()
            if answer is None:
                body = (
                    "Hecho."
                    if status == "ok"
                    else (f"No he podido completar «{cmd.id}». Detalle en /api/v1/runs.")
                )
                answer = Answer(ANSWER_TITLE, body)
                try:
                    await vnotifier.notify(answer.title, answer.body)
                except Exception as exc:
                    log.warning("voice fallback answer not delivered: %s", exc)
        finally:  # never leave the run as "running"
            await self._write(
                lambda c: c.execute(
                    "UPDATE rule_runs SET status=?, error=?, result=? WHERE id=?",
                    (status, error, json.dumps(result, ensure_ascii=False), run_id),
                )
            )
        return VoiceResult(True, cmd.id, status, answer, (), run_id)

    async def _no_match(
        self, commands: CommandSet, n: Normalized, text: str, via: Via, event: Event, now_utc: dt.datetime
    ) -> VoiceResult:
        suggestions = await asyncio.to_thread(suggest, commands, n)
        answer = Answer(ANSWER_TITLE, _no_match_body(commands, suggestions))
        vnotifier = VoiceNotifier(self._app.state.notifier, rule="voice:", forward_to_ntfy=via == "event")
        try:
            await vnotifier.notify(answer.title, answer.body, "default", ["speech_balloon"])
        except Exception as exc:
            log.warning("voice no-match answer not delivered: %s", exc)
        result = {"voice": {"text": text, "via": via}, "suggestions": list(suggestions)}

        def record(conn):
            event_id = insert_rule_event(conn, event, now_utc)
            return insert_rule_run(
                conn, rule="voice:", event_id=event_id, status="no_match", ts=now_utc, result=result
            )

        run_id = await self._write(record)
        return VoiceResult(False, None, "no_match", answer, suggestions, run_id)

    async def handle_event(self, event: Event) -> None:
        """Bus path: invalid data is a warning, nothing recorded."""
        text = event.data.get("text")
        if not isinstance(text, str) or not text.strip():
            log.warning("voice.command event without a usable text ignored")
            return
        await self.dispatch(text, device_id=event.device_id, via="event", event=event)
