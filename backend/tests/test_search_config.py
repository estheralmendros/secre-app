"""Search file loader (specs/local-search/prd.md "Configuration")."""

import dataclasses
import hashlib
import logging
import os
import subprocess
from pathlib import Path

import pytest

from app.main import create_app
from app.search import config as sc
from app.search.config import (
    DEFAULT_EXTENSIONS,
    DEFAULT_NIGHT_CRON,
    FORBIDDEN_ROOTS,
    Folder,
    Limits,
    SearchConfig,
    SearchConfigError,
    folder_resolves_allowed,
    load_search_config,
    path_allowed,
)

MINIMAL = """\
folders:
  - name: notas
    path: /srv/docs/notas
"""


def write(tmp_path, text, name="search.yml") -> Path:
    path = tmp_path / name
    path.write_bytes(text.encode("utf-8"))
    return path


def load(tmp_path, text, **kw):
    kw.setdefault("explicit", False)
    return load_search_config(write(tmp_path, text), **kw)


def folders_text(*entries: tuple[str, str]) -> str:
    return "folders:\n" + "".join(f"  - name: {n}\n    path: {p}\n" for n, p in entries)


def test_valid_file_fills_defaults(tmp_path):
    c = load(
        tmp_path,
        'folders:\n  - name: notas\n    path: /srv/docs/notas/\n    ignore: ["borradores/*", "*.tmp"]\n'
        "  - name: trabajo\n    path: /mnt/usb/trabajo\n",
    )
    assert isinstance(c, SearchConfig)
    assert [f.name for f in c.folders] == ["notas", "trabajo"]
    assert c.folder("notas") == Folder("notas", Path("/srv/docs/notas"), ("borradores/*", "*.tmp"))
    assert c.folder("trabajo").ignore == ()
    assert c.folder("nope") is None
    assert c.extensions == frozenset(DEFAULT_EXTENSIONS)
    assert c.limits == Limits(20, 1024, 200, 2, 256)
    assert c.night_cron == DEFAULT_NIGHT_CRON == "30 2 * * *"


def test_explicit_values(tmp_path):
    c = load(
        tmp_path,
        MINIMAL + "extensions: [md, PDF]\nlimits: {max_file_mb: 10, max_text_kb: 64, pdf_max_pages: 5, "
        "live_max_mb: 0, indexer_as_mb: 512}\nnight_cron: '0 3 * * mon'\n",
    )
    assert c.extensions == frozenset({"md", "pdf"})
    assert c.limits == Limits(10, 64, 5, 0, 512)
    assert c.night_cron == "0 3 * * mon"


def test_source_sha256_is_the_hash_of_the_bytes(tmp_path):
    path = write(tmp_path, MINIMAL)
    c = load_search_config(path, explicit=True)
    assert c.source_sha256 == hashlib.sha256(path.read_bytes()).hexdigest()


def test_disabled_cases(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    assert load_search_config(None, explicit=False) is None
    assert load_search_config(tmp_path / "missing.yml", explicit=False) is None
    assert "search documents disabled" in caplog.text
    assert load(tmp_path, "") is None
    assert load(tmp_path, "# only comments\n") is None


def test_missing_and_explicit_is_an_error(tmp_path):
    with pytest.raises(SearchConfigError, match="missing.yml"):
        load_search_config(tmp_path / "missing.yml", explicit=True)


def test_unreadable_file_is_an_error(tmp_path, monkeypatch):
    path = write(tmp_path, MINIMAL)
    real = Path.open

    def deny(self, *a, **k):
        if self == path:
            raise PermissionError(13, "Permission denied")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "open", deny)
    with pytest.raises(SearchConfigError, match="search.yml"):
        load_search_config(path, explicit=False)


def test_yaml_error_never_quotes_the_source(tmp_path):
    with pytest.raises(SearchConfigError) as exc:
        load(tmp_path, "folders: [secret-token-xyz\n  - : :\n")
    assert "secret-token-xyz" not in str(exc.value)
    assert "invalid YAML" in str(exc.value)


def test_not_a_mapping_and_not_utf8(tmp_path):
    with pytest.raises(SearchConfigError, match="mapping"):
        load(tmp_path, "- a\n- b\n")
    path = tmp_path / "bin.yml"
    path.write_bytes(b"\xff\xfe\x00")
    with pytest.raises(SearchConfigError, match="UTF-8"):
        load_search_config(path, explicit=False)


@pytest.mark.parametrize(
    "text, fragment",
    [
        (MINIMAL + "bogus: 1\n", "unknown key 'bogus'"),
        ("folders:\n  - name: a\n    path: /srv/a\n    color: red\n", "unknown key 'color'"),
        (MINIMAL + "limits: {nope: 1}\n", "unknown key 'nope'"),
        ("extensions: [md]\n", "folders"),
        ("folders: []\n", "folders"),
        (MINIMAL + "extensions: [odt]\n", "extensions"),
        (MINIMAL + "extensions: []\n", "extensions"),
        (MINIMAL + "limits: {max_file_mb: 0}\n", "max_file_mb"),
        (MINIMAL + "limits: {max_file_mb: 201}\n", "max_file_mb"),
        (MINIMAL + "limits: {max_text_kb: 63}\n", "max_text_kb"),
        (MINIMAL + "limits: {pdf_max_pages: 1001}\n", "pdf_max_pages"),
        (MINIMAL + "limits: {max_file_mb: 5, live_max_mb: 6}\n", "live_max_mb"),
        (MINIMAL + "limits: {indexer_as_mb: 64}\n", "indexer_as_mb"),
        (MINIMAL + "limits: {max_file_mb: true}\n", "max_file_mb"),
        (MINIMAL + "night_cron: '61 * * * *'\n", "night_cron"),
        (MINIMAL + "night_cron: 5\n", "night_cron"),
        ("folders:\n  - name: Bad_Name\n    path: /srv/a\n", "Bad_Name"),
        ("folders:\n  - path: /srv/a\n", "name"),
        ("folders:\n  - name: a\n", "path"),
        ("folders:\n  - name: a\n    path: /srv/a\n    ignore: [1]\n", "ignore"),
        (folders_text(("a", "/srv/a"), ("a", "/srv/b")), "duplicate"),
        (folders_text(("a", "/srv/docs"), ("b", "/srv/docs/notas")), "nested"),
        (folders_text(("a", "/srv/docs/notas"), ("b", "/srv/docs")), "nested"),
        (folders_text(("a", "/srv/docs"), ("b", "/srv/docs/")), "nested"),
        (folders_text(*[(f"f{i}", f"/srv/f{i}") for i in range(21)]), "folders"),
    ],
)
def test_invalid_files(tmp_path, text, fragment):
    with pytest.raises(SearchConfigError, match=fragment):
        load(tmp_path, text)


@pytest.mark.parametrize(
    "bad",
    ["/home/esther/docs", "/root/x", "/var/lib/assistant/x", "/etc/assistant", "/opt/bank/x", "relative",
     "/srv/a b", "/srv/../etc", "/", "/etc", "/var", "/var/lib", "/opt", "/run"],
)  # fmt: skip
def test_forbidden_paths_name_the_folder(tmp_path, bad):
    with pytest.raises(SearchConfigError, match="notas") as exc:
        load(tmp_path, folders_text(("notas", f"'{bad}'")))
    assert "search.yml" in str(exc.value)


@pytest.mark.parametrize(
    "path, allowed",
    [
        ("/srv", True), ("/mnt/usb/trabajo", True), ("/srv/varios", True), ("/srv/docs", True),
        ("/", False), ("/etc", False), ("/var", False), ("/var/lib", False), ("/opt", False),
        ("/run", False), ("/run/user", False), ("/run/user/1000", False), ("/home", False),
        ("/home/x", False), ("/proc/1", False), ("/sys", False), ("/dev/shm", False),
        ("/etc/assistant", False), ("/var/lib/bank", False), ("/var/lib/assistant/x", False),
        ("/opt/bank", False),
        ("/tmp/x", False), ("/var/tmp", False), ("/tmpx", True), ("/etc/bankx", True), ("/etc/ssl", True),
        ("relative", False), ("", False), ("/srv/a b", False), ("/srv/../etc", False),
        ("/srv/./a", False), ("/srv//a", False), ("/srv/ñ", False), ("/srv/a\n", False),
    ],
)  # fmt: skip
def test_path_allowed_table(path, allowed):
    assert path_allowed(path) is allowed


def test_forbidden_roots_constant():
    assert "/etc/assistant" in FORBIDDEN_ROOTS and "/var/lib/bank" in FORBIDDEN_ROOTS
    assert len(FORBIDDEN_ROOTS) == 13


def _link_dir(link: Path, target: Path) -> bool:
    """Symlink (a junction on Windows without symlink rights); False when neither can be made."""
    try:
        link.symlink_to(target, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        return done.returncode == 0
    return False


def test_symlink_into_a_forbidden_root_is_refused(tmp_path, monkeypatch):
    secret = tmp_path / "forbidden"
    secret.mkdir()
    monkeypatch.setattr(sc, "FORBIDDEN_ROOTS", (secret.as_posix(),))
    link = tmp_path / "docs"
    if not _link_dir(link, secret):
        pytest.skip("symlinks unavailable")
    folder = Folder("docs", link, ())
    assert folder_resolves_allowed(folder) is False
    # the temp path is not a valid POSIX path on every OS: skip only the shape check
    monkeypatch.setattr(sc, "_well_formed", lambda path: True)
    with pytest.raises(SearchConfigError) as exc:
        load(tmp_path, folders_text(("docs", f"'{link.as_posix()}'")))
    assert "docs" in str(exc.value)
    assert os.path.realpath(secret) in str(exc.value) and link.as_posix() in str(exc.value)


def test_missing_folder_path_is_allowed(tmp_path):
    assert folder_resolves_allowed(Folder("x", Path("/srv/does-not-exist-xyz"), ())) is True
    assert load(tmp_path, MINIMAL) is not None


# --- create_app wiring ---------------------------------------------------------------------------------


def test_create_app_stores_the_config(settings):
    path = write(settings.db_path.parent, MINIMAL)
    app = create_app(dataclasses.replace(settings, search_config_path=path))
    assert app.state.search_config.folder("notas") is not None


def test_create_app_without_a_search_file_stores_none(settings):
    assert create_app(settings).state.search_config is None


def test_create_app_raises_on_an_invalid_file(settings):
    path = write(settings.db_path.parent, MINIMAL + "limits: {indexer_as_mb: 64}\n")
    with pytest.raises(SearchConfigError, match="indexer_as_mb"):
        create_app(dataclasses.replace(settings, search_config_path=path))


def test_create_app_with_a_missing_explicit_file_raises(settings, tmp_path):
    s = dataclasses.replace(settings, search_config_path=tmp_path / "nope.yml", search_config_explicit=True)
    with pytest.raises(SearchConfigError):
        create_app(s)


EXAMPLE = Path(__file__).resolve().parents[2] / "deploy" / "search.yml.example"


def _uncommented(text: str) -> str:
    """The example with the ``# `` prefix removed from the key lines (everything after the header prose)."""
    head, sep, keys = text.partition("\n#\n")
    assert sep, "header and key lines are separated by a bare '#' line"
    return "\n".join(line[2:] if line.startswith("# ") else line for line in keys.splitlines()) + "\n"


def test_search_yml_example_is_disabled_as_shipped(tmp_path):
    target = tmp_path / "search.yml"
    target.write_bytes(EXAMPLE.read_bytes())
    assert load_search_config(target, explicit=True) is None


def test_search_yml_example_states_block_style_is_required():
    head = EXAMPLE.read_text(encoding="utf-8").partition("\n#\n")[0].lower()
    assert "estilo de bloque" in head
    assert "{name:" in head  # names the flow form that setup_assistant.sh refuses


def test_search_yml_example_uncommented_is_valid(tmp_path):
    text = _uncommented(EXAMPLE.read_text(encoding="utf-8"))
    target = tmp_path / "search.yml"
    target.write_text(text, encoding="utf-8")
    cfg = load_search_config(target, explicit=True)
    assert cfg is not None
    assert [f.name for f in cfg.folders] == ["notas", "trabajo"]
    assert cfg.folders[0].ignore == ("borradores/*", "*.tmp", "~$*")
    assert cfg.extensions == frozenset(DEFAULT_EXTENSIONS)
    assert cfg.limits == Limits()
    assert cfg.night_cron == DEFAULT_NIGHT_CRON


def test_folders_nested_through_a_symlink_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(sc, "_well_formed", lambda path: True)
    real = tmp_path / "a"
    (real / "sub").mkdir(parents=True)
    link = tmp_path / "b"
    if not _link_dir(link, real / "sub"):
        pytest.skip("symlinks unavailable")
    with pytest.raises(SearchConfigError, match="nested"):
        load(tmp_path, folders_text(("a", f"'{real.as_posix()}'"), ("b", f"'{link.as_posix()}'")))
    with pytest.raises(SearchConfigError, match="nested"):
        load(tmp_path, folders_text(("b", f"'{link.as_posix()}'"), ("a", f"'{real.as_posix()}'")))
