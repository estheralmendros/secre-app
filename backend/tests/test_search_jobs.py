"""plugin.py: the three jobs and their registration (prd3 section 6)."""

from __future__ import annotations

import asyncio
import logging
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.rules.registry import JobContext, Registry, default_registry
from app.search import plugin
from app.search.config import DEFAULT_NIGHT_CRON


def ctx(services, now="NOW", db_slot=None):
    return JobContext(
        now=now,
        settings=MagicMock(),
        pool="MAINPOOL",
        bus=None,
        notifier=MagicMock(),
        http=MagicMock(),
        db_slot=db_slot,
        services=services,
    )


def fake_service(enabled=True, result=None):
    return MagicMock(
        enabled=enabled,
        reconcile=AsyncMock(return_value=result or {}),
        drain=AsyncMock(return_value=None),
        night=AsyncMock(return_value=None),
        refresh_watcher=AsyncMock(),
    )


def test_default_registry_has_the_reconcile_and_queue_jobs():
    jobs = default_registry().jobs
    assert jobs["search:reconcile"].every_s == 300 and jobs["search:reconcile"].cron is None
    assert jobs["search:queue"].every_s == 60
    assert "search:night" not in jobs  # added by create_app with the configured cron


def test_register_night_job_uses_the_cron_and_never_catches_up():
    reg = Registry()
    plugin.register_night_job(reg, "15 3 * * *")
    spec = reg.jobs["search:night"]
    assert spec.cron == "15 3 * * *" and spec.catch_up is False and spec.every_s is None


def test_register_night_job_is_skipped_when_already_registered():
    reg = Registry()
    plugin.register_night_job(reg, "15 3 * * *")
    plugin.register_night_job(reg, DEFAULT_NIGHT_CRON)  # must not raise nor replace
    assert reg.jobs["search:night"].cron == "15 3 * * *"


@pytest.mark.parametrize("job", [plugin.reconcile_job, plugin.queue_job, plugin.night_job])
def test_every_job_returns_without_services(job):
    asyncio.run(job(ctx({})))


@pytest.mark.parametrize("job", [plugin.reconcile_job, plugin.queue_job, plugin.night_job])
def test_every_job_skips_a_disabled_service(job):
    svc = fake_service(enabled=False)
    asyncio.run(job(ctx({"search": svc})))
    for name in ("reconcile", "drain", "night", "refresh_watcher"):
        getattr(svc, name).assert_not_awaited()


def test_reconcile_job_delegates_and_refreshes_the_watcher():
    slot = object()
    svc = fake_service(
        result={"email": {"upserted": 0, "deleted": 0}, "event": {"upserted": 0, "deleted": 0}}
    )
    asyncio.run(plugin.reconcile_job(ctx({"search": svc}, db_slot=slot)))
    svc.reconcile.assert_awaited_once_with("MAINPOOL", slot, "NOW")
    svc.refresh_watcher.assert_awaited_once()


def test_reconcile_job_logs_info_only_when_something_changed(caplog):
    changed = {"email": {"upserted": 1, "deleted": 0}, "event": {"upserted": 0, "deleted": 0}}
    quiet = {"email": {"upserted": 0, "deleted": 0}, "event": {"upserted": 0, "deleted": 0}}
    with caplog.at_level(logging.DEBUG, logger="app.search.plugin"):
        asyncio.run(plugin.reconcile_job(ctx({"search": fake_service(result=changed)})))
        info = [r for r in caplog.records if r.levelno == logging.INFO]
        assert len(info) == 1 and "search reconcile done" in info[0].getMessage()
        caplog.clear()
        asyncio.run(plugin.reconcile_job(ctx({"search": fake_service(result=quiet)})))
        assert [r.levelno for r in caplog.records] == [logging.DEBUG]


def test_queue_and_night_jobs_delegate():
    svc = fake_service()
    asyncio.run(plugin.queue_job(ctx({"search": svc})))
    svc.drain.assert_awaited_once_with("NOW")
    asyncio.run(plugin.night_job(ctx({"search": svc})))
    svc.night.assert_awaited_once_with("NOW")
