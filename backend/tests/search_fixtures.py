"""Builders for the local-search tests: PDF and DOCX files generated on the fly, an opened search.db."""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from app.search import SEARCH_MIGRATIONS_DIR


def make_pdf(path: Path, pages: list[str], title: str | None = None, encrypt: str | None = None) -> Path:
    """A PDF with one line of Helvetica text per page, built with pypdf (no binary blob in the repo)."""
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject,
        DictionaryObject,
        NameObject,
    )

    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
                NameObject("/Encoding"): NameObject("/WinAnsiEncoding"),
            }
        )
    )
    for text in pages:
        page = writer.add_blank_page(width=612, height=792)
        safe = text.encode("cp1252", errors="replace").decode("cp1252")
        safe = safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET".encode("cp1252"))
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
    if title is not None:
        writer.add_metadata({"/Title": title})
    if encrypt is not None:
        writer.encrypt(encrypt)
    with path.open("wb") as fh:
        writer.write(fh)
    return path


_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def make_docx(
    path: Path,
    paragraphs: list[str],
    title: str | None = None,
    extra_parts: dict[str, bytes] | None = None,
) -> Path:
    """A minimal DOCX. In a paragraph, ``\\t`` becomes ``w:tab`` and ``\\n`` becomes ``w:br``."""
    body = []
    for para in paragraphs:
        runs = []
        for i, line in enumerate(para.split("\n")):
            if i:
                runs.append("<w:r><w:br/></w:r>")
            for j, cell in enumerate(line.split("\t")):
                if j:
                    runs.append("<w:r><w:tab/></w:r>")
                if cell:
                    runs.append(f'<w:r><w:t xml:space="preserve">{escape(cell)}</w:t></w:r>')
        body.append(f"<w:p>{''.join(runs)}</w:p>")
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W_NS}"><w:body>{"".join(body)}</w:body></w:document>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="xml" ContentType="application/xml"/></Types>'
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("word/document.xml", document)
        if title is not None:
            core = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/'
                'core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/">'
                f"<dc:title>{escape(title)}</dc:title></cp:coreProperties>"
            )
            zf.writestr("docProps/core.xml", core)
        for name, data in (extra_parts or {}).items():
            zf.writestr(name, data)
    return path


def search_db(tmp_path: Path) -> sqlite3.Connection:
    """An opened, migrated search.db in ``tmp_path``."""
    from app.search.store import open_search_db

    assert SEARCH_MIGRATIONS_DIR.is_dir()
    return open_search_db(tmp_path / "search.db")
