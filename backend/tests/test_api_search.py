"""api/search.py and the signed-link guard step (specs/local-search/prd4.md section 1 and 1.1)."""

from __future__ import annotations

import dataclasses
import json
import os
import random
import string

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.main import create_app
from app.search import config as search_config
from app.search import store
from app.search.links import FILE_LINK_TTL_S
from app.search.store import DocRow
from tests.conftest import LOGIN, pair_device
from tests.search_fixtures import make_pdf

PDF_NAME = "presupuesto-café.pdf"
LINK_MESSAGE = "El enlace del documento no es válido o ha caducado. Vuelve a buscar."


@pytest.fixture(autouse=True)
def _posix_paths(monkeypatch):
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)


class Env:
    """An app with one document folder, started (lifespan) and paired; seeds search.db directly."""

    def __init__(self, app, client, svc, folder, conn, clock):
        self.app, self.client, self.svc, self.folder, self.conn, self.clock = (
            app,
            client,
            svc,
            folder,
            conn,
            clock,
        )

    def add(self, row: DocRow) -> int:
        with self.svc.pool.connection() as c, db.transaction(c):
            return store.upsert_doc(c, row, self.clock())

    def add_doc(self, rel: str, title: str, content: str = "", **kw) -> int:
        meta_json = {"folder": "notas", "path": rel, "size": 10, "status": "ok", "truncated": False}
        return self.add(
            DocRow(
                "doc",
                f"notas/{rel}",
                title,
                content,
                rel,
                "2026-12-11T18:02:44Z",
                meta_json,
                root="notas",
                path=rel,
                size=10,
                **kw,
            )
        )

    def get(self, url, **kw):
        return self.client.get(url, **kw)


@pytest.fixture
def env(settings, tmp_path, clock, conn):
    folder = tmp_path / "docs"
    folder.mkdir()
    cfg = tmp_path / "search.yml"
    cfg.write_text(f"folders:\n  - name: notas\n    path: {folder.as_posix()}\n")
    app = create_app(dataclasses.replace(settings, search_config_path=cfg), clock=clock)
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        device, token = pair_device(c, conn, clock)
        c.headers["Authorization"] = f"Bearer {token}"
        c.device = device
        svc = app.state.services["search"]
        assert svc.enabled
        yield Env(app, c, svc, folder, conn, clock)


def seed_three(env):
    (env.folder / "caldera.md").write_text("x")
    env.add_doc("caldera.md", "Caldera: mantenimiento", "pedir presupuesto de la revisión de la caldera")
    env.add(
        DocRow(
            "email",
            "18234",
            "Presupuesto caldera",
            "",
            "Ana ana@example.com",
            "2026-12-10T08:31:12Z",
            {"email_id": 18234, "account": "personal", "sender": "Ana <ana@example.com>"},
        )
    )
    env.add(
        DocRow(
            "event",
            "primary/abc",
            "Revisión caldera",
            "Casa",
            "",
            "2026-12-17T09:00:00Z",
            {
                "calendar_id": "primary",
                "start": "2026-12-17T09:00:00Z",
                "all_day": False,
                "location": "Casa",
                "html_link": "https://www.google.com/calendar/event?eid=YTFiMmMz",
            },
        )
    )


# --- search ------------------------------------------------------------------------------------------------


def test_one_response_with_the_three_kinds(env):
    seed_three(env)
    r = env.get("/api/v1/search", params={"q": "caldera"})
    assert r.status_code == 200
    body = r.json()
    assert body["q"] == "caldera"
    assert body["kinds"] == ["doc", "email", "event"]
    assert (body["limit"], body["offset"], body["has_more"]) == (20, 0, False)
    by_kind = {h["kind"]: h for h in body["hits"]}
    assert set(by_kind) == {"doc", "email", "event"}
    doc, email, event = by_kind["doc"], by_kind["email"], by_kind["event"]
    assert set(doc) == {"kind", "id", "title", "snippet", "score", "modified_at", "url", "meta"}
    assert "<mark>" in doc["snippet"] and "</mark>" in doc["snippet"]
    assert doc["meta"]["folder"] == "notas" and doc["meta"]["path"] == "caldera.md"
    assert doc["url"].startswith(f"/api/v1/search/files/{doc['id']}?d={env.client.device['id']}&exp=")
    assert email["url"] is None and email["meta"]["email_id"] == 18234
    assert event["url"] == "https://www.google.com/calendar/event?eid=YTFiMmMz"
    assert "html_link" not in event["meta"] and event["meta"]["location"] == "Casa"


def test_snippet_is_html_escaped(env):
    env.add_doc("a.md", "t", "usa <script>alert(1)</script> caldera")
    hit = env.get("/api/v1/search", params={"q": "caldera"}).json()["hits"][0]
    assert "<script>" not in hit["snippet"] and "&lt;script&gt;" in hit["snippet"]


def test_no_result_and_kinds_filter(env):
    seed_three(env)
    assert env.get("/api/v1/search", params={"q": "zzzqqq"}).json()["hits"] == []
    body = env.get("/api/v1/search", params={"q": "caldera", "kinds": "email,event"}).json()
    assert body["kinds"] == ["email", "event"]
    assert {h["kind"] for h in body["hits"]} == {"email", "event"}


def test_limit_offset_has_more(env):
    for i in range(3):
        env.add_doc(f"f{i}.md", f"caldera {i}")
    body = env.get("/api/v1/search", params={"q": "caldera", "limit": 2}).json()
    assert len(body["hits"]) == 2 and body["has_more"] is True
    body = env.get("/api/v1/search", params={"q": "caldera", "limit": 2, "offset": 2}).json()
    assert len(body["hits"]) == 1 and body["has_more"] is False


@pytest.mark.parametrize(
    ("params", "field"),
    [
        ({"q": ""}, "q"),
        ({"q": "-x"}, "q"),
        ({"q": "a" * 201}, "q"),
        ({"q": "x", "kinds": "pdf"}, "kinds"),
        ({"q": "x", "kinds": ""}, "kinds"),
        ({"q": "x", "limit": 51}, "limit"),
        ({"q": "x", "limit": 0}, "limit"),
        ({"q": "x", "offset": -1}, "offset"),
        ({"q": "x", "offset": 1001}, "offset"),
        ({}, "q"),
    ],
)
def test_validation_errors(env, params, field):
    r = env.get("/api/v1/search", params=params)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION_ERROR"
    assert field in err["details"]["fields"]


def test_random_input_is_only_200_or_422(env):
    seed_three(env)
    env.app.state.rate_limiter = auth.RateLimiter(10**6, 10**6)
    rng = random.Random(7)
    alphabet = string.ascii_letters + string.digits + " \"'()*-+:^~\\/{}[]<>%_,.;ñé\u201c\u201d\x00"
    for q in ['"reunion" OR 1', "a NEAR b", "-", '"', "OR", "NOT x", "x*", "col:x"]:
        assert env.get("/api/v1/search", params={"q": q}).status_code in (200, 422)
    for _ in range(200):
        q = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 40)))
        assert env.get("/api/v1/search", params={"q": q}).status_code in (200, 422), q


def test_search_waits_on_the_search_limiter_not_the_main_one(env, monkeypatch):
    used = []
    real = env.svc.slot

    def counting():
        used.append(1)
        return real()

    monkeypatch.setattr(env.svc, "slot", counting)
    assert env.get("/api/v1/search", params={"q": "x"}).status_code == 200
    assert env.get("/api/v1/search/status").status_code == 200
    assert len(used) >= 2


# --- files -------------------------------------------------------------------------------------------------


def pdf_doc(env, name=PDF_NAME):
    make_pdf(env.folder / name, ["Factura presupuesto"])
    return env.add_doc(name, name, "Factura presupuesto")


def test_pdf_is_served_inline_with_security_headers(env):
    doc_id = pdf_doc(env, "factura.pdf")
    r = env.get(f"/api/v1/search/files/{doc_id}")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/pdf"
    assert (
        r.headers["content-disposition"].startswith("inline;")
        and 'filename="factura.pdf"' in r.headers["content-disposition"]
    )
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["cache-control"] == "private, no-store"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert r.content == (env.folder / "factura.pdf").read_bytes()


def test_files_are_served_sandboxed(env):
    doc_id = pdf_doc(env, "factura.pdf")
    r = env.get(f"/api/v1/search/files/{doc_id}")
    assert r.headers["content-security-policy"] == "sandbox"


def test_huge_doc_id_is_422_not_500(env):
    r = env.get("/api/v1/search/files/99999999999999999999")
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION_ERROR"
    assert env.get("/api/v1/search/files/0").status_code == 422


def test_file_no_longer_eligible_is_404(env):
    doc_id = pdf_doc(env, "a.pdf")
    env.svc.config = dataclasses.replace(
        env.svc.config, folders=(dataclasses.replace(env.svc.config.folders[0], ignore=("*.pdf",)),)
    )
    assert env.get(f"/api/v1/search/files/{doc_id}").status_code == 404


def test_download_is_an_attachment_and_non_ascii_names_are_encoded(env):
    doc_id = pdf_doc(env)
    r = env.get(f"/api/v1/search/files/{doc_id}", params={"download": "true"})
    cd = r.headers["content-disposition"]
    assert cd.startswith("attachment;")
    assert "filename*=utf-8''presupuesto-caf%C3%A9.pdf" in cd


@pytest.mark.parametrize(
    ("name", "media"),
    [
        ("a.md", "text/markdown; charset=utf-8"),
        ("a.markdown", "text/markdown; charset=utf-8"),
        ("a.txt", "text/plain; charset=utf-8"),
        ("a.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ],
)
def test_media_types(env, name, media):
    (env.folder / name).write_bytes(b"hola")
    doc_id = env.add_doc(name, name)
    assert env.get(f"/api/v1/search/files/{doc_id}").headers["content-type"] == media


def test_unknown_id_and_email_are_404(env):
    seed_three(env)
    assert env.get("/api/v1/search/files/99999").status_code == 404
    email_id = env.get("/api/v1/search", params={"q": "caldera", "kinds": "email"}).json()["hits"][0]["id"]
    r = env.get(f"/api/v1/search/files/{email_id}")
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_folder_removed_from_config_is_404(env):
    doc_id = pdf_doc(env, "a.pdf")
    env.svc.config = dataclasses.replace(env.svc.config, folders=())
    assert env.get(f"/api/v1/search/files/{doc_id}").status_code == 404


def test_deleted_file_is_404_but_the_hit_remains(env):
    doc_id = pdf_doc(env, "a.pdf")
    (env.folder / "a.pdf").unlink()
    assert env.get(f"/api/v1/search/files/{doc_id}").status_code == 404
    assert env.get("/api/v1/search", params={"q": "factura"}).json()["hits"][0]["id"] == doc_id


def test_tampered_path_is_404(env, tmp_path):
    (tmp_path / "secret.txt").write_text("secreto")
    doc_id = env.add_doc("a.txt", "a")
    with env.svc.pool.connection() as c, c:
        c.execute("UPDATE docs SET path = ? WHERE id = ?", ("../secret.txt", doc_id))
    assert env.get(f"/api/v1/search/files/{doc_id}").status_code == 404


def test_directory_is_404(env):
    (env.folder / "sub.md").mkdir()
    doc_id = env.add_doc("sub.md", "sub")
    assert env.get(f"/api/v1/search/files/{doc_id}").status_code == 404


def test_symlink_to_outside_is_404(env, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secreto")
    try:
        os.symlink(outside, env.folder / "link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")
    doc_id = env.add_doc("link.txt", "link")
    assert env.get(f"/api/v1/search/files/{doc_id}").status_code == 404


def test_symlink_inside_the_folder_is_served(env):
    (env.folder / "real.txt").write_text("hola")
    try:
        os.symlink(env.folder / "real.txt", env.folder / "alias.txt")
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")
    doc_id = env.add_doc("alias.txt", "alias")
    assert env.get(f"/api/v1/search/files/{doc_id}").status_code == 200


# --- status ------------------------------------------------------------------------------------------------


def test_status_enabled_has_the_documented_shape(env):
    seed_three(env)
    body = env.get("/api/v1/search/status").json()
    assert body["enabled"] is True and body["fts5"] is True and body["documents_enabled"] is True
    assert body["counts"] == {"doc": 1, "email": 1, "event": 1}
    assert [f["name"] for f in body["folders"]] == ["notas"]
    for key in (
        "watcher",
        "indexer_running",
        "indexer_available",
        "doc_status",
        "truncated",
        "queue",
        "last_night_run",
        "last_queue_run",
        "last_reconcile_at",
        "full_reindex_pending",
    ):
        assert key in body
    assert "caldera" not in json.dumps(body)


# --- disabled ----------------------------------------------------------------------------------------------


@pytest.fixture
def off(settings, clock, conn, monkeypatch):
    monkeypatch.setattr(store, "fts5_available", lambda: False)
    app = create_app(settings, clock=clock)
    with TestClient(app, base_url="https://testserver", headers={"Tailscale-User-Login": LOGIN}) as c:
        _, token = pair_device(c, conn, clock)
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


@pytest.mark.parametrize("path", ["/api/v1/search?q=x", "/api/v1/search/files/1"])
def test_disabled_answers_409(off, path):
    r = off.get(path)
    assert r.status_code == 409
    assert r.json() == {
        "error": {
            "code": "SEARCH_DISABLED",
            "message": "La búsqueda no está disponible (ver GET /api/v1/search/status).",
            "details": {},
        }
    }


def test_disabled_status(off):
    body = off.get("/api/v1/search/status").json()
    assert body["enabled"] is False and body["watcher"] is False and body["indexer_running"] is None
    assert body["counts"] == {"doc": 0, "email": 0, "event": 0}
    assert body["folders"] == [] and body["last_night_run"] is None and body["last_queue_run"] is None


@pytest.mark.parametrize("path", ["/api/v1/search?q=x", "/api/v1/search/files/1", "/api/v1/search/status"])
def test_no_token_is_401(env, path):
    r = env.client.get(path, headers={"Authorization": ""})
    assert r.status_code == 401


# --- signed links (guard) ----------------------------------------------------------------------------------


def signed(env, name="a.pdf"):
    doc_id = pdf_doc(env, name)
    return env.get("/api/v1/search", params={"q": "factura"}).json()["hits"][0]["url"], doc_id


def bare(env, url, **headers):
    """GET with the identity header only (no Bearer)."""
    client = env.client
    saved = client.headers.pop("Authorization")
    try:
        return client.get(url, headers=headers)
    finally:
        client.headers["Authorization"] = saved


def test_signed_url_without_bearer_serves_the_file(env):
    url, _ = signed(env)
    r = bare(env, url)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert r.headers["cache-control"] == "private, no-store"


def test_signed_url_also_works_with_bearer(env):
    url, _ = signed(env)
    assert env.get(url).status_code == 200


def test_expired_link_is_401_with_the_message(env):
    url, _ = signed(env)
    env.clock.advance(minutes=15)
    r = bare(env, url)
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "UNAUTHORIZED" and r.json()["error"]["message"] == LINK_MESSAGE


def test_just_before_expiry_still_works(env):
    url, _ = signed(env)
    env.clock.advance(seconds=FILE_LINK_TTL_S - 2)
    assert bare(env, url).status_code == 200


def test_revoked_device_link_is_401(env):
    url, _ = signed(env)
    auth.revoke_device(env.conn, env.client.device["id"], env.clock())
    r = bare(env, url)
    assert r.status_code == 401 and r.json()["error"]["message"] == LINK_MESSAGE


@pytest.mark.parametrize(
    "edit",
    [
        lambda u: u.replace("&sig=", "&sig=A"),
        lambda u: u.replace("d=", "d=9"),
        lambda u: u.split("&sig=")[0],  # no sig: ordinary rules (no Bearer)
        lambda u: u.split("?")[0] + "?sig=x",  # missing d/exp
        lambda u: u.replace("&exp=", "&exp=x"),
    ],
)
def test_malformed_or_tampered_links_are_401(env, edit):
    url, _ = signed(env)
    r = bare(env, edit(url))
    assert r.status_code == 401


def test_link_for_another_document_is_401(env):
    url, doc_id = signed(env)
    other = url.replace(f"/files/{doc_id}?", f"/files/{doc_id + 1}?")
    assert bare(env, other).status_code == 401


def test_the_signature_is_no_credential_elsewhere(env):
    url, _ = signed(env)
    query = url.split("?", 1)[1]
    for path in ("/api/v1/search?q=x&", "/api/v1/devices?", "/api/v1/search/status?"):
        assert bare(env, path + query).status_code == 401
    # with another Authorization header the link does not apply either
    r = bare(env, url, Authorization="Bearer nope")
    assert r.status_code == 401 and r.json()["error"]["message"] != LINK_MESSAGE
    assert bare(env, "/api/v1/search/files/1/x?" + query).status_code in (401, 404)


def test_link_without_identity_is_403(env):
    url, _ = signed(env)
    r = bare(env, url, **{"Tailscale-User-Login": ""})
    assert r.status_code == 403


def test_access_log_has_the_device_and_no_signature(env):
    url, doc_id = signed(env)
    assert bare(env, url).status_code == 200
    rows = env.conn.execute(
        "SELECT device_id, path, status FROM access_log WHERE path LIKE '%/files/%'"
    ).fetchall()
    assert rows and all("sig" not in r["path"] and "?" not in r["path"] for r in rows)
    last = rows[-1]
    assert last["device_id"] == env.client.device["id"] and last["status"] == 200
    assert last["path"] == f"/api/v1/search/files/{doc_id}"
