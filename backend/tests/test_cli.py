import asyncio
import datetime as dt
import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

from app import auth, cli, db
from app.search import config as search_config
from app.search import store
from app.search.config import load_search_config
from app.search.service import SearchService
from app.search.store import DocRow
from tests.conftest import LOGIN, FakeClock
from tests.test_search_service import FakeSpawn


@pytest.fixture
def clock(monkeypatch):
    c = FakeClock()  # 2026-12-09 07:00Z = 08:00 Europe/Madrid
    monkeypatch.setattr(cli, "utcnow", c)
    return c


@pytest.fixture
def env(tmp_path, monkeypatch):
    path = tmp_path / "data" / "assistant.db"
    monkeypatch.setenv("ASSISTANT_DB_PATH", str(path))
    monkeypatch.setenv("ASSISTANT_RULES_DIR", str(tmp_path / "rules"))
    monkeypatch.setenv("ASSISTANT_TAILSCALE_LOGINS", LOGIN)
    monkeypatch.setenv("ASSISTANT_PUBLIC_URL", "https://pi.tailnet.ts.net:8443")
    return path


@pytest.fixture
def conn(env, clock):
    assert cli.main(["migrate"]) == 0
    c = db.connect(env)
    yield c
    c.close()


def add_device(conn, clock, name):
    code = auth.create_pairing_code(conn, name, clock())
    device, _ = auth.redeem_pairing_code(conn, code, None, clock())
    return device


# --- migrate ----------------------------------------------------------------------------------------


def test_migrate_creates_the_schema_and_is_idempotent(env, capsys):
    assert cli.main(["migrate"]) == 0
    assert "Migraciones aplicadas: [1, 2, 3, 4]" in capsys.readouterr().out
    c = db.connect(env)
    assert c.execute("SELECT COUNT(*) FROM devices").fetchone()[0] == 0
    assert cli.main(["migrate"]) == 0
    assert "ninguna" in capsys.readouterr().out


def test_schema_too_new_exits_1_without_touching_the_file(env, capsys):
    env.parent.mkdir(parents=True)
    raw = sqlite3.connect(env)
    raw.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
    raw.execute("INSERT INTO schema_migrations VALUES (999, 'x')")
    raw.commit()
    raw.close()
    before = hashlib.sha256(env.read_bytes()).hexdigest()
    for argv in (["migrate"], ["devices"], ["pair", "--name", "x"], ["lists"]):
        assert cli.main(argv) == 1
        assert "versión más reciente" in capsys.readouterr().err
    assert hashlib.sha256(env.read_bytes()).hexdigest() == before
    assert not list(env.parent.glob("*-wal"))


def test_bad_environment_exits_1(monkeypatch, env, capsys):
    monkeypatch.setenv("ASSISTANT_TAILSCALE_LOGINS", "")
    assert cli.main(["devices"]) == 1
    assert "ASSISTANT_TAILSCALE_LOGINS" in capsys.readouterr().err


# --- pair -------------------------------------------------------------------------------------------


def test_pair_prints_code_expiry_server_qr_and_payload(conn, clock, capsys):
    assert cli.main(["pair", "--name", "pixel-8"]) == 0
    out = capsys.readouterr().out
    code = conn.execute("SELECT code_hash FROM pairing_codes").fetchone()
    assert code is not None
    assert 'Código de emparejamiento para "pixel-8":' in out
    shown = next(line.strip() for line in out.splitlines() if len(line.strip()) == 9 and "-" in line)
    assert auth.hash_code(shown) == code[0]
    assert "Caduca a las 08:05 (dentro de 5 minutos). Úsalo una sola vez." in out
    assert "Servidor: https://pi.tailnet.ts.net:8443" in out
    assert any(ch in out for ch in "█▀▄")  # the terminal QR
    payload = json.dumps(
        {"v": 1, "url": "https://pi.tailnet.ts.net:8443", "code": shown.replace("-", "")},
        separators=(",", ":"),
    )
    assert f"(QR: {payload})" in out
    assert f'En el teléfono: POST /api/v1/auth/pair {{"code": "{shown}"}}' in out


def test_pair_code_redeems_through_the_auth_layer(conn, clock, capsys):
    cli.main(["pair", "--name", "pixel-8"])
    shown = next(line.strip() for line in capsys.readouterr().out.splitlines() if len(line.strip()) == 9)
    device, token = auth.redeem_pairing_code(conn, shown, None, clock())
    assert device.name == "pixel-8" and token


def test_pair_requires_public_url_and_creates_nothing(conn, monkeypatch, capsys):
    monkeypatch.delenv("ASSISTANT_PUBLIC_URL")
    assert cli.main(["pair", "--name", "pixel-8"]) == 1
    assert "ASSISTANT_PUBLIC_URL" in capsys.readouterr().err
    assert conn.execute("SELECT COUNT(*) FROM pairing_codes").fetchone()[0] == 0


def test_pair_name_taken_and_invalid(conn, clock, capsys):
    add_device(conn, clock, "pixel-8")
    assert cli.main(["pair", "--name", "pixel-8"]) == 1
    assert "ya hay un dispositivo activo" in capsys.readouterr().err.lower()
    assert cli.main(["pair", "--name", "  "]) == 1
    assert "1 y 64" in capsys.readouterr().err


def test_pair_without_name_is_a_usage_error(env):
    with pytest.raises(SystemExit) as e:
        cli.main(["pair"])
    assert e.value.code == 2


def test_pair_survives_a_terminal_that_cannot_print_the_qr(conn, monkeypatch, capsys):
    def boom(*a, **k):
        raise UnicodeEncodeError("charmap", "█", 0, 1, "no")

    monkeypatch.setattr(cli, "_qr_text", boom)
    assert cli.main(["pair", "--name", "pixel-8"]) == 0
    assert "(QR: " in capsys.readouterr().out


# --- devices ----------------------------------------------------------------------------------------


def test_devices_table_active_first_in_madrid_time(conn, clock, capsys):
    old = add_device(conn, clock, "pixel-6")
    clock.advance(days=1)
    add_device(conn, clock, "tablet")
    auth.revoke_device(conn, old.id, clock())
    clock.advance(hours=1)
    new = add_device(conn, clock, "pixel-8")
    auth.touch_last_seen(conn, new.id, clock())
    capsys.readouterr()
    assert cli.main(["devices"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["ID", "NOMBRE", "CREADO", "ÚLTIMO", "USO", "ESTADO"]
    assert [ln.split()[1] for ln in lines[1:]] == ["pixel-8", "tablet", "pixel-6"]
    assert "2026-12-10 09:00" in lines[1] and "activo" in lines[1]
    assert "revocado 2026-12-10 08:00" in lines[3]
    assert lines[2].split()[4] == "-"  # never used


def test_devices_empty(conn, capsys):
    assert cli.main(["devices"]) == 0
    assert "No hay dispositivos" in capsys.readouterr().out


# --- revoke -----------------------------------------------------------------------------------------


def test_revoke_by_name_and_by_id(conn, clock, capsys):
    a = add_device(conn, clock, "pixel-8")
    b = add_device(conn, clock, "tablet")
    assert cli.main(["revoke", "pixel-8"]) == 0
    assert capsys.readouterr().out.strip() == f'Dispositivo "pixel-8" (id {a.id}) revocado.'
    assert cli.main(["revoke", str(b.id)]) == 0
    assert f"(id {b.id}) revocado." in capsys.readouterr().out
    assert conn.execute("SELECT COUNT(*) FROM devices WHERE revoked_at IS NOT NULL").fetchone()[0] == 2


def test_revoke_name_matches_active_devices_only(conn, clock, capsys):
    old = add_device(conn, clock, "pixel-8")
    auth.revoke_device(conn, old.id, clock())
    new = add_device(conn, clock, "pixel-8")  # same name, new device
    assert cli.main(["revoke", "pixel-8"]) == 0
    row = conn.execute("SELECT revoked_at FROM devices WHERE id=?", (new.id,)).fetchone()
    assert row[0] is not None
    assert cli.main(["revoke", "pixel-8"]) == 1  # only a revoked one is left
    assert "No hay ningún dispositivo activo" in capsys.readouterr().err


def test_revoke_unknown_and_already_revoked_id(conn, clock, capsys):
    assert cli.main(["revoke", "nope"]) == 1
    assert cli.main(["revoke", "99"]) == 1
    capsys.readouterr()
    d = add_device(conn, clock, "pixel-8")
    assert cli.main(["revoke", str(d.id)]) == 0
    assert cli.main(["revoke", str(d.id)]) == 0  # idempotent, like the API
    assert "ya estaba revocado" in capsys.readouterr().out


def test_revoked_token_stops_working_for_the_server(conn, clock):
    code = auth.create_pairing_code(conn, "pixel-8", clock())
    _, token = auth.redeem_pairing_code(conn, code, None, clock())
    assert cli.main(["revoke", "pixel-8"]) == 0
    assert auth.lookup_token(conn, token) is None


# --- lists ------------------------------------------------------------------------------------------


def test_lists_names_with_counts_and_values(conn, capsys):
    conn.executemany(
        "INSERT INTO lists VALUES (?,?)", [("vip", "b@x.com"), ("vip", "a@x.com"), ("work", "w")]
    )
    assert cli.main(["lists"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ["LISTA", "VALORES"]
    assert lines[1].split() == ["vip", "2"] and lines[2].split() == ["work", "1"]
    assert cli.main(["lists", "vip"]) == 0
    assert capsys.readouterr().out.splitlines() == ["a@x.com", "b@x.com"]


def test_lists_empty_and_unknown_and_bad_name(conn, capsys):
    assert cli.main(["lists"]) == 0
    assert "No hay listas" in capsys.readouterr().out
    assert cli.main(["lists", "vip"]) == 0
    assert 'La lista "vip" está vacía.' in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        cli.main(["lists", "Bad Name"])
    assert e.value.code == 2


# --- snapshot ---------------------------------------------------------------------------------------


def test_snapshot_is_a_consistent_copy(conn, clock, tmp_path, capsys):
    add_device(conn, clock, "pixel-8")
    target = tmp_path / "backup" / "pre-deploy.db"
    assert cli.main(["snapshot", str(target)]) == 0
    assert f"Copia guardada en {target}" in capsys.readouterr().out
    copy = sqlite3.connect(target)
    assert copy.execute("SELECT name FROM devices").fetchall() == [("pixel-8",)]
    copy.close()
    assert not target.with_name("pre-deploy.db.tmp").exists()


def test_snapshot_missing_db_and_unwritable_target(env, tmp_path, capsys):
    assert cli.main(["snapshot", str(tmp_path / "x.db")]) == 1
    assert "No existe la base de datos" in capsys.readouterr().err
    cli.main(["migrate"])
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert cli.main(["snapshot", str(blocker / "x.db")]) == 1
    assert "No se pudo crear la copia" in capsys.readouterr().err


def test_snapshot_if_exists_skips_a_missing_db(env, tmp_path, capsys):
    target = tmp_path / "x.db"
    assert cli.main(["snapshot", "--if-exists", str(target)]) == 0
    assert "No hay base de datos todavía" in capsys.readouterr().out
    assert not target.exists()


def test_snapshot_if_exists_still_fails_on_a_real_error(env, tmp_path, capsys):
    cli.main(["migrate"])
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert cli.main(["snapshot", "--if-exists", str(blocker / "x.db")]) == 1
    assert "No se pudo crear la copia" in capsys.readouterr().err


# --- backup (prd2) ----------------------------------------------------------------------------------


def test_backup_without_configuration_fails_in_spanish(env, capsys):
    assert cli.main(["backup"]) == 1
    assert "no está configurada" in capsys.readouterr().err


def test_backup_runs_with_a_fake_age(env, conn, tmp_path, monkeypatch, capsys):
    from tests.backup_helpers import install_fake_age

    install_fake_age(tmp_path, monkeypatch)
    disk = tmp_path / "disk"
    disk.mkdir()
    monkeypatch.setenv("ASSISTANT_BACKUP_DIR", str(disk))
    monkeypatch.setenv("ASSISTANT_BACKUP_RECIPIENT", "age1x")
    monkeypatch.setattr("app.backup._st_dev", lambda p: 1 if p == disk else 2)
    assert cli.main(["backup"]) == 0
    assert "Copia cifrada guardada en" in capsys.readouterr().out
    assert len(list(disk.glob("assistant-*.tar.age"))) == 1


def test_no_command_is_a_usage_error():
    with pytest.raises(SystemExit) as e:
        cli.main([])
    assert e.value.code == 2


@pytest.fixture
def cli_env(tmp_path, monkeypatch):
    monkeypatch.setenv("ASSISTANT_DB_PATH", str(tmp_path / "data" / "assistant.db"))
    monkeypatch.setenv("ASSISTANT_RULES_DIR", str(tmp_path / "rules"))
    monkeypatch.setenv("ASSISTANT_TAILSCALE_LOGINS", LOGIN)


def test_cli_turns_unexpected_system_errors_into_a_spanish_line(cli_env, capsys):
    assert cli.main(["migrate"]) == 0
    capsys.readouterr()
    assert cli.main(["revoke", "99999999999999999999"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Error") and "Traceback" not in err and len(err.strip().splitlines()) == 1


def test_cli_turns_sqlite_errors_into_a_spanish_line(cli_env, capsys, monkeypatch):
    def boom(_path):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(db, "connect", boom)
    assert cli.main(["devices"]) == 1
    err = capsys.readouterr().err
    assert err.startswith("Error") and "database is locked" in err


# --- calendar-auth ----------------------------------------------------------------------------------


@pytest.fixture
def no_assistant_env(monkeypatch):
    import os

    for key in [k for k in os.environ if k.startswith("ASSISTANT_")]:
        monkeypatch.delenv(key)


def test_calendar_auth_runs_without_assistant_env(no_assistant_env, tmp_path, monkeypatch, capsys):
    from app.agenda import oauth

    calls = {}

    def fake_run_auth(path, *, http):
        calls["path"], calls["http"] = path, http
        print("# bloque")

    monkeypatch.setattr(oauth, "run_auth", fake_run_auth)
    monkeypatch.setattr(cli, "_settings", lambda: pytest.fail("calendar-auth must not read settings"))
    secret = tmp_path / "client_secret.json"
    assert cli.main(["calendar-auth", "--client-secret", str(secret)]) == 0
    assert calls["path"] == secret and calls["http"].is_closed
    assert "# bloque" in capsys.readouterr().out


def test_calendar_auth_failure_exits_1_on_stderr(no_assistant_env, tmp_path, monkeypatch, capsys):
    from app.agenda import oauth

    def fail(path, *, http):
        raise oauth.OAuthError("Has denegado el acceso. Vuelve a ejecutar el comando para autorizarlo.")

    monkeypatch.setattr(oauth, "run_auth", fail)
    assert cli.main(["calendar-auth", "--client-secret", str(tmp_path / "x.json")]) == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "Has denegado el acceso. Vuelve a ejecutar el comando para autorizarlo."
    assert captured.out == ""


def test_calendar_auth_requires_client_secret(no_assistant_env):
    with pytest.raises(SystemExit) as e:
        cli.main(["calendar-auth"])
    assert e.value.code == 2


def test_calendar_auth_is_in_the_module_docstring():
    assert "calendar-auth" in cli.__doc__


# --- search-status / search-reindex (specs/local-search/prd4.md section 3) ---------------------------------


@pytest.fixture
def search_env(env, tmp_path, monkeypatch):
    """A search.yml with three folders (one available, one unmounted, one never indexed) and its search.db."""
    monkeypatch.setattr(search_config, "_well_formed", lambda path: True)
    notas = tmp_path / "notas"
    notas.mkdir()
    (notas / "a.md").write_text("x")
    cfg = tmp_path / "search.yml"
    cfg.write_text(
        "folders:\n"
        f"  - name: notas\n    path: {notas.as_posix()}\n"
        "  - name: trabajo\n    path: /mnt/usb/trabajo\n"
        "  - name: nuevo\n    path: /mnt/usb/nuevo\n"
    )
    monkeypatch.setenv("ASSISTANT_SEARCH_CONFIG", str(cfg))
    monkeypatch.setenv("ASSISTANT_SEARCH_DB", str(tmp_path / "search.db"))
    return SimpleNamespace(cfg=cfg, db=tmp_path / "search.db", notas=notas)


def seed_search(se, clock):
    conn = store.open_search_db(se.db)
    now = clock()
    try:
        with db.transaction(conn):
            for i in range(1180):
                store.upsert_doc(
                    conn,
                    DocRow("doc", f"notas/{i}.md", f"n{i}", "", "", None, root="notas", path=f"{i}.md"),
                    now,
                )
            for i, status in enumerate(["name_only"] * 40 + ["too_large"] * 10 + ["error"] * 4):
                store.upsert_doc(
                    conn,
                    DocRow(
                        "doc", f"notas/s{i}", "s", "", "", None, root="notas", path=f"s{i}", status=status
                    ),
                    now,
                )
            for i in range(254):
                store.upsert_doc(
                    conn, DocRow("doc", f"trabajo/{i}", "t", "", "", None, root="trabajo", path=str(i)), now
                )
            conn.execute("UPDATE docs SET truncated = 1 WHERE id IN (SELECT id FROM docs LIMIT 7)")
            for i in range(3210):
                conn.execute(
                    "INSERT INTO docs (kind, source_id, title, meta_json, indexed_at) VALUES "
                    "('email', ?, 't', '{}', 'x')",
                    (str(i),),
                )
            for i in range(412):
                conn.execute(
                    "INSERT INTO docs (kind, source_id, title, meta_json, indexed_at) VALUES "
                    "('event', ?, 't', '{}', 'x')",
                    (str(i),),
                )
            store.set_meta(conn, "indexed_roots", json.dumps(["notas", "trabajo"]))
            store.set_meta(conn, "last_reconcile_at", "2026-12-13T09:55:00Z")
        run = store.start_run(conn, "night", dt.datetime(2026, 12, 13, 1, 30, tzinfo=dt.UTC))
        store.finish_run(conn, run, now, "ok", files_seen=9, files_indexed=12, files_removed=3, errors=1)
    finally:
        conn.close()


def squash(text):
    return [" ".join(line.split()) for line in text.splitlines()]


def test_search_status_golden_output(search_env, clock, capsys):
    seed_search(search_env, clock)
    assert cli.main(["search-status"]) == 0
    lines = squash(capsys.readouterr().out)
    notas = search_env.notas.as_posix()
    assert lines == [
        "Búsqueda: activa (FTS5 disponible)",
        "Documentos: 1.488 (ok 1.434, solo nombre 40, demasiado grandes 10, errores 4; recortados 7)",
        "Correos: 3.210 · Eventos: 412 · En cola: 0",
        "Carpetas:",
        f"notas {notas} disponible 1.234 documentos",
        "trabajo /mnt/usb/trabajo NO disponible 254 documentos (se conservan)",
        "nuevo /mnt/usb/nuevo NO disponible pendiente de la primera indexación nocturna",
        "Última noche: 2026-12-13T01:30:00Z, ok (12 indexados, 3 eliminados, 1 error)",
        "Última conciliación: 2026-12-13T09:55:00Z",
        "Reindexado completo pendiente: no",
    ]


def test_search_status_numbers_use_dot_thousands_and_singular_plurals():
    assert cli._num(0) == "0" and cli._num(1234567) == "1.234.567"
    assert (
        cli._plural(1, "error", "errores") == "1 error" and cli._plural(2, "error", "errores") == "2 errores"
    )


def test_search_status_pending_reindex_and_never_run(search_env, clock, capsys):
    conn = store.open_search_db(search_env.db)
    with db.transaction(conn):
        store.set_meta(conn, "full_reindex", "1")
    conn.close()
    assert cli.main(["search-status"]) == 0
    out = capsys.readouterr().out
    assert "Última noche: ninguna todavía" in out
    assert "Última conciliación: nunca" in out
    assert "Reindexado completo pendiente: sí" in out


def test_search_status_without_a_search_file(env, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASSISTANT_SEARCH_DB", str(tmp_path / "search.db"))
    monkeypatch.delenv("ASSISTANT_SEARCH_CONFIG", raising=False)
    monkeypatch.setattr("app.config.DEFAULT_SEARCH_CONFIG", "/nonexistent/search.yml")
    assert cli.main(["search-status"]) == 0
    lines = squash(capsys.readouterr().out)
    assert lines[0] == "Búsqueda: activa (FTS5 disponible)"
    shown = cli._settings().search_config_path.as_posix()  # anchored on Windows (D:/...)
    assert lines[1] == f"Documentos: desactivados (no hay {shown})"
    assert lines[2] == "Correos: 0 · Eventos: 0 · En cola: 0"
    assert "Carpetas:" not in lines


def test_search_commands_without_fts5_exit_1_on_stderr(search_env, monkeypatch, capsys):
    monkeypatch.setattr(store, "fts5_available", lambda: False)
    for argv in (["search-status"], ["search-reindex"]):
        assert cli.main(argv) == 1
        captured = capsys.readouterr()
        assert captured.out == ""
        assert captured.err.strip() == "La búsqueda no está disponible: este SQLite no tiene FTS5."


def meta(se, key):
    c = sqlite3.connect(se.db)
    try:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None
    finally:
        c.close()


def test_search_reindex_schedules_the_next_night_run(search_env, capsys):
    assert cli.main(["search-reindex"]) == 0
    assert capsys.readouterr().out.strip() == (
        "Reindexado completo programado para la próxima ventana nocturna (30 2 * * *, hora de Madrid)."
    )
    assert meta(search_env, "full_reindex") == "1" and meta(search_env, "reindex_now") is None


def test_search_reindex_now_sets_the_flag_and_a_drain_starts_a_full_run(search_env, clock, capsys):
    assert cli.main(["search-reindex", "--now"]) == 0
    assert capsys.readouterr().out.strip() == (
        "Reindexado completo solicitado: el servicio lo empezará en menos de un minuto "
        "(consulta el avance con search-status)."
    )
    assert meta(search_env, "reindex_now") == "1" and meta(search_env, "full_reindex") is None
    config = load_search_config(search_env.cfg, explicit=True)
    spawn = FakeSpawn()

    async def run():
        svc = SearchService(
            config, db_path=search_env.db, config_path=search_env.cfg, clock=clock, spawn=spawn
        )
        await svc.start()
        try:
            return await svc.drain(clock())
        finally:
            await svc.stop()

    assert asyncio.run(run()) == "full"
    assert spawn.modes() == ["full"]


def test_search_reindex_without_documents_exits_1(env, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("ASSISTANT_SEARCH_DB", str(tmp_path / "search.db"))
    monkeypatch.setattr("app.config.DEFAULT_SEARCH_CONFIG", "/nonexistent/search.yml")
    assert cli.main(["search-reindex"]) == 1
    shown = cli._settings().search_config_path.as_posix()
    assert capsys.readouterr().err.strip() == f"No hay carpetas configuradas en {shown}."
    assert not (tmp_path / "search.db").exists()


def test_help_lists_both_search_commands_in_spanish(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "search-status" in out and "Estado del índice de búsqueda" in out
    assert "search-reindex" in out and "Reindexa todos los documentos" in out
    assert "search-status" in cli.__doc__ and "search-reindex" in cli.__doc__
