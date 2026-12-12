import sqlite3

from fastapi.testclient import TestClient

from app import __version__
from tests.rules_helpers import EXAMPLE_IDS


def test_health_is_public_and_reports_state(client):
    r = client.get("/api/health", headers={"Tailscale-User-Login": ""})
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "version": __version__,
        "db": True,
        "scheduler": True,
        "rules": {"loaded": len(EXAMPLE_IDS), "invalid": 0},  # the seeded example rules
    }


def test_health_counts_invalid_rules_without_failing(app, settings):
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "broken.yml").write_text("id: broken\nwhen: [\n", encoding="utf-8")

    with TestClient(app, base_url="https://testserver") as c:
        r = c.get("/api/health")
    assert r.status_code == 200
    assert r.json()["rules"]["invalid"] == 1


def test_health_503_when_the_scheduler_is_not_running(app):
    r = TestClient(app, base_url="https://testserver").get("/api/health")  # no lifespan: not started
    assert r.status_code == 503
    assert r.json()["status"] == "error"
    assert r.json()["scheduler"] is False


def test_health_503_when_the_database_fails(app, client, monkeypatch):
    def broken():
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(app.state.pool, "connection", broken)
    r = client.get("/api/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "error"
    assert body["db"] is False


def test_health_503_when_the_pool_cannot_give_a_connection(app, client):
    app.state.pool.close()  # a real failure in the borrow, not an overridden dependency
    r = client.get("/api/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "error" and body["db"] is False
    assert set(body) == {"status", "version", "db", "scheduler", "rules"}
