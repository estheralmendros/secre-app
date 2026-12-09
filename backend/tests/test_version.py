from pathlib import Path

import app


def test_version_comes_from_version_txt():
    expected = (Path(app.__file__).resolve().parents[2] / "version.txt").read_text().strip()
    assert app.__version__ == expected == "0.1.0"


def test_missing_version_file_gives_placeholder(tmp_path):
    assert app.read_version(tmp_path / "nope.txt") == "0.0.0+unknown"
