from app import auth
from tests.conftest import pair_device


def test_list_devices_newest_first_with_current_flag(paired_client, conn, clock):
    clock.advance(minutes=1)
    pair_device(paired_client, conn, clock, "tablet")
    r = paired_client.get("/api/v1/devices")
    assert r.status_code == 200
    devices = r.json()["devices"]
    assert [d["name"] for d in devices] == ["tablet", "pixel-8"]
    assert [d["current"] for d in devices] == [False, True]
    assert set(devices[0]) == {"id", "name", "created_at", "last_seen", "revoked_at", "current"}
    assert devices[0]["revoked_at"] is None


def test_list_devices_includes_revoked(paired_client, conn, clock):
    _, _ = pair_device(paired_client, conn, clock, "old")
    auth.revoke_device(conn, 2, clock())
    devices = paired_client.get("/api/v1/devices").json()["devices"]
    assert devices[0]["name"] == "old"
    assert devices[0]["revoked_at"] == "2026-12-09T07:00:00Z"


def test_delete_revokes_and_other_devices_keep_working(paired_client, conn, clock):
    other, other_token = pair_device(paired_client, conn, clock, "tablet")
    r = paired_client.delete(f"/api/v1/devices/{other['id']}")
    assert r.status_code == 204 and r.content == b""
    r = paired_client.get("/api/v1/devices", headers={"Authorization": f"Bearer {other_token}"})
    assert r.status_code == 401
    assert paired_client.get("/api/v1/devices").status_code == 200


def test_delete_is_idempotent_and_unknown_is_404(paired_client, conn, clock):
    other, _ = pair_device(paired_client, conn, clock, "tablet")
    assert paired_client.delete(f"/api/v1/devices/{other['id']}").status_code == 204
    assert paired_client.delete(f"/api/v1/devices/{other['id']}").status_code == 204
    r = paired_client.delete("/api/v1/devices/999")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "NOT_FOUND"


def test_delete_self_revokes_own_token(paired_client):
    assert paired_client.delete(f"/api/v1/devices/{paired_client.device['id']}").status_code == 204
    assert paired_client.get("/api/v1/devices").status_code == 401


def test_delete_huge_or_bad_id_is_422_not_500(paired_client):
    assert paired_client.delete(f"/api/v1/devices/{10**30}").status_code == 422
    assert paired_client.delete("/api/v1/devices/abc").status_code == 422
    assert paired_client.delete("/api/v1/devices/0").status_code == 404


def test_delete_drops_rate_limit_bucket_and_closes_sockets(paired_client, app, conn, clock):
    other, _ = pair_device(paired_client, conn, clock, "tablet")
    closed = []
    app.state.ws_hub.close_device_threadsafe = lambda device_id, code: closed.append((device_id, code))
    dropped = []
    app.state.rate_limiter.drop = dropped.append
    assert paired_client.delete(f"/api/v1/devices/{other['id']}").status_code == 204
    assert closed == [(other["id"], auth.WS_REVOKED)]
    assert dropped == [other["id"]]
