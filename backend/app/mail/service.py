"""``EmailService``: one watcher and one mailbox client per account (specs/email-triage/prd2.md section 8)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager as AsyncContextManager
from dataclasses import dataclass
from datetime import datetime

from app.bus import EventBus
from app.changes import Touch, no_touch
from app.mail import imap
from app.mail.accounts import EmailAccount
from app.mail.connector import AccountStatus, AccountWatcher
from app.mail.imap import ImapConnect
from app.mail.mailbox import MailboxClient
from app.notifier import Notifier

log = logging.getLogger(__name__)


@dataclass
class EmailTimings:
    """Seconds. ``app.state.email_timings``; tests shrink them like ``WsTimings``."""

    idle_refresh_s: float = 300
    backoff_initial_s: float = 5
    backoff_max_s: float = 300
    auth_retry_s: float = 1800
    alert_after_s: float = 900
    mailbox_idle_close_s: float = 300
    publish_retry_s: float = 1
    publish_retry_max: int = 30


class EmailService:
    def __init__(
        self,
        accounts: tuple[EmailAccount, ...],
        *,
        pool,
        db_slot: Callable[[], AsyncContextManager[None]],
        bus: EventBus,
        notifier: Notifier,
        clock: Callable[[], datetime],
        timings: EmailTimings,
        connect: ImapConnect = imap.connect,
        touch: Touch = no_touch,
    ):
        self.enabled = bool(accounts)
        self._accounts = {a.name: a for a in accounts}
        self._statuses = [AccountStatus(a.name, a.provider, a.user, "disabled") for a in accounts]
        self._mailboxes = {a.name: MailboxClient(a, connect, timings) for a in accounts}
        self._watchers = [
            AccountWatcher(
                a,
                st,
                pool=pool,
                db_slot=db_slot,
                bus=bus,
                notifier=notifier,
                clock=clock,
                timings=timings,
                connect=connect,
                touch=touch,
            )
            for a, st in zip(accounts, self._statuses, strict=True)
        ]

    def account(self, name: str) -> EmailAccount | None:
        return self._accounts.get(name)

    def mailbox(self, name: str) -> MailboxClient | None:
        return self._mailboxes.get(name)

    def statuses(self) -> list[AccountStatus]:
        return list(self._statuses)

    async def start(self) -> None:
        """One watcher task per account; returns at once (login happens in the tasks)."""
        for w in self._watchers:
            w.start()

    async def stop(self) -> None:
        await asyncio.gather(*(w.stop() for w in self._watchers))  # a dead link costs one wait, not N
        for m in self._mailboxes.values():
            await m.close()
