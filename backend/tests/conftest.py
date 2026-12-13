"""Shared fixtures: temp SQLite per test, injected clock, TestClient.

``paired_client`` is ``client`` with a device created through the real pairing flow (Bearer header set)."""

from __future__ import annotations

import datetime as dt

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.config import Settings
from app.main import create_app

DEFAULT_NOW = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)  # 08:00 Europe/Madrid
LOGIN = "owner@example.com"


class FakeClock:
    def __init__(self, now: dt.datetime = DEFAULT_NOW):
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now

    def advance(self, **kw) -> None:
        self.now += dt.timedelta(**kw)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def settings(tmp_path) -> Settings:
    return Settings(
        db_path=tmp_path / "assistant.db",
        rules_dir=tmp_path / "rules",
        search_db_path=tmp_path / "search.db",
        tailscale_logins=(LOGIN,),
        public_url="https://pi.tailnet.ts.net:8443",
        log_level="WARNING",
    )


@pytest.fixture
def app(settings, clock):
    return create_app(settings, clock=clock)


@pytest.fixture
def conn(app, settings):
    c = db.connect(settings.db_path)
    yield c
    c.close()


@pytest.fixture
def client(app):
    """TestClient that sends the Tailscale identity header by default."""
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        yield c


def pair_device(client: TestClient, conn, clock, name: str = "pixel-8") -> tuple[dict, str]:
    """Create a device through the real flow (CLI code, then POST /api/v1/auth/pair)."""
    code = auth.create_pairing_code(conn, name, clock())
    r = client.post("/api/v1/auth/pair", json={"code": code})
    assert r.status_code == 201, r.text
    body = r.json()
    return body["device"], body["token"]


def direct_headers(conn, clock, name: str = "direct") -> dict[str, str]:
    """Identity + Bearer headers for a device created straight in the DB (no app needed)."""
    code = auth.create_pairing_code(conn, name, clock())
    _, token = auth.redeem_pairing_code(conn, code, None, clock())
    return {"Tailscale-User-Login": LOGIN, "Authorization": f"Bearer {token}"}


@pytest.fixture
def paired_client(client, conn, clock):
    """``client`` itself, with the Authorization header of a freshly paired device
    (``.device`` and ``.token`` are attached). Override per request to test other tokens."""
    device, token = pair_device(client, conn, clock)
    client.headers["Authorization"] = f"Bearer {token}"
    client.device, client.token = device, token
    return client


@pytest.fixture(autouse=True)
def _close_agenda_runtime_apps():
    """Close the pools and httpx clients of apps built by ``tests.agenda_runtime.make_app``."""
    yield
    import sys

    runtime = sys.modules.get("tests.agenda_runtime")
    if runtime is not None:
        runtime.close_open_apps()
