"""Device tokens, pairing codes, pairing lockout, per-device rate limiter and revocation.

Domain logic: raises domain errors and never imports ``app.api`` (the API layer maps them to responses)."""

from __future__ import annotations

import datetime as dt
import hashlib
import logging
import secrets
import sqlite3
import threading
from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app import db
from app.timeutil import iso_utc

if TYPE_CHECKING:
    from app.notifier import WsHub

log = logging.getLogger(__name__)

TOKEN_PREFIX = "ast_"
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford base32: no I, L, O, U
CODE_LENGTH = 8
CODE_TTL = dt.timedelta(minutes=5)
NAME_MAX = 64
PAIR_MAX_FAILURES = 5
PAIR_WINDOW = dt.timedelta(minutes=15)
PAIR_LOCK = dt.timedelta(minutes=15)
LAST_SEEN_INTERVAL = dt.timedelta(seconds=60)
WS_REVOKED = 4403


class DeviceNameTaken(Exception):
    """An active device already has that name."""


class PairingCodeInvalid(Exception):
    """Unknown, used, invalidated or expired pairing code."""


class UnknownDevice(Exception):
    """No device row has that id."""


class InvalidDeviceName(ValueError):
    """Device name outside 1-64 characters."""


class PairLocked(Exception):
    def __init__(self, retry_after: float):
        super().__init__("pairing locked")
        self.retry_after = retry_after


@dataclass(frozen=True)
class Device:
    id: int
    name: str
    created_at: str
    last_seen: str | None = None
    revoked_at: str | None = None

    def pairing_json(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "created_at": self.created_at}


_DEVICE_COLS = "id, name, created_at, last_seen, revoked_at"


def _device(row: sqlite3.Row | tuple) -> Device:
    return Device(*row)


# --- tokens -----------------------------------------------------------------------------------------


def generate_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def lookup_token(conn: sqlite3.Connection, token: str) -> Device | None:
    """The active (not revoked) device owning ``token``."""
    row = conn.execute(
        f"SELECT {_DEVICE_COLS} FROM devices WHERE token_hash=? AND revoked_at IS NULL",
        (hash_token(token),),
    ).fetchone()
    return _device(row) if row else None


def device_is_active(conn: sqlite3.Connection, device_id: int) -> bool:
    return (
        conn.execute("SELECT 1 FROM devices WHERE id=? AND revoked_at IS NULL", (device_id,)).fetchone()
        is not None
    )


def get_device(conn: sqlite3.Connection, device_id: int) -> Device | None:
    row = conn.execute(f"SELECT {_DEVICE_COLS} FROM devices WHERE id=?", (device_id,)).fetchone()
    return _device(row) if row else None


def touch_last_seen(conn: sqlite3.Connection, device_id: int, now: dt.datetime) -> None:
    conn.execute("UPDATE devices SET last_seen=? WHERE id=?", (iso_utc(now), device_id))


# --- pairing ----------------------------------------------------------------------------------------


def normalize_code(code: str) -> str:
    return code.upper().replace("-", "").replace(" ", "")


def hash_code(code: str) -> str:
    return hashlib.sha256(normalize_code(code).encode()).hexdigest()


def _clean_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= NAME_MAX:
        raise InvalidDeviceName(f"device name must have 1-{NAME_MAX} characters")
    return name


def _name_taken(conn: sqlite3.Connection, name: str) -> bool:
    return (
        conn.execute("SELECT 1 FROM devices WHERE name=? AND revoked_at IS NULL", (name,)).fetchone()
        is not None
    )


def create_pairing_code(conn: sqlite3.Connection, device_name: str, now: dt.datetime) -> str:
    """A new single-use code ``XXXX-XXXX`` valid for 5 minutes; only its hash is stored."""
    name = _clean_name(device_name)
    for _ in range(5):
        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        try:
            with db.transaction(conn):
                if _name_taken(conn, name):
                    raise DeviceNameTaken(name)
                conn.execute(
                    "INSERT INTO pairing_codes (code_hash, device_name, created_at, expires_at) "
                    "VALUES (?,?,?,?)",
                    (hash_code(raw), name, iso_utc(now), iso_utc(now + CODE_TTL)),
                )
        except sqlite3.IntegrityError:  # hash collision: vanishingly rare, try another code
            continue
        return f"{raw[:4]}-{raw[4:]}"
    raise RuntimeError("could not generate a unique pairing code")


def redeem_pairing_code(
    conn: sqlite3.Connection, code: str, device_name: str | None, now: dt.datetime
) -> tuple[Device, str]:
    """Consume ``code`` and create the device, all in one transaction.

    ``device_name`` wins over the name given when the code was created. A name clash raises
    DeviceNameTaken and rolls the whole transaction back, so the code stays redeemable."""
    name = _clean_name(device_name) if device_name is not None else None
    code_hash = hash_code(code)
    token = generate_token()
    stamp = iso_utc(now)
    with db.transaction(conn):
        cur = conn.execute(
            "UPDATE pairing_codes SET used_at=? WHERE code_hash=? AND used_at IS NULL "
            "AND invalidated_at IS NULL AND expires_at>?",
            (stamp, code_hash, stamp),
        )
        if cur.rowcount != 1:
            raise PairingCodeInvalid()
        row = conn.execute(
            "SELECT id, device_name FROM pairing_codes WHERE code_hash=?", (code_hash,)
        ).fetchone()
        code_id = row[0]
        name = name or row[1]
        if _name_taken(conn, name):
            raise DeviceNameTaken(name)
        try:
            cur = conn.execute(
                "INSERT INTO devices (name, token_hash, created_at) VALUES (?,?,?)",
                (name, hash_token(token), stamp),
            )
        except sqlite3.IntegrityError as e:  # ux_devices_active_name backstop (concurrent redemption)
            raise DeviceNameTaken(name) from e
        device_id = cur.lastrowid
        conn.execute("UPDATE pairing_codes SET device_id=? WHERE id=?", (device_id, code_id))
    return Device(id=device_id, name=name, created_at=stamp), token


def invalidate_pairing_codes(conn: sqlite3.Connection, now: dt.datetime) -> int:
    """Invalidate every outstanding (unused, not yet invalidated) code. Returns how many."""
    with db.transaction(conn):
        cur = conn.execute(
            "UPDATE pairing_codes SET invalidated_at=? WHERE used_at IS NULL AND invalidated_at IS NULL",
            (iso_utc(now),),
        )
    return cur.rowcount


class PairLockout:
    """In-memory failed-attempt counter for the pair endpoint (injected clock via the ``now`` arguments).

    ``PAIR_MAX_FAILURES`` failures within ``PAIR_WINDOW`` lock pairing for ``PAIR_LOCK``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: deque[dt.datetime] = deque()
        self._locked_until: dt.datetime | None = None

    def check(self, now: dt.datetime) -> None:
        """Raise PairLocked while locked."""
        with self._lock:
            if self._locked_until is not None:
                if now < self._locked_until:
                    raise PairLocked((self._locked_until - now).total_seconds())
                self._locked_until = None
                self._failures.clear()

    def record_failure(self, now: dt.datetime) -> bool:
        """Count a 400 PAIR_CODE_INVALID. Returns True when this failure triggers the lockout."""
        with self._lock:
            while self._failures and now - self._failures[0] >= PAIR_WINDOW:
                self._failures.popleft()
            self._failures.append(now)
            log.warning("pairing attempt with an invalid code (%d in the last 15 min)", len(self._failures))
            if len(self._failures) >= PAIR_MAX_FAILURES:
                self._locked_until = now + PAIR_LOCK
                log.warning("pairing locked for %d minutes", PAIR_LOCK.total_seconds() // 60)
                return True
            return False


# --- rate limiter -----------------------------------------------------------------------------------


class RateLimiter:
    """Token bucket per key (device id): ``burst`` capacity, refilled at ``per_minute``; in memory."""

    def __init__(self, per_minute: int, burst: int):
        self.rate = per_minute / 60.0  # tokens per second
        self.burst = float(burst)
        self._lock = threading.Lock()
        self._buckets: dict[Any, tuple[float, float]] = {}  # key -> (tokens, timestamp)

    def check(self, key: Any, now: dt.datetime) -> float:
        """Take one token. Returns 0.0 when allowed, else the seconds to wait for the next token."""
        t = now.timestamp()
        with self._lock:
            tokens, last = self._buckets.get(key, (self.burst, t))
            tokens = min(self.burst, tokens + max(0.0, t - last) * self.rate)
            if tokens >= 1.0:
                self._buckets[key] = (tokens - 1.0, t)
                return 0.0
            self._buckets[key] = (tokens, t)
            return (1.0 - tokens) / self.rate

    def drop(self, key: Any) -> None:
        with self._lock:
            self._buckets.pop(key, None)


# --- revocation -------------------------------------------------------------------------------------


def revoke_device(
    conn: sqlite3.Connection,
    device_id: int,
    now: dt.datetime,
    *,
    limiter: RateLimiter | None = None,
    hub: WsHub | None = None,
    missing_ok: bool = True,
) -> bool:
    """Set ``revoked_at`` (the row stays for access_log). Returns False if unknown or already revoked.

    With ``missing_ok=False`` an unknown id raises UnknownDevice (checked inside the transaction).

    With ``limiter`` its bucket is dropped; with ``hub`` (a ``notifier.WsHub``) the device's open
    WebSockets are closed with 4403. The CLI has no hub: ws.py re-checks open sockets periodically."""
    with db.transaction(conn):
        cur = conn.execute(
            "UPDATE devices SET revoked_at=? WHERE id=? AND revoked_at IS NULL", (iso_utc(now), device_id)
        )
        if cur.rowcount != 1:
            known = conn.execute("SELECT 1 FROM devices WHERE id=?", (device_id,)).fetchone() is not None
            if not known and not missing_ok:
                raise UnknownDevice(device_id)
            return False
    if limiter is not None:
        limiter.drop(device_id)
    if hub is not None:
        hub.close_device_threadsafe(device_id, WS_REVOKED)
    return True
