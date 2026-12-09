"""Helpers for runner / action / loader tests: an app with rule files on disk and rows read back."""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import json

from app.bus import Event
from app.main import create_app
from tests.rules_helpers import registry_with_actions

EVENT_TS = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)


def ev(type_="email.received", **data) -> Event:
    return Event(type=type_, ts=EVENT_TS, device_id=None, data=data)


def rule_text(rid, then='- test.record: {x: "{{ subject }}"}', when="email.received", extra="", if_=""):
    text = f"id: {rid}\n{extra}when: {when}\n"
    if if_:
        text += f"if: {if_}\n"
    return text + f"then:\n  {then}\n"


def build_app(settings, clock, files, registry=None, hosts=()):
    """create_app (no lifespan) with the given rule files loaded in ``app.state.rules``."""
    settings = dataclasses.replace(settings, webhook_hosts=tuple(hosts))
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (settings.rules_dir / f"{name}.yml").write_text(text, encoding="utf-8")
    app = create_app(settings, clock, registry or registry_with_actions())
    app.state.rules.reload()
    return app


def handle(app, event) -> None:
    asyncio.run(app.state.runner.handle_event(event))


def runs(conn, rule=None) -> list[dict]:
    sql = "SELECT * FROM rule_runs" + (" WHERE rule=?" if rule else "") + " ORDER BY id"
    out = []
    for row in conn.execute(sql, (rule,) if rule else ()):
        d = dict(row)
        d["result"] = json.loads(d["result"]) if d["result"] else None
        out.append(d)
    return out
