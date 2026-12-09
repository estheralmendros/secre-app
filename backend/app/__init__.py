"""Assistant core platform backend."""

from pathlib import Path

# The app's single version source: version.txt at the repo root, deployed next to the backend
# (/opt/assistant/version.txt beside /opt/assistant/backend on the Pi).
VERSION_FILE = Path(__file__).resolve().parents[2] / "version.txt"


def read_version(path: Path = VERSION_FILE) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0+unknown"


__version__ = read_version()
