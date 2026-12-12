"""EmailService wiring through create_app (specs/email-triage/prd2.md section 8)."""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time

from fastapi.testclient import TestClient

from app.mail.service import EmailService, EmailTimings
from app.main import create_app
from tests.conftest import LOGIN
from tests.fake_imap import FakeImapServer, fake_connect

ACCOUNTS = """\
accounts:
  - name: personal
    provider: gmail
    host: imap.gmail.com
    user: yo@gmail.com
    password: "pw-personal"
  - name: work
    provider: imap
    host: imap.work.example
    user: yo@work.example
    password: "pw-work"
"""


def build(settings, clock, tmp_path, server, *, accounts=ACCOUNTS, **timing_kw):
    path = tmp_path / "accounts.yml"
    path.write_text(accounts, encoding="utf-8")
    s = dataclasses.replace(settings, email_accounts_path=path)
    app = create_app(s, clock=clock, imap_connect=fake_connect(server, command_timeout_s=0.2))
    app.state.email_timings = EmailTimings(
        idle_refresh_s=0.2, backoff_initial_s=0.01, backoff_max_s=0.05, **timing_kw
    )
    return app


def wait(pred, timeout=3.0):
    end = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < end, "condition not reached in time"
        time.sleep(0.01)


def test_default_timings():
    t = EmailTimings()
    assert (t.idle_refresh_s, t.backoff_initial_s, t.backoff_max_s, t.auth_retry_s) == (300, 5, 300, 1800)
    assert (t.alert_after_s, t.mailbox_idle_close_s, t.publish_retry_s, t.publish_retry_max) == (
        900,
        300,
        1,
        30,
    )


def test_create_app_sets_the_default_timings(app):
    assert app.state.email_timings == EmailTimings()


def test_one_watcher_per_account_starts_and_stops_with_the_app(settings, clock, tmp_path):
    server = FakeImapServer()
    app = build(settings, clock, tmp_path, server)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        service = app.state.services["email"]
        assert isinstance(service, EmailService) and service.enabled
        assert [s.name for s in service.statuses()] == ["personal", "work"]
        assert service.account("work").provider == "imap" and service.account("nope") is None
        assert service.mailbox("personal") is not None and service.mailbox("nope") is None
        wait(lambda: all(s.state == "connected" for s in service.statuses()))
        assert len(server.open_sessions) == 2
    assert not server.open_sessions
    assert all(s.state == "disabled" for s in service.statuses())
    assert all(w._task is None for w in service._watchers)  # no email-watcher-* task left behind
    assert all(m._timer is None and not m._background for m in service._mailboxes.values())


def test_start_and_stop_leave_no_pending_tasks(settings, clock, tmp_path):
    server = FakeImapServer()
    app = build(settings, clock, tmp_path, server)

    # Built through the real lifespan, then stopped again on a fresh loop: stop() must leave nothing
    # (no email-watcher-* task, no mailbox timer or background logout) behind.
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        service = app.state.services["email"]
        wait(lambda: all(s.state == "connected" for s in service.statuses()))

    async def after():
        await service.stop()
        names = [t.get_name() for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert names == []

    asyncio.run(after())


def test_stop_stops_the_watchers_concurrently(settings, clock, tmp_path):
    server = FakeImapServer()
    app = build(settings, clock, tmp_path, server)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        service = app.state.services["email"]
        wait(lambda: all(s.state == "connected" for s in service.statuses()))
    real = [w.stop for w in service._watchers]

    def slow(real_stop):
        async def stop():
            await asyncio.sleep(0.3)
            await real_stop()

        return stop

    for w, r in zip(service._watchers, real, strict=True):
        w.stop = slow(r)

    async def timed():
        loop = asyncio.get_running_loop()
        started = loop.time()
        await service.stop()
        return loop.time() - started

    assert asyncio.run(timed()) < 0.55  # two watchers x 0.3 s would be 0.6 s one after another


def test_stop_is_idempotent(settings, clock, tmp_path):
    server = FakeImapServer()
    app = build(settings, clock, tmp_path, server)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        service = app.state.services["email"]
        wait(lambda: all(s.state == "connected" for s in service.statuses()))
    asyncio.run(service.stop())


def test_an_unreachable_account_does_not_block_startup_or_health(settings, clock, tmp_path):
    server = FakeImapServer()
    server.connect_error = OSError("network unreachable")
    app = build(settings, clock, tmp_path, server)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}) as client:
        r = client.get("/api/health")
        assert r.status_code == 200
        service = app.state.services["email"]
        wait(lambda: all(s.state == "error" for s in service.statuses()))
        assert client.get("/api/health").status_code == 200
        server.connect_error = None
        wait(lambda: all(s.state == "connected" for s in service.statuses()))


def test_without_an_accounts_file_the_service_is_disabled_and_the_app_works(settings, clock, caplog):
    caplog.set_level(logging.INFO)
    app = create_app(settings, clock=clock)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}) as client:
        service = app.state.services["email"]
        assert service.enabled is False and service.statuses() == []
        assert client.get("/api/health").status_code == 200
    assert [r.getMessage() for r in caplog.records].count("email disabled") == 1


def test_a_second_lifespan_cycle_builds_a_fresh_service(settings, clock, tmp_path):
    server = FakeImapServer()
    app = build(settings, clock, tmp_path, server)
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        first = app.state.services["email"]
        wait(lambda: all(s.state == "connected" for s in first.statuses()))
    with TestClient(app, headers={"Tailscale-User-Login": LOGIN}):
        second = app.state.services["email"]
        assert second is not first
        wait(lambda: all(s.state == "connected" for s in second.statuses()))
    assert not server.open_sessions
