"""ntfy client, WebSocket hub and the Notifier combining both (shared by the notify action and alerts)."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import datetime as dt
import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx

from app.timeutil import iso_utc

if TYPE_CHECKING:  # context.config imports PRIORITIES from here
    from app.context.service import ModePolicy

log = logging.getLogger(__name__)

NTFY_TIMEOUT = 10.0
MAX_SOCKETS = 10
SEND_TIMEOUT = 5.0
WS_OVER_CAP = 1013
WS_SEND_FAILED = 1011

PRIORITIES = {"min": 1, "low": 2, "default": 3, "high": 4, "max": 5, "urgent": 5}


@dataclass(frozen=True)
class NotifyRecord:
    title: str
    priority: str
    suppressed: bool
    mode: str | None


_records: contextvars.ContextVar[list[NotifyRecord] | None] = contextvars.ContextVar(
    "notify_records", default=None
)


@contextlib.contextmanager
def record_notifications() -> Iterator[list[NotifyRecord]]:
    """Collect a ``NotifyRecord`` per ``Notifier.notify`` call made (in this task) inside the block."""
    records: list[NotifyRecord] = []
    token = _records.set(records)
    try:
        yield records
    finally:
        _records.reset(token)


class NotifyError(Exception):
    """ntfy publishing failed; the message is a short English reason (never contains the token)."""


class NtfyClient:
    def __init__(self, base_url: str, token: str, default_topic: str, http: httpx.AsyncClient):
        self._url = base_url.rstrip("/")
        self._token = token
        self._topic = default_topic
        self._http = http

    async def publish(
        self,
        title: str,
        body: str,
        priority: str = "default",
        tags: Sequence[str] = (),
        topic: str | None = None,
    ) -> str:
        """Publish through ntfy's JSON API and return the message id."""
        if priority not in PRIORITIES:
            raise ValueError(f"unknown priority {priority!r}")
        payload = {
            "topic": topic or self._topic,
            "title": title,
            "message": body,
            "priority": PRIORITIES[priority],
            "tags": list(tags),
        }
        headers = {"Authorization": f"Bearer {self._token}"} if self._token else {}
        try:
            resp = await self._http.post(self._url, json=payload, headers=headers, timeout=NTFY_TIMEOUT)
        except httpx.HTTPError as e:
            raise NotifyError(f"ntfy request failed: {type(e).__name__}") from None
        if not resp.is_success:
            raise NotifyError(f"ntfy answered HTTP {resp.status_code}")
        try:
            return str(resp.json()["id"])
        except (ValueError, KeyError, TypeError):
            raise NotifyError("ntfy answered without a message id") from None


class WsHub:
    """Open WebSockets. A socket counts against the cap from the moment it is added, authenticated or not
    (``device_id=None`` while it waits for its auth message)."""

    def __init__(self, max_sockets: int = MAX_SOCKETS):
        self.max_sockets = max_sockets
        self._sockets: dict[Any, int | None] = {}  # ws -> device id (None until authenticated)
        self._close_codes: dict[Any, int] = {}
        self._tasks: set[asyncio.Task] = set()  # strong references to fire-and-forget close tasks
        self._loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop | None) -> None:
        self._loop = loop

    def __len__(self) -> int:
        return len(self._sockets)

    def add(self, device_id: int | None, ws: Any) -> bool:
        """Register ``ws`` (or set its device id once authenticated). False when over the cap."""
        if ws not in self._sockets and len(self._sockets) >= self.max_sockets:
            return False
        self._sockets[ws] = device_id
        return True

    def remove(self, ws: Any) -> None:
        self._sockets.pop(ws, None)

    def pop_close_code(self, ws: Any) -> int | None:
        """The code the hub closed ``ws`` with (close_device), if any."""
        return self._close_codes.pop(ws, None)

    async def _send(self, ws: Any, message: dict) -> None:
        try:
            await asyncio.wait_for(ws.send_json(message), SEND_TIMEOUT)
        except Exception:
            log.info("dropping a WebSocket that failed to receive a broadcast")
            if ws in self._sockets:
                self._close_codes.setdefault(ws, WS_SEND_FAILED)  # ws.py _serve ends with it
            self.remove(ws)
            # Close it, else the client stays connected (and pinged) but never hears again.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(ws.close(WS_SEND_FAILED), SEND_TIMEOUT)

    async def broadcast(self, message: dict) -> None:
        targets = [ws for ws, device_id in self._sockets.items() if device_id is not None]
        await asyncio.gather(*(self._send(ws, message) for ws in targets))

    async def close_device(self, device_id: int, code: int) -> None:
        for ws in [w for w, d in self._sockets.items() if d == device_id]:
            if ws not in self._sockets:  # left the hub during an earlier await: its code would leak
                continue
            self._close_codes[ws] = code
            with contextlib.suppress(Exception):
                await ws.close(code)

    def close_device_threadsafe(self, device_id: int, code: int) -> None:
        """Close a device's sockets from a worker thread (sync endpoints); no-op without a running loop."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        coro = self.close_device(device_id, code)
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            task = loop.create_task(coro)
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
            return
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        with contextlib.suppress(Exception):
            future.result(timeout=SEND_TIMEOUT)


class Notifier:
    def __init__(
        self,
        ntfy: NtfyClient,
        hub: WsHub,
        clock: Callable[[], dt.datetime],
        mode_policy: Callable[[dt.datetime], ModePolicy | None] | None = None,
    ):
        self.ntfy = ntfy
        self.hub = hub
        self._clock = clock
        self.mode_policy = mode_policy

    @property
    def clock(self) -> Callable[[], dt.datetime]:
        return self._clock

    def _active_policy(self) -> ModePolicy | None:
        if self.mode_policy is None:
            return None
        try:
            return self.mode_policy(self._clock())
        except Exception:
            log.exception("mode policy failed; notifying as if there were no mode")
            return None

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
        """ntfy publish + WebSocket broadcast. The broadcast happens even when ntfy fails; the
        NotifyError is then re-raised so the caller can record it. In a mode whose minimum priority is
        above ``priority`` (unless ``bypass_mode``) ntfy is skipped, the broadcast is marked suppressed
        and ``""`` is returned."""
        policy = None if bypass_mode else self._active_policy()
        suppressed = (
            policy is not None
            and priority in PRIORITIES  # an unknown one is left for ntfy.publish to reject
            and PRIORITIES[priority] < PRIORITIES[policy.min_priority]
        )
        mode = policy.mode if suppressed and policy is not None else None
        collector = _records.get()
        if collector is not None:
            collector.append(NotifyRecord(title, priority, suppressed, mode))
        error: NotifyError | None = None
        message_id = ""
        if not suppressed:
            try:
                message_id = await self.ntfy.publish(title, body, priority, tags, topic)
            except NotifyError as e:
                error = e
        message = {
            "type": "notification",
            "ts": iso_utc(self._clock()),
            "rule": rule,
            "title": title,
            "body": body,
            "priority": priority,
            "tags": list(tags),
            "suppressed": suppressed,
        }
        if suppressed:
            message["mode"] = mode
        await self.hub.broadcast(message)
        if error is not None:
            raise error
        return message_id

    async def alert(self, title: str, body: str) -> None:
        """System alert (e.g. backup failure): high priority; a failure is logged and swallowed."""
        try:
            await self.notify(title, body, priority="high", tags=["warning"], rule=None, bypass_mode=True)
        except Exception as e:
            log.error("could not send system alert %r: %s", title, e)
