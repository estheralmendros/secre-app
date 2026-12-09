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
        "scheduler": None,
        "rules": {"loaded": 0, "invalid": 0},
    }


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
