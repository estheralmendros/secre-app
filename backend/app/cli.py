"""Command line: pair | devices | revoke | migrate | backup | lists | snapshot.

``python -m app.cli <command>``. Output is Spanish; exit 0 on success, 1 on failure, 2 on usage errors."""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

import segno

from app import auth, db
from app.config import Settings
from app.timeutil import MADRID, parse_iso, utcnow

LIST_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class CliError(Exception):
    """A failure to report on stderr (exit 1)."""


def _settings() -> Settings:
    try:
        return Settings.from_env()
    except ValueError as e:
        raise CliError(str(e)) from None


def _connect() -> sqlite3.Connection:
    path = _settings().db_path
    db.check_schema_file(path)  # before connect(), which would switch the file to WAL
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(path)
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
    path = _settings().db_path
    db.check_schema_file(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = db.connect(path)
    try:
        applied = db.migrate(conn)
    finally:
        conn.close()
    print(f"Migraciones aplicadas: {applied or 'ninguna (al día)'}")
    return 0


def cmd_backup(_: argparse.Namespace) -> int:
    # backup.run_backup belongs to prd2 (section 8); until it exists the command only reports that.
    print("La copia de seguridad cifrada todavía no está disponible en esta versión.", file=sys.stderr)
    return 1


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
    if not source.exists():
        raise CliError(f"No existe la base de datos {source}")
    target = Path(args.path)
    tmp = target.with_name(target.name + ".tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(source)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)  # consistent online copy, safe while the service writes
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("la copia no supera integrity_check")
            finally:
                dst.close()
        finally:
            src.close()
        os.replace(tmp, target)
    except (sqlite3.Error, OSError) as e:
        tmp.unlink(missing_ok=True)
        raise CliError(f"No se pudo crear la copia en {args.path}: {e}") from None
    print(f"Copia guardada en {args.path}")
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
    sn.add_argument("path")
    sn.set_defaults(func=cmd_snapshot)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (CliError, db.SchemaTooNewError) as e:
        print(str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
