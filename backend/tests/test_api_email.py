"""GET /api/v1/email/status and GET /api/v1/inbox (specs/email-triage/prd3.md section 5)."""

from __future__ import annotations

import dataclasses
import time

from fastapi.testclient import TestClient

from app import db
from app.mail.service import EmailTimings
from app.main import create_app
from tests.conftest import LOGIN, pair_device
from tests.fake_imap import FakeImapServer, fake_connect

PASSWORD = "hunter2-distinctive"
ACCOUNTS = f"""\
accounts:
  - name: personal
    provider: gmail
    host: imap.gmail.com
    port: 993
    user: yo@gmail.com
    password: "{PASSWORD}"
"""


def add(conn, n, *, level="normal", account="personal", labels="[]"):
    conn.execute(
        "INSERT INTO emails(account, uidvalidity, uid, from_addr, from_name, subject, level, reason, "
        "received_at, ingested_at, labels) VALUES (?, 1, ?, 'a@x.example', 'A', ?, ?, 'default', "
        "'2026-12-09T06:00:00Z', '2026-12-09T06:01:00Z', ?)",
        (account, n, f"s{n}", level, labels),
    )


def test_inbox_requires_a_token(client):
    assert client.get("/api/v1/inbox").status_code == 401
    assert client.get("/api/v1/email/status").status_code == 401


def test_status_when_disabled(paired_client):
    r = paired_client.get("/api/v1/email/status")
    assert r.status_code == 200 and r.json() == {"enabled": False, "accounts": []}


def test_status_without_an_email_service_is_disabled_not_a_500(paired_client):
    paired_client.app.state.services.pop("email", None)
    r = paired_client.get("/api/v1/email/status")
    assert r.status_code == 200 and r.json() == {"enabled": False, "accounts": []}


def test_status_shows_no_secret(settings, clock, tmp_path):
    server = FakeImapServer()
    server.auth_error = True
    server.echo_password = True
    path = tmp_path / "accounts.yml"
    path.write_text(ACCOUNTS, encoding="utf-8")
    s = dataclasses.replace(settings, email_accounts_path=path)
    app = create_app(s, clock=clock, imap_connect=fake_connect(server))
    app.state.email_timings = EmailTimings(backoff_initial_s=0.01, backoff_max_s=0.05)
    conn = db.connect(s.db_path)
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        _, token = pair_device(c, conn, clock)
        c.headers["Authorization"] = f"Bearer {token}"
        end = time.monotonic() + 3
        while True:
            body = c.get("/api/v1/email/status").json()
            if body["accounts"][0]["state"] == "error" and body["accounts"][0]["last_error"]:
                break
            assert time.monotonic() < end, body
            time.sleep(0.01)
        text = c.get("/api/v1/email/status").text
    conn.close()
    assert body["enabled"] is True
    (acc,) = body["accounts"]
    assert set(acc) == {"name", "provider", "user", "state", "last_error", "last_connected_at", "last_uid"}
    assert (acc["name"], acc["provider"], acc["user"]) == ("personal", "gmail", "yo@gmail.com")
    assert "***" in acc["last_error"]
    assert PASSWORD not in text and "imap.gmail.com" not in text and "993" not in text


def test_inbox_level_filter_account_and_shape(paired_client, conn):
    add(conn, 1, level="vip", labels='["Newsletters"]')
    add(conn, 2, level="noise")
    add(conn, 3, level="noise", account="work")
    add(conn, 4, level="normal")
    body = paired_client.get("/api/v1/inbox", params={"level": "noise"}).json()
    assert [e["id"] for e in body["emails"]] == [3, 2] and body["next_before_id"] is None
    assert [e["id"] for e in paired_client.get("/api/v1/inbox?account=work").json()["emails"]] == [3]
    assert paired_client.get("/api/v1/inbox?account=nope").json() == {"emails": [], "next_before_id": None}
    item = paired_client.get("/api/v1/inbox?level=vip").json()["emails"][0]
    assert item == {
        "id": 1,
        "account": "personal",
        "from_addr": "a@x.example",
        "from_name": "A",
        "subject": "s1",
        "level": "vip",
        "reason": "default",
        "received_at": "2026-12-09T06:00:00Z",
        "labels": ["Newsletters"],
        "folder": None,
        "archived_at": None,
        "digest_at": None,
        "digested_at": None,
    }


def test_inbox_validation(paired_client):
    for q in ("level=spam", "limit=0", "limit=201", "before_id=99999999999999999999"):
        r = paired_client.get(f"/api/v1/inbox?{q}")
        assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR", q


def test_inbox_keyset_pagination(paired_client, conn):
    for n in range(1, 121):
        add(conn, n)
    seen, before, sizes = [], None, []
    while True:
        params = {"limit": 50} | ({"before_id": before} if before else {})
        body = paired_client.get("/api/v1/inbox", params=params).json()
        sizes.append(len(body["emails"]))
        seen += [e["id"] for e in body["emails"]]
        before = body["next_before_id"]
        if before is None:
            break
    assert sizes == [50, 50, 20]
    assert seen == list(range(120, 0, -1))
