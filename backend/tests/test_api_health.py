import sqlite3

from app import __version__
from app.api.deps import get_conn


def test_health_is_public_and_reports_state(client):
    r = client.get("/api/health", headers={"Tailscale-User-Login": ""})
    assert r.status_code == 200
    assert r.json() == {
        "status": "ok",
        "version": __version__,
        "db": True,
        "scheduler": True,
        "rules": {"loaded": 1, "invalid": 0},  # the seeded example rule
    }


def test_health_counts_invalid_rules_without_failing(app, settings):
    settings.rules_dir.mkdir(parents=True, exist_ok=True)
    (settings.rules_dir / "broken.yml").write_text("id: broken\nwhen: [\n", encoding="utf-8")
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="https://testserver") as c:
        r = c.get("/api/health")
    assert r.status_code == 200
    assert r.json()["rules"]["invalid"] == 1


def test_health_503_when_the_scheduler_is_not_running(app):
    from fastapi.testclient import TestClient

    r = TestClient(app, base_url="https://testserver").get("/api/health")  # no lifespan: not started
    assert r.status_code == 503
    assert r.json()["status"] == "error"
    assert r.json()["scheduler"] is False


def test_health_503_when_the_database_fails(app, client):
    class Broken:
        def execute(self, *a, **kw):
            raise sqlite3.OperationalError("disk I/O error")

    app.dependency_overrides[get_conn] = lambda: Broken()
    r = client.get("/api/health")
    assert r.status_code == 503
    body = r.json()
    assert body["status"] == "error"
    assert body["db"] is False
