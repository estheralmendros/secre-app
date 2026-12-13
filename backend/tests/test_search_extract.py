"""extract.py: text and title from md/txt/pdf/docx files, with hard size bounds."""

from __future__ import annotations

import random
import zipfile
from pathlib import Path

import pytest

from app.search.config import Limits
from app.search.extract import ExtractError, extract, kind_for
from tests.search_fixtures import make_docx, make_pdf

LIMITS = Limits()


def write(tmp_path: Path, name: str, data: bytes | str) -> Path:
    p = tmp_path / name
    p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return p


def test_kind_for():
    assert kind_for(Path("A.PDF"), frozenset({"pdf"})) == "pdf"
    assert kind_for(Path("a.markdown"), frozenset({"markdown", "md"})) == "md"
    assert kind_for(Path("a.odt"), frozenset({"pdf", "txt"})) is None
    assert kind_for(Path("a.txt"), frozenset({"pdf"})) is None
    assert kind_for(Path("noext"), frozenset({"pdf"})) is None


def test_kind_for_md_covers_markdown_suffix():
    assert kind_for(Path("a.markdown"), frozenset({"md"})) == "md"
    assert kind_for(Path("a.md"), frozenset({"md"})) == "md"
    assert kind_for(Path("a.markdown"), frozenset({"markdown"})) == "md"
    assert kind_for(Path("a.md"), frozenset({"markdown"})) is None
    assert kind_for(Path("a.markdown"), frozenset({"txt"})) is None


def test_md_title_from_heading_with_closing_hashes(tmp_path):
    p = write(tmp_path, "n.md", "texto previo\n\n## Acta de la reunión ##\n\ncuerpo\n")
    r = extract(p, "md", LIMITS)
    assert r.title == "Acta de la reunión"
    assert "cuerpo" in r.text
    assert not r.truncated


def test_md_heading_in_fence_ignored_and_fallback_to_name(tmp_path):
    p = write(tmp_path, "nota.md", "```\n# x\n```\nsin titulo\n")
    assert extract(p, "md", LIMITS).title == "nota.md"


def test_md_heading_after_fifty_lines_ignored(tmp_path):
    p = write(tmp_path, "late.md", "\n".join(["linea"] * 60) + "\n# tarde\n")
    assert extract(p, "md", LIMITS).title == "late.md"


def test_txt_utf8_bom(tmp_path):
    p = write(tmp_path, "a.txt", b"\xef\xbb\xbfreuni\xc3\xb3n")
    r = extract(p, "txt", LIMITS)
    assert r.text == "reunión"
    assert r.title == "a.txt"


def test_txt_cp1252(tmp_path):
    p = write(tmp_path, "a.txt", b"reuni\xf3n")
    assert extract(p, "txt", LIMITS).text == "reunión"


def test_txt_control_chars_removed_and_newlines_normalized(tmp_path):
    p = write(tmp_path, "a.txt", b"a\x00b\x02c\x03d\x7fe\r\nf\rg\n\n\n\n\nh\ti")
    r = extract(p, "txt", LIMITS)
    assert r.text == "abcde\nf\ng\n\n\nh\ti"


def test_cap_never_splits_multibyte(tmp_path):
    p = write(tmp_path, "big.txt", "é" * (3 * 1024 * 1024 // 2))  # 3 MiB
    r = extract(p, "txt", Limits(max_text_kb=1024))
    assert r.truncated
    assert len(r.text.encode("utf-8")) == 1024 * 1024
    r2 = extract(write(tmp_path, "odd.txt", "a" + "é" * 600000), "txt", Limits(max_text_kb=64 * 1))
    assert r2.truncated
    assert len(r2.text.encode("utf-8")) <= 64 * 1024
    assert "�" not in r2.text


def test_title_collapsed_and_limited(tmp_path):
    p = write(tmp_path, "t.md", "#   " + "palabra   " * 100 + "\n")
    t = extract(p, "md", LIMITS).title
    assert len(t) <= 300
    assert "  " not in t


def test_missing_file_is_extract_error(tmp_path):
    with pytest.raises(ExtractError):
        extract(tmp_path / "nope.txt", "txt", LIMITS)


def test_pdf_title_and_text(tmp_path):
    p = make_pdf(tmp_path / "a.pdf", ["Hola caldera", "segunda pagina"], title="Mi informe")
    r = extract(p, "pdf", LIMITS)
    assert r.title == "Mi informe"
    assert "Hola caldera" in r.text and "segunda pagina" in r.text
    assert not r.truncated


def test_pdf_page_limit(tmp_path):
    p = make_pdf(tmp_path / "a.pdf", [f"pagina{i}" for i in range(1, 6)], title="T")
    r = extract(p, "pdf", Limits(pdf_max_pages=2))
    assert "pagina1" in r.text and "pagina2" in r.text and "pagina3" not in r.text
    assert r.truncated


def test_pdf_title_falls_back_to_first_line_then_name(tmp_path):
    p = make_pdf(tmp_path / "a.pdf", ["Primera linea", "otra"])
    assert extract(p, "pdf", LIMITS).title == "Primera linea"
    empty = make_pdf(tmp_path / "empty.pdf", [""])
    assert extract(empty, "pdf", LIMITS).title == "empty.pdf"


def test_pdf_encrypted(tmp_path):
    p = make_pdf(tmp_path / "e.pdf", ["secreto"], encrypt="clave")
    with pytest.raises(ExtractError, match="encrypted"):
        extract(p, "pdf", LIMITS)


def test_pdf_random_bytes(tmp_path):
    p = write(tmp_path, "x.pdf", bytes(range(256)) * 10)
    with pytest.raises(ExtractError) as ei:
        extract(p, "pdf", LIMITS)
    assert len(str(ei.value)) <= 200


def test_docx_paragraphs_tabs_breaks_and_title(tmp_path):
    p = make_docx(tmp_path / "a.docx", ["uno\tdos", "tres\ncuatro", "cinco"], title="Contrato")
    r = extract(p, "docx", LIMITS)
    assert r.title == "Contrato"
    assert r.text == "uno\tdos\ntres\ncuatro\ncinco\n"
    assert not r.truncated


def test_docx_title_fallback(tmp_path):
    p = make_docx(tmp_path / "a.docx", ["x"])
    assert extract(p, "docx", LIMITS).title == "a.docx"


def test_docx_dtd_refused(tmp_path):
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><w:document/>'
    p = tmp_path / "d.docx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("word/document.xml", bomb)
    with pytest.raises(ExtractError, match="docx with DTD"):
        extract(p, "docx", LIMITS)


def test_docx_zip_bomb_refused_without_inflating(tmp_path, monkeypatch):
    p = tmp_path / "b.docx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        with zf.open("word/document.xml", "w", force_zip64=True) as out:
            chunk = b" " * (1024 * 1024)
            for _ in range(60):
                out.write(chunk)
    reads = []
    real = zipfile.ZipExtFile.read

    def spy(self, n=-1):
        reads.append(n)
        return real(self, n)

    monkeypatch.setattr(zipfile.ZipExtFile, "read", spy)
    with pytest.raises(ExtractError, match="docx too large"):
        extract(p, "docx", LIMITS)
    assert not reads


def test_docx_high_ratio_refused(tmp_path):
    p = tmp_path / "r.docx"
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"<w:document>" + b" " * (5 * 1024 * 1024) + b"</w:document>")
    with pytest.raises(ExtractError, match="docx too large"):
        extract(p, "docx", LIMITS)


def test_docx_not_a_zip_and_missing_document(tmp_path):
    p = write(tmp_path, "n.docx", b"no soy un zip")
    with pytest.raises(ExtractError, match="not a docx"):
        extract(p, "docx", LIMITS)
    q = tmp_path / "m.docx"
    with zipfile.ZipFile(q, "w") as zf:
        zf.writestr("other.xml", "<a/>")
    with pytest.raises(ExtractError, match="no document.xml"):
        extract(q, "docx", LIMITS)


def test_docx_malformed_xml_is_extract_error(tmp_path):
    q = tmp_path / "m.docx"
    with zipfile.ZipFile(q, "w") as zf:
        zf.writestr("word/document.xml", "<w:document><w:p>")
        zf.writestr("word/document.xml.bak", "x")
    with pytest.raises(ExtractError):
        extract(q, "docx", LIMITS)


def test_docx_text_capped(tmp_path):
    rng = random.Random(7)
    words = ["".join(rng.choice("abcdefghijklmnop") for _ in range(6)) for _ in range(20000)]
    p = make_docx(tmp_path / "c.docx", [" ".join(words[i : i + 1000]) for i in range(0, 20000, 1000)])
    r = extract(p, "docx", Limits(max_text_kb=64))
    assert r.truncated
    assert len(r.text.encode("utf-8")) <= 64 * 1024


def _patch_flag(path: Path, bit: int) -> None:
    data = path.read_bytes()
    out = bytearray(data)
    for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = 0
        while (i := data.find(sig, i)) != -1:
            out[i + off] |= bit
            i += 4
    path.write_bytes(bytes(out))


def test_docx_corrupt_deflate_is_extract_error(tmp_path):
    p = tmp_path / "c.docx"
    rng = random.Random(3)
    words = " ".join("".join(rng.choice("abcdefghij") for _ in range(7)) for _ in range(3000))
    with zipfile.ZipFile(p, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", f"<w:document><w:p>{words}</w:p></w:document>")
    data = bytearray(p.read_bytes())
    start = 30 + len("word/document.xml") + 200
    for i in range(start, start + 60):
        data[i] ^= 0xFF
    p.write_bytes(bytes(data))
    with pytest.raises(ExtractError):
        extract(p, "docx", LIMITS)


def test_docx_encrypted_member_is_extract_error(tmp_path):
    p = make_docx(tmp_path / "e.docx", ["x"])
    _patch_flag(p, 0x1)
    with pytest.raises(ExtractError):
        extract(p, "docx", LIMITS)


def test_pdf_unexpected_builtin_error_is_extract_error(tmp_path, monkeypatch):
    import pypdf

    p = make_pdf(tmp_path / "a.pdf", ["x"])

    def boom(*a, **k):
        raise IndexError("list index out of range")

    monkeypatch.setattr(pypdf, "PdfReader", boom)
    with pytest.raises(ExtractError, match="IndexError"):
        extract(p, "pdf", LIMITS)


def test_memory_error_still_propagates(tmp_path, monkeypatch):
    import pypdf

    p = make_pdf(tmp_path / "a.pdf", ["x"])

    def boom(*a, **k):
        raise MemoryError

    monkeypatch.setattr(pypdf, "PdfReader", boom)
    with pytest.raises(MemoryError):
        extract(p, "pdf", LIMITS)


def test_pdf_title_control_chars_stripped(tmp_path):
    p = make_pdf(tmp_path / "a.pdf", ["texto"], title="Mi \x02informe\x03")
    assert extract(p, "pdf", LIMITS).title == "Mi informe"


def test_docx_title_control_chars_stripped(tmp_path):
    p = make_docx(tmp_path / "a.docx", ["texto"], title="Con\x7ftrato")
    assert extract(p, "docx", LIMITS).title == "Contrato"


def test_file_name_title_control_chars_stripped():
    from app.search.extract import _title

    assert _title(None, Path("a\x02b.txt")) == "ab.txt"


@pytest.mark.parametrize("encoding", ["utf-16", "utf-16-le", "utf-32"])
def test_docx_utf16_dtd_refused(tmp_path, encoding):
    xml = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><w:document/>'
    p = tmp_path / "u.docx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("word/document.xml", xml.encode(encoding))
    with pytest.raises(ExtractError, match="docx with DTD"):
        extract(p, "docx", LIMITS)


def test_docx_dtd_after_long_prolog_refused(tmp_path):
    xml = "<?xml version='1.0'?><!--" + "x" * 10000 + '--><!DOCTYPE x [<!ENTITY a "b">]><w:document/>'
    p = tmp_path / "l.docx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("word/document.xml", xml)
    with pytest.raises(ExtractError, match="docx with DTD"):
        extract(p, "docx", LIMITS)


def test_docx_dtd_split_across_chunks_refused(tmp_path):
    from app.search import extract as ex

    prefix = b"<!--" + b"x" * (ex._CHUNK - 4 - 4 - 3) + b"-->"  # the chunk ends in the middle of "<!DOCTYPE"
    assert len(prefix) == ex._CHUNK - 4
    p = tmp_path / "s.docx"
    with zipfile.ZipFile(p, "w") as zf:
        zf.writestr("word/document.xml", prefix + b"<!DOCTYPE x><w:document/>")
    with pytest.raises(ExtractError, match="docx with DTD"):
        extract(p, "docx", LIMITS)


def test_md_title_search_stops_early_on_huge_single_line(tmp_path):
    p = write(tmp_path, "h.md", "# Titulo\n" + "palabra " * 1000)
    assert extract(p, "md", LIMITS).title == "Titulo"
