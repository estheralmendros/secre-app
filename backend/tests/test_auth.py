"""app/auth.py: tokens, pairing codes, lockout, rate limiter, revocation (no HTTP)."""

import datetime as dt
import hashlib
import re
import sqlite3

import pytest

from app import auth

T0 = dt.datetime(2026, 12, 9, 7, 0, tzinfo=dt.UTC)


def _pair(conn, name="pixel-8", device_name=None, now=T0):
    code = auth.create_pairing_code(conn, name, now)
    return code, auth.redeem_pairing_code(conn, code, device_name, now)


# --- tokens -------------------------------------------------------------------------------------------


def test_generate_token_shape_and_uniqueness():
    t = auth.generate_token()
    assert re.fullmatch(r"ast_[A-Za-z0-9_-]{43}", t)
    assert auth.generate_token() != t


def test_hash_token_is_sha256_hex():
    assert auth.hash_token("ast_x") == hashlib.sha256(b"ast_x").hexdigest()


def test_only_hashes_are_stored(conn):
    code, (device, token) = _pair(conn)
    tokens = [r[0] for r in conn.execute("SELECT token_hash FROM devices")]
    codes = [r[0] for r in conn.execute("SELECT code_hash FROM pairing_codes")]
    assert tokens == [hashlib.sha256(token.encode()).hexdigest()]
    assert codes == [hashlib.sha256(code.replace("-", "").encode()).hexdigest()]
    assert token not in tokens and code not in codes


def test_lookup_token_finds_active_devices_only(conn):
    _, (device, token) = _pair(conn)
    assert auth.lookup_token(conn, token).id == device.id
    assert auth.lookup_token(conn, "ast_nope") is None
    auth.revoke_device(conn, device.id, T0)
    assert auth.lookup_token(conn, token) is None


# --- pairing codes ------------------------------------------------------------------------------------


def test_create_pairing_code_format_and_alphabet(conn):
    for _ in range(30):
        code = auth.create_pairing_code(conn, "n", T0)
        assert re.fullmatch(r"[0-9A-HJKMNP-TV-Z]{4}-[0-9A-HJKMNP-TV-Z]{4}", code)
        assert not set("ILOU") & set(code)


def test_code_expires_after_five_minutes(conn):
    code = auth.create_pairing_code(conn, "n", T0)
    exp = conn.execute("SELECT expires_at FROM pairing_codes").fetchone()[0]
    assert exp == "2026-12-09T07:05:00Z"
    with pytest.raises(auth.PairingCodeInvalid):
        auth.redeem_pairing_code(conn, code, None, T0 + dt.timedelta(minutes=5))


def test_code_is_normalised_on_redeem(conn):
    code = auth.create_pairing_code(conn, "n", T0)
    device, _ = auth.redeem_pairing_code(conn, " " + code.lower().replace("-", " ") + " ", None, T0)
    assert device.name == "n"


def test_code_works_once(conn):
    code, _ = _pair(conn)
    with pytest.raises(auth.PairingCodeInvalid):
        auth.redeem_pairing_code(conn, code, "other", T0)


def test_unknown_code_is_invalid(conn):
    with pytest.raises(auth.PairingCodeInvalid):
        auth.redeem_pairing_code(conn, "AAAA-AAAA", None, T0)


@pytest.mark.parametrize("name", ["", "   ", "x" * 65])
def test_device_name_rules_on_create(conn, name):
    with pytest.raises(auth.InvalidDeviceName):
        auth.create_pairing_code(conn, name, T0)


def test_device_name_64_chars_ok(conn):
    auth.create_pairing_code(conn, "x" * 64, T0)


def test_create_refuses_the_name_of_an_active_device(conn):
    _pair(conn, "pixel-8")
    with pytest.raises(auth.DeviceNameTaken):
        auth.create_pairing_code(conn, "pixel-8", T0)


def test_body_name_wins_over_cli_name(conn):
    _, (device, _) = _pair(conn, "from-cli", device_name="from-body")
    assert device.name == "from-body"
    assert _pair(conn, "x")[1][0].name == "x"


def test_invalid_body_name_does_not_consume_the_code(conn):
    code = auth.create_pairing_code(conn, "n", T0)
    with pytest.raises(auth.InvalidDeviceName):
        auth.redeem_pairing_code(conn, code, "x" * 65, T0)
    assert auth.redeem_pairing_code(conn, code, None, T0)[0].name == "n"


def test_name_clash_rolls_back_so_the_code_can_be_used_again(conn):
    _pair(conn, "pixel-8")
    code = auth.create_pairing_code(conn, "tablet", T0)
    with pytest.raises(auth.DeviceNameTaken):
        auth.redeem_pairing_code(conn, code, "pixel-8", T0)
    assert conn.execute("SELECT used_at FROM pairing_codes WHERE used_at IS NULL").fetchone() is not None
    assert conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1
    assert not conn.in_transaction
    device, _ = auth.redeem_pairing_code(conn, code, "tablet-2", T0 + dt.timedelta(minutes=1))
    assert device.name == "tablet-2"


def test_unique_index_violation_maps_to_name_taken_and_rolls_back(conn, monkeypatch):
    _pair(conn, "pixel-8")
    code = auth.create_pairing_code(conn, "tablet", T0)
    monkeypatch.setattr(auth, "_name_taken", lambda *a: False)  # as if a concurrent redemption won
    with pytest.raises(auth.DeviceNameTaken):
        auth.redeem_pairing_code(conn, code, "pixel-8", T0)
    assert conn.execute("SELECT COUNT(*) FROM pairing_codes WHERE used_at IS NULL").fetchone()[0] == 1
    assert not conn.in_transaction
    with pytest.raises(sqlite3.IntegrityError):  # the backstop really is the unique index
        conn.execute("INSERT INTO devices (name, token_hash, created_at) VALUES ('pixel-8','h','t')")


def test_a_revoked_device_frees_its_name(conn):
    _, (device, _) = _pair(conn, "pixel-8")
    auth.revoke_device(conn, device.id, T0)
    assert _pair(conn, "pixel-8")[1][0].id != device.id


def test_invalidate_pairing_codes(conn):
    live = auth.create_pairing_code(conn, "a", T0)
    used, _ = _pair(conn, "b")
    assert auth.invalidate_pairing_codes(conn, T0) == 1
    with pytest.raises(auth.PairingCodeInvalid):
        auth.redeem_pairing_code(conn, live, None, T0)
    assert used  # the used code is left alone
    assert (
        conn.execute("SELECT COUNT(*) FROM pairing_codes WHERE invalidated_at IS NOT NULL").fetchone()[0] == 1
    )


# --- lockout --------------------------------------------------------------------------------------------


def test_lockout_after_five_failures_for_fifteen_minutes(caplog):
    lock = auth.PairLockout()
    with caplog.at_level("WARNING", logger="app.auth"):
        results = [lock.record_failure(T0 + dt.timedelta(minutes=i)) for i in range(5)]
    assert results == [False] * 4 + [True]
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) >= 5
    t = T0 + dt.timedelta(minutes=4)
    with pytest.raises(auth.PairLocked) as e:
        lock.check(t + dt.timedelta(minutes=1))
    assert e.value.retry_after == pytest.approx(14 * 60)
    lock.check(t + dt.timedelta(minutes=15))  # lock over


def test_failures_outside_the_window_do_not_add_up():
    lock = auth.PairLockout()
    for i in range(10):
        assert lock.record_failure(T0 + dt.timedelta(minutes=16 * i)) is False
    lock.check(T0 + dt.timedelta(minutes=16 * 9))


# --- rate limiter -----------------------------------------------------------------------------------------


def test_bucket_allows_burst_then_limits_and_refills():
    rl = auth.RateLimiter(per_minute=60, burst=3)
    assert [rl.check(1, T0) for _ in range(3)] == [0.0] * 3
    wait = rl.check(1, T0)
    assert wait == pytest.approx(1.0)
    assert rl.check(1, T0 + dt.timedelta(seconds=0.5)) == pytest.approx(0.5)
    assert rl.check(1, T0 + dt.timedelta(seconds=2)) == 0.0  # refilled


def test_bucket_never_exceeds_burst():
    rl = auth.RateLimiter(60, 2)
    rl.check(1, T0)
    later = T0 + dt.timedelta(hours=1)
    assert [rl.check(1, later) for _ in range(3)] == [0.0, 0.0, pytest.approx(1.0)]


def test_buckets_are_per_device():
    rl = auth.RateLimiter(60, 1)
    assert rl.check(1, T0) == 0.0 and rl.check(1, T0) > 0
    assert rl.check(2, T0) == 0.0


# --- revocation --------------------------------------------------------------------------------------------


class FakeHub:
    def __init__(self):
        self.closed = []

    def close_device_threadsafe(self, device_id, code):
        self.closed.append((device_id, code))


def test_revoke_sets_revoked_at_drops_bucket_and_closes_sockets(conn):
    _, (device, _) = _pair(conn)
    rl, hub = auth.RateLimiter(60, 1), FakeHub()
    rl.check(device.id, T0)
    assert rl.check(device.id, T0) > 0
    assert auth.revoke_device(conn, device.id, T0, limiter=rl, hub=hub) is True
    assert conn.execute("SELECT revoked_at FROM devices").fetchone()[0] == "2026-12-09T07:00:00Z"
    assert hub.closed == [(device.id, 4403)]
    assert rl.check(device.id, T0) == 0.0  # bucket dropped: starts full again
    assert conn.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 1  # row kept


def test_revoke_unknown_or_already_revoked_returns_false(conn):
    _, (device, _) = _pair(conn)
    assert auth.revoke_device(conn, 999, T0) is False
    assert auth.revoke_device(conn, device.id, T0) is True
    assert auth.revoke_device(conn, device.id, T0 + dt.timedelta(hours=1), hub=FakeHub()) is False
    assert conn.execute("SELECT revoked_at FROM devices").fetchone()[0] == "2026-12-09T07:00:00Z"


def test_auth_does_not_import_the_api_layer():
    import ast
    import pathlib

    tree = ast.parse(pathlib.Path(auth.__file__).read_text(encoding="utf-8"))
    names = [
        n.module if isinstance(n, ast.ImportFrom) else a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.Import | ast.ImportFrom)
        for a in (n.names if isinstance(n, ast.Import) else [n])
    ]
    assert not [n for n in names if n and n.startswith("app.api")]


def test_pairing_code_name_check_runs_inside_the_transaction(conn, clock, monkeypatch):
    seen: list[bool] = []
    real = auth._name_taken

    def spy(c, name):
        seen.append(c.in_transaction)
        return real(c, name)

    monkeypatch.setattr(auth, "_name_taken", spy)
    auth.create_pairing_code(conn, "phone", clock())
    assert seen == [True]


def test_revoke_device_can_report_an_unknown_device_inside_its_transaction(conn, clock):
    with pytest.raises(auth.UnknownDevice):
        auth.revoke_device(conn, 999, clock(), missing_ok=False)
    assert auth.revoke_device(conn, 999, clock()) is False
    assert not conn.in_transaction
