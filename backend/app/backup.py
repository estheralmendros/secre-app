"""Encrypted nightly backup (prd2 section 8) and the plain online ``snapshot``.

``run_backup`` copies the database to the backup disk (never the SD card), streams a tar of it plus the
rules directory into ``age -r <recipient>`` (subprocess, no shell) and keeps the newest 14 archives.

Locking: ``fcntl.flock`` on POSIX; the development PC runs Windows, where ``fcntl`` does not exist, so
``msvcrt.locking`` (one byte, non-blocking, polled) is used there. Both are exclusive per open file, so two
runs in one process or in two processes serialise the same way."""

from __future__ import annotations

import contextlib
import datetime as dt
import errno
import logging
import os
import shutil
import sqlite3
import subprocess
import tarfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path

from app.config import Settings

log = logging.getLogger(__name__)

KEEP = 14
LOCK_WAIT_S = 600.0
LOCK_POLL_S = 0.5
ARCHIVE_GLOB = "assistant-*.tar.age"
STAGING = ".staging"


class BackupError(Exception):
    """A backup that cannot or did not run. ``message`` is English (logs); ``message_es`` is for people."""

    def __init__(self, message: str, message_es: str | None = None):
        super().__init__(message)
        self.message = message
        self.message_es = message_es or message


def _st_dev(path: Path) -> int:
    return os.stat(path).st_dev


# --- snapshot -----------------------------------------------------------------------------------------


def snapshot(db_path: Path, dest: Path) -> None:
    """Consistent online copy of the database (safe while the service writes), integrity checked, moved
    into place atomically. Raises ``sqlite3.Error`` / ``OSError``; ``dest`` is untouched on failure."""
    db_path, dest = Path(db_path), Path(dest)
    if not db_path.exists():
        raise FileNotFoundError(f"No existe la base de datos {db_path}")
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(db_path)
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
                if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("la copia no supera integrity_check")
            finally:
                dst.close()
        finally:
            src.close()
        os.replace(tmp, dest)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


# --- locking ------------------------------------------------------------------------------------------


def _try_lock(fh) -> bool:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl

    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(fh) -> None:
    if os.name == "nt":
        import msvcrt

        fh.seek(0)
        with contextlib.suppress(OSError):
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def _exclusive_lock(path: Path, wait_s: float, poll_s: float) -> Iterator[None]:
    fh = open(path, "a+b")  # noqa: SIM115 - closed in the finally below
    try:
        deadline = time.monotonic() + wait_s
        while not _try_lock(fh):
            if time.monotonic() >= deadline:
                raise BackupError("another backup is running", "Ya hay otra copia de seguridad en curso")
            time.sleep(poll_s)
        try:
            yield
        finally:
            _unlock(fh)
    finally:
        fh.close()


# --- run_backup ---------------------------------------------------------------------------------------


def _check_target(settings: Settings, st_dev: Callable[[Path], int]) -> tuple[Path, str]:
    if settings.backup_dir is None or not settings.backup_recipient:
        raise BackupError(
            "backup is not configured (ASSISTANT_BACKUP_DIR and ASSISTANT_BACKUP_RECIPIENT)",
            "La copia de seguridad no está configurada (ASSISTANT_BACKUP_DIR y ASSISTANT_BACKUP_RECIPIENT)",
        )
    backup_dir = settings.backup_dir
    missing = BackupError(
        "backup dir missing or not mounted",
        "La carpeta de copias no existe o el disco no está montado",
    )
    try:
        if not backup_dir.is_dir() or st_dev(backup_dir) == st_dev(settings.db_path):
            raise missing  # same filesystem as the DB: the disk is not mounted (never use the SD card)
    except OSError:
        raise missing from None
    return backup_dir, settings.backup_recipient


def _not_writable() -> BackupError:
    return BackupError(
        "backup dir not writable by the service; re-run setup_assistant.sh after changing "
        "ASSISTANT_BACKUP_DIR",
        "El servicio no puede escribir en la carpeta de copias; vuelve a ejecutar setup_assistant.sh "
        "después de cambiar ASSISTANT_BACKUP_DIR",
    )


def _clear_staging(staging: Path) -> None:
    for entry in staging.iterdir():
        if entry.name != ".lock":
            with contextlib.suppress(OSError):
                if entry.is_dir():
                    shutil.rmtree(entry)
                else:
                    entry.unlink()


def _encrypt(snapshot_path: Path, rules_dir: Path, recipient: str, partial: Path) -> None:
    age = shutil.which("age")  # resolves age.exe/.cmd on Windows too, without a shell
    if age is None:
        raise BackupError("age is not installed", "No está instalado age (cifrado de copias)")
    with open(partial, "wb") as out:
        proc = subprocess.Popen(  # noqa: S603 - argument list, no shell
            [age, "-r", recipient], stdin=subprocess.PIPE, stdout=out, stderr=subprocess.PIPE
        )
        tar_error: Exception | None = None
        try:
            with tarfile.open(fileobj=proc.stdin, mode="w|") as tar:
                tar.add(snapshot_path, arcname="assistant.db")
                if rules_dir.is_dir():
                    tar.add(rules_dir, arcname="rules")
        except (OSError, tarfile.TarError) as exc:  # age died early (broken pipe) or a file vanished
            tar_error = exc
        finally:
            with contextlib.suppress(OSError):
                proc.stdin.close()
        stderr = proc.stderr.read().decode("utf-8", "replace").strip()
        proc.stderr.close()
        code = proc.wait()
        if code != 0:
            raise BackupError(f"age failed (exit {code}): {stderr}"[:300], f"age falló (código {code})")
        if tar_error is not None:
            raise BackupError(f"archiving failed: {tar_error}", "No se pudo crear el archivo de la copia")
        out.flush()
        os.fsync(out.fileno())


def _fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    with contextlib.suppress(OSError):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _rotate(backup_dir: Path) -> None:
    archives = sorted(backup_dir.glob(ARCHIVE_GLOB), key=lambda p: p.name)
    stale = archives[:-KEEP] + list(backup_dir.glob(ARCHIVE_GLOB + ".partial"))
    for path in stale:
        try:
            path.unlink()
        except OSError as exc:
            log.warning("could not delete old backup %s: %s", path, exc)


def run_backup(
    settings: Settings,
    now: dt.datetime,
    *,
    st_dev: Callable[[Path], int] | None = None,
    lock_wait_s: float = LOCK_WAIT_S,
    lock_poll_s: float = LOCK_POLL_S,
) -> Path:
    """Write ``<backup_dir>/assistant-<YYYYmmddTHHMMSSZ>.tar.age`` and return its path.

    ``st_dev`` is injectable so tests can fake "a different filesystem". Raises ``BackupError``."""
    backup_dir, recipient = _check_target(settings, st_dev or _st_dev)
    stamp = now.astimezone(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    staging = backup_dir / STAGING
    final = backup_dir / f"assistant-{stamp}.tar.age"
    partial = final.with_name(final.name + ".partial")
    try:
        staging.mkdir(exist_ok=True)
        with _exclusive_lock(staging / ".lock", lock_wait_s, lock_poll_s):
            try:
                _clear_staging(staging)  # leftovers of an interrupted run; safe because we hold the lock
                staged_db = staging / f"backup-{stamp}.db"
                snapshot(settings.db_path, staged_db)
                _encrypt(staged_db, settings.rules_dir, recipient, partial)
                os.replace(partial, final)
                _fsync_dir(backup_dir)
                _rotate(backup_dir)
            finally:
                partial.unlink(missing_ok=True)
                _clear_staging(staging)
        return final
    except BackupError:
        raise
    except OSError as exc:
        if isinstance(exc, PermissionError) or exc.errno in (errno.EACCES, errno.EROFS):
            raise _not_writable() from None
        raise BackupError(f"backup failed: {exc}", "No se pudo completar la copia de seguridad") from None
    except sqlite3.Error as exc:
        raise BackupError(f"backup failed: {exc}", "No se pudo completar la copia de seguridad") from None
