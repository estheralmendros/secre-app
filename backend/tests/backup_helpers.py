"""A fake ``age`` executable for backup tests; works on Windows and POSIX.

``install_fake_age(tmp_path, monkeypatch)`` writes ``fake_age.py`` and a launcher named ``age`` (``age.cmd``
on Windows, an executable script with a ``#!`` line elsewhere) into a directory put first on ``PATH``.
The fake reads ``-r <recipient>``, copies stdin to stdout as ``AGE:<recipient>\\n`` + the plaintext, and
obeys environment variables: ``FAKE_AGE_FAIL=1`` exits 1 with a message on stderr; ``FAKE_AGE_WATCH=<dir>``
appends a listing of that directory to ``FAKE_AGE_LOG`` (to see what exists while a backup runs)."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

FAKE_AGE = """\
import os, sys
if os.environ.get("FAKE_AGE_FAIL"):
    sys.stderr.write("age: fake failure\\n")
    sys.exit(1)
args = sys.argv[1:]
recipient = args[args.index("-r") + 1]
watch = os.environ.get("FAKE_AGE_WATCH")
if watch:
    with open(os.environ["FAKE_AGE_LOG"], "a", encoding="utf-8") as log:
        log.write(" ".join(sorted(os.listdir(watch))) + "\\n")
out = sys.stdout.buffer
out.write(b"AGE:" + recipient.encode() + b"\\n")
while True:
    chunk = sys.stdin.buffer.read(65536)
    if not chunk:
        break
    out.write(chunk)
out.flush()
"""


def install_fake_age(tmp_path: Path, monkeypatch) -> Path:
    bin_dir = tmp_path / "fakebin"
    bin_dir.mkdir()
    script = bin_dir / "fake_age.py"
    script.write_text(FAKE_AGE, encoding="utf-8")
    if os.name == "nt":
        (bin_dir / "age.cmd").write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        launcher = bin_dir / "age"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        launcher.chmod(launcher.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return bin_dir
