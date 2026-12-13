"""Command line: pair | devices | revoke | migrate | backup | lists | snapshot | calendar-auth |
search-status | search-reindex.

``python -m app.cli <command>``. Output is Spanish; exit 0 on success, 1 on failure, 2 on usage errors."""

from __future__ import annotations

import argparse
import io
import json
import re
import sqlite3
import sys
from pathlib import Path

import httpx
import segno

from app import auth, backup, db
from app.agenda import oauth
from app.config import Settings
from app.search import scanner, store
from app.search.config import DEFAULT_NIGHT_CRON, SearchConfig, SearchConfigError, load_search_config
from app.timeutil import MADRID, parse_iso, utcnow

LIST_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class CliError(Exception):
    """A failure to report on stderr (exit 1)."""


def _settings() -> Settings:
    try:
        return Settings.from_env()
    except ValueError as e:
        raise CliError(str(e)) from None


def _open() -> sqlite3.Connection:
    path = _settings().db_path
    db.check_schema_file(path)  # before connect(), which would switch the file to WAL
    return db.connect(path)  # creates the directory


def _connect() -> sqlite3.Connection:
    conn = _open()
    db.migrate(conn)
    return conn


def _madrid(stamp: str) -> str:
    return parse_iso(stamp).astimezone(MADRID).strftime("%Y-%m-%d %H:%M")


def _table(header: list[str], rows: list[list[str]]) -> str:
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    lines = [
        "  ".join(cell.ljust(w) for cell, w in zip(r, widths, strict=True)).rstrip() for r in [header, *rows]
    ]
    return "\n".join(lines)


def _qr_text(payload: str) -> str:
    out = io.StringIO()
    segno.make(payload, error="m").terminal(out=out, compact=True, border=2)
    return out.getvalue()


# --- commands ---------------------------------------------------------------------------------------


def cmd_pair(args: argparse.Namespace) -> int:
    url = _settings().public_url
    if not url:
        raise CliError("Falta ASSISTANT_PUBLIC_URL (https://...): es la dirección que verá el teléfono.")
    conn = _connect()
    try:
        now = utcnow()
        try:
            code = auth.create_pairing_code(conn, args.name, now)
        except auth.DeviceNameTaken:
            raise CliError(f'Ya hay un dispositivo activo llamado "{args.name.strip()}".') from None
        except auth.InvalidDeviceName:
            raise CliError("El nombre debe tener entre 1 y 64 caracteres.") from None
    finally:
        conn.close()
    expires = (now + auth.CODE_TTL).astimezone(MADRID).strftime("%H:%M")
    minutes = int(auth.CODE_TTL.total_seconds() // 60)
    payload = json.dumps({"v": 1, "url": url, "code": code.replace("-", "")}, separators=(",", ":"))
    print(f'Código de emparejamiento para "{args.name.strip()}":\n')
    print(f"    {code}\n")
    print(f"Caduca a las {expires} (dentro de {minutes} minutos). Úsalo una sola vez.")
    print(f"Servidor: {url}\n")
    try:
        qr = _qr_text(payload)
    except UnicodeEncodeError:  # a terminal that cannot show block characters: the payload line remains
        qr = ""
    for line in qr.splitlines():
        print(f"    {line}")
    print(f"    (QR: {payload})\n")
    print(f'En el teléfono: POST /api/v1/auth/pair {{"code": "{code}"}}')
    return 0


def cmd_devices(_: argparse.Namespace) -> int:
    conn = _connect()
    try:
        devices = conn.execute(
            "SELECT id, name, created_at, last_seen, revoked_at FROM devices "
            "ORDER BY revoked_at IS NOT NULL, id DESC"
        ).fetchall()
    finally:
        conn.close()
    if not devices:
        print("No hay dispositivos. Crea uno con: assistant-cli pair --name <nombre>")
        return 0
    rows = [
        [
            str(d_id),
            name,
            _madrid(created),
            _madrid(seen) if seen else "-",
            f"revocado {_madrid(revoked)}" if revoked else "activo",
        ]
        for d_id, name, created, seen, revoked in devices
    ]
    print(_table(["ID", "NOMBRE", "CREADO", "ÚLTIMO USO", "ESTADO"], rows))
    return 0


def cmd_revoke(args: argparse.Namespace) -> int:
    conn = _connect()
    try:
        target = auth.get_device(conn, int(args.device)) if args.device.isdecimal() else None
        if target is None:  # a name matches active devices only
            row = conn.execute(
                "SELECT id FROM devices WHERE name=? AND revoked_at IS NULL", (args.device,)
            ).fetchone()
            if row is None:
                if args.device.isdecimal():
                    raise CliError(f"No existe ningún dispositivo con id {args.device}.")
                raise CliError(f'No hay ningún dispositivo activo llamado "{args.device}".')
            target = auth.get_device(conn, row[0])
            if target is None:  # deleted between the two queries: cannot happen, rows are never deleted
                raise CliError("El dispositivo ya no existe.")
        if auth.revoke_device(conn, target.id, utcnow()):
            # Open WebSockets of the running server are closed by its periodic token re-check.
            print(f'Dispositivo "{target.name}" (id {target.id}) revocado.')
        else:
            print(f'El dispositivo "{target.name}" (id {target.id}) ya estaba revocado.')
    finally:
        conn.close()
    return 0


def cmd_migrate(_: argparse.Namespace) -> int:
    conn = _open()
    try:
        applied = db.migrate(conn)
    finally:
        conn.close()
    print(f"Migraciones aplicadas: {applied or 'ninguna (al día)'}")
    return 0


def cmd_backup(_: argparse.Namespace) -> int:
    settings = _settings()
    try:
        path = backup.run_backup(settings, utcnow())
    except backup.BackupError as e:
        raise CliError(f"La copia de seguridad ha fallado: {e.message_es}.") from None
    print(f"Copia cifrada guardada en {path}")
    return 0


def cmd_lists(args: argparse.Namespace) -> int:
    conn = _connect()
    try:
        if args.name is None:
            rows = conn.execute("SELECT name, COUNT(*) FROM lists GROUP BY name ORDER BY name").fetchall()
            if not rows:
                print("No hay listas.")
            else:
                print(_table(["LISTA", "VALORES"], [[n, str(c)] for n, c in rows]))
        else:
            values = [
                r[0]
                for r in conn.execute("SELECT value FROM lists WHERE name=? ORDER BY value", (args.name,))
            ]
            print("\n".join(values) if values else f'La lista "{args.name}" está vacía.')
    finally:
        conn.close()
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    source = _settings().db_path
    if not source.exists() and args.if_exists:
        print(f"No hay base de datos todavía ({source}): no se hace copia")
        return 0
    if not source.exists():
        raise CliError(f"No existe la base de datos {source}")
    try:
        backup.snapshot(source, Path(args.path))
    except (sqlite3.Error, OSError) as e:
        raise CliError(f"No se pudo crear la copia en {args.path}: {e}") from None
    print(f"Copia guardada en {args.path}")
    return 0


def cmd_calendar_auth(args: argparse.Namespace) -> int:
    # Runs on the PC: needs no ASSISTANT_* variable, so it never calls _settings().
    with httpx.Client(timeout=20) as http:
        try:
            oauth.run_auth(args.client_secret, http=http)
        except oauth.OAuthError as e:
            raise CliError(str(e)) from None
    return 0


def _num(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _plural(n: int, one: str, many: str) -> str:
    return f"{_num(n)} {one if n == 1 else many}"


def _search_config(settings: Settings) -> SearchConfig | None:
    try:
        return load_search_config(settings.search_config_path, explicit=settings.search_config_explicit)
    except SearchConfigError as e:
        raise CliError(f"Configuración de búsqueda no válida: {e}") from None


def _open_search(settings: Settings) -> sqlite3.Connection:
    if not store.fts5_available():
        raise CliError("La búsqueda no está disponible: este SQLite no tiene FTS5.")
    return store.open_search_db(settings.search_db_path)


def _last_night_line(runs: dict) -> str:
    candidates = [r for r in (runs.get("night"), runs.get("full")) if r]
    if not candidates:
        return "Última noche: ninguna todavía"
    run = max(candidates, key=lambda r: r["id"])
    outcome = run["outcome"] or "en curso"
    detail = (
        f"{_plural(run['files_indexed'] or 0, 'indexado', 'indexados')}, "
        f"{_plural(run['files_removed'] or 0, 'eliminado', 'eliminados')}, "
        f"{_plural(run['errors'] or 0, 'error', 'errores')}"
    )
    return f"Última noche: {run['started_at']}, {outcome} ({detail})"


def _folder_lines(config: SearchConfig, counts: dict) -> list[str]:
    indexed = set(counts["indexed_roots"])
    rows = []
    for f in config.folders:
        available = scanner.root_available(f)
        docs = counts["by_root"].get(f.name, 0)
        if f.name not in indexed:
            tail = "pendiente de la primera indexación nocturna"
        else:
            tail = _plural(docs, "documento", "documentos")
            if not available:
                tail += " (se conservan)"
        rows.append([f.name, f.path.as_posix(), "disponible" if available else "NO disponible", tail])
    widths = [max(len(r[i]) for r in rows) for i in range(3)]
    return [
        "  " + "  ".join(cell.ljust(w) for cell, w in zip(r[:3], widths, strict=True)) + "  " + r[3]
        for r in rows
    ]


def cmd_search_status(_: argparse.Namespace) -> int:
    settings = _settings()
    config = _search_config(settings)
    conn = _open_search(settings)
    try:
        counts = store.status_counts(conn)
    finally:
        conn.close()
    kinds, status = counts["by_kind"], counts["doc_status"]
    print("Búsqueda: activa (FTS5 disponible)")
    if config is None:
        print(f"Documentos: desactivados (no hay {settings.search_config_path.as_posix()})")
    else:
        print(
            f"Documentos: {_num(kinds['doc'])} (ok {_num(status['ok'])}, solo nombre "
            f"{_num(status['name_only'])}, demasiado grandes {_num(status['too_large'])}, "
            f"errores {_num(status['error'])}; recortados {_num(counts['truncated'])})"
        )
    emails, events, queued = _num(kinds["email"]), _num(kinds["event"]), _num(counts["queue"])
    print(f"Correos: {emails} · Eventos: {events} · En cola: {queued}")
    if config is not None:
        print("Carpetas:")
        print("\n".join(_folder_lines(config, counts)))
        print(_last_night_line(counts["last_runs"]))
    print(f"Última conciliación: {counts['last_reconcile_at'] or 'nunca'}")
    pending = counts["full_reindex"] or counts["reindex_now"]
    print(f"Reindexado completo pendiente: {'sí' if pending else 'no'}")
    return 0


def cmd_search_reindex(args: argparse.Namespace) -> int:
    settings = _settings()
    config = _search_config(settings)
    if config is None:
        raise CliError(f"No hay carpetas configuradas en {settings.search_config_path.as_posix()}.")
    conn = _open_search(settings)
    try:
        with db.transaction(conn):
            store.set_meta(conn, "reindex_now" if args.now else "full_reindex", "1")
    finally:
        conn.close()
    if args.now:
        print(
            "Reindexado completo solicitado: el servicio lo empezará en menos de un minuto "
            "(consulta el avance con search-status)."
        )
    else:
        print(
            "Reindexado completo programado para la próxima ventana nocturna "
            f"({config.night_cron or DEFAULT_NIGHT_CRON}, hora de Madrid)."
        )
    return 0


# --- entry point ------------------------------------------------------------------------------------


def _list_name(value: str) -> str:
    if not LIST_NAME_RE.fullmatch(value):
        raise argparse.ArgumentTypeError("nombre de lista no válido (a-z, 0-9, _ y -; máximo 32)")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="assistant-cli", description="Asistente personal")
    sub = parser.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("pair", help="Crea un código de emparejamiento (y su QR) para un dispositivo")
    sp.add_argument("--name", required=True, help="nombre del dispositivo, p. ej. pixel-8")
    sp.set_defaults(func=cmd_pair)
    sub.add_parser("devices", help="Lista los dispositivos").set_defaults(func=cmd_devices)
    rp = sub.add_parser("revoke", help="Revoca un dispositivo activo")
    rp.add_argument("device", help="id o nombre del dispositivo")
    rp.set_defaults(func=cmd_revoke)
    sub.add_parser("migrate", help="Aplica las migraciones pendientes").set_defaults(func=cmd_migrate)
    sub.add_parser("backup", help="Copia de seguridad cifrada ahora").set_defaults(func=cmd_backup)
    lp = sub.add_parser("lists", help="Muestra las listas, o los valores de una")
    lp.add_argument("name", nargs="?", type=_list_name)
    lp.set_defaults(func=cmd_lists)
    sn = sub.add_parser("snapshot", help="Copia consistente (sin cifrar) de la base de datos")
    sn.add_argument(
        "--if-exists", action="store_true", help="si aún no hay base de datos, no hace nada (sale con 0)"
    )
    sn.add_argument("path")
    sn.set_defaults(func=cmd_snapshot)
    ca = sub.add_parser(
        "calendar-auth",
        help="Autoriza el acceso de solo lectura a Google Calendar (se ejecuta en el PC)",
    )
    ca.add_argument(
        "--client-secret",
        required=True,
        type=Path,
        help="JSON del cliente OAuth «App de escritorio» descargado de Google Cloud",
    )
    ca.set_defaults(func=cmd_calendar_auth)
    sub.add_parser("search-status", help="Estado del índice de búsqueda").set_defaults(func=cmd_search_status)
    ri = sub.add_parser("search-reindex", help="Reindexa todos los documentos")
    ri.add_argument(
        "--now", action="store_true", help="empieza en menos de un minuto en vez de esperar a la noche"
    )
    ri.set_defaults(func=cmd_search_reindex)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (CliError, db.SchemaTooNewError) as e:
        print(str(e), file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError, OverflowError) as e:
        print(f"Error: no se pudo completar la operación ({type(e).__name__}: {e}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
