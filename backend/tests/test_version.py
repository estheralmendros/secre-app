import re
from pathlib import Path

import app


def test_version_comes_from_version_txt():
    expected = (Path(app.__file__).resolve().parents[2] / "version.txt").read_text().strip()
    assert app.__version__ == expected
    assert re.fullmatch(r"\d+\.\d+\.\d+", expected)


def test_missing_version_file_gives_placeholder(tmp_path):
    assert app.read_version(tmp_path / "nope.txt") == "0.0.0+unknown"


def test_changelog_has_an_entry_for_the_current_version():
    root = Path(app.__file__).resolve().parents[2]
    version = (root / "version.txt").read_text().strip()
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## \[?{re.escape(version)}\]?(\s|$)", changelog, re.MULTILINE)
