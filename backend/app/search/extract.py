"""Text and title extraction for md/txt/pdf/docx files (specs/local-search/prd2.md section 1).

Reads only the given file. No DB, no clock, never logs content; error messages carry no file content.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from pathlib import Path

from app.search.config import Limits

KINDS = ("md", "txt", "pdf", "docx")
EXT_KIND = {"md": "md", "markdown": "md", "txt": "txt", "pdf": "pdf", "docx": "docx"}

TITLE_MAX = 300
DOCX_MAX_XML_MB = 50
DOCX_MAX_RATIO = 200
DOCX_CORE_MAX = 1024 * 1024
_CHUNK = 64 * 1024
_BOMS = (b"\xff\xfe", b"\xfe\xff")
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_DC_TITLE = "{http://purl.org/dc/elements/1.1/}title"

_CONTROL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BLANKS_RE = re.compile(r"\n{4,}")
_HEADING_RE = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")


@dataclass(frozen=True)
class Extracted:
    title: str
    text: str
    truncated: bool


class ExtractError(Exception):
    """Unreadable or malformed file. Message is short English, no file content (<= 200 chars)."""


class ExtractTimeout(TimeoutError):
    """Raised by the indexer's per-file alarm; ``extract`` lets it through untouched."""


def strip_control(text: str) -> str:
    """Remove the control characters (they would collide with the snippet markers)."""
    return _CONTROL_RE.sub("", text)


def kind_for(path: Path, extensions: frozenset[str]) -> str | None:
    """Lowercased suffix without the dot -> kind, only for configured extensions; else None.

    ``md`` in the configuration means the Markdown kind, so it also covers the ``.markdown`` suffix.
    """
    ext = path.suffix.lower().lstrip(".")
    kind = EXT_KIND.get(ext)
    if kind is None:
        return None
    return kind if ext in extensions or (kind == "md" and "md" in extensions) else None


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _CONTROL_RE.sub("", text)
    return _BLANKS_RE.sub("\n\n\n", text)


def _cap(text: str, limits: Limits) -> tuple[str, bool]:
    raw = text.encode("utf-8")
    limit = limits.max_text_kb * 1024
    if len(raw) <= limit:
        return text, False
    return raw[:limit].decode("utf-8", errors="ignore"), True


def _title(value: str | None, path: Path) -> str:
    title = " ".join(_CONTROL_RE.sub("", value or "").split())[:TITLE_MAX].strip()
    return title or " ".join(_CONTROL_RE.sub("", path.name).split()) or path.name


def _failure(exc: BaseException) -> ExtractError:
    return ExtractError(f"{type(exc).__name__}: {str(exc)[:150]}")


def _lines(text: str):
    """Lazily yield the lines of ``text`` (no copy of the whole text)."""
    pos, end = 0, len(text)
    while pos <= end:
        nl = text.find("\n", pos)
        if nl == -1:
            yield text[pos:]
            return
        yield text[pos:nl]
        pos = nl + 1


def _read_text(path: Path, limits: Limits) -> str:
    cap = limits.max_text_kb * 1024 * 4
    with path.open("rb") as fh:
        data = fh.read(cap)
    for trim in range(4 if len(data) == cap else 1):  # a cut may split the last character
        try:
            return data[: len(data) - trim].decode("utf-8-sig")
        except UnicodeDecodeError:
            continue
    return data.decode("cp1252", errors="replace")


def _md_title(text: str) -> str | None:
    fenced = False
    seen = 0
    for line in _lines(text):
        stripped = line.strip()
        if not stripped:
            continue
        seen += 1
        if seen > 50:
            return None
        if stripped.startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        m = _HEADING_RE.match(stripped)
        if m:
            return m.group(1)
    return None


def _extract_text_file(path: Path, kind: str, limits: Limits) -> Extracted:
    text = _clean(_read_text(path, limits))
    title = _md_title(text) if kind == "md" else None
    text, truncated = _cap(text, limits)
    return Extracted(_title(title, path), text, truncated)


def _extract_pdf(path: Path, limits: Limits) -> Extracted:
    from pypdf import PdfReader

    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(""):
        raise ExtractError("encrypted")
    total = len(reader.pages)
    wanted = min(total, limits.pdf_max_pages)
    cap = limits.max_text_kb * 1024
    parts: list[str] = []
    size = 0
    skipped = wanted < total
    for i in range(wanted):
        piece = reader.pages[i].extract_text() or ""
        parts.append(piece)
        size += len(piece.encode("utf-8")) + 1
        if size > cap:
            skipped = skipped or i + 1 < wanted
            break
    text = _clean("\n".join(parts))
    title = None
    meta_title = reader.metadata.title if reader.metadata else None
    if isinstance(meta_title, str) and meta_title.strip():
        title = meta_title
    else:
        title = next((ln.strip() for ln in _lines(text) if ln.strip()), None)
    text, cut = _cap(text, limits)
    return Extracted(_title(title, path), text, skipped or cut)


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, max_bytes: int):
    """Yield the member in 64 KiB chunks, refusing a DTD and counting the bytes really read."""
    seen = 0
    tail = b""
    with zf.open(info) as fh:
        while chunk := fh.read(_CHUNK):
            if b"\x00" in chunk or (seen == 0 and chunk.startswith(_BOMS)):
                raise ExtractError("docx with DTD or non-UTF-8 XML")  # UTF-16/32 would hide the markers
            window = tail + chunk
            if b"<!DOCTYPE" in window or b"<!ENTITY" in window:
                raise ExtractError("docx with DTD")
            tail = chunk[-8:]
            seen += len(chunk)
            if seen > max_bytes:
                raise ExtractError("docx too large")
            yield chunk


def _docx_title(zf: zipfile.ZipFile) -> str | None:
    try:
        info = zf.getinfo("docProps/core.xml")
    except KeyError:
        return None
    if info.file_size > DOCX_CORE_MAX:
        return None
    data = b"".join(_read_member(zf, info, DOCX_CORE_MAX))
    try:
        node = ET.fromstring(data).find(_DC_TITLE)
    except ET.ParseError:
        return None
    return node.text if node is not None else None


def _docx_body(zf: zipfile.ZipFile, info: zipfile.ZipInfo, cap: int) -> tuple[str, bool]:
    max_bytes = DOCX_MAX_XML_MB * 1024 * 1024
    if info.file_size > max_bytes or info.file_size / max(info.compress_size, 1) > DOCX_MAX_RATIO:
        raise ExtractError("docx too large")
    parser = ET.XMLPullParser(events=("start", "end"))
    out: list[str] = []
    size = 0
    stack: list[ET.Element] = []
    truncated = False
    for chunk in _read_member(zf, info, max_bytes):
        parser.feed(chunk)
        for event, elem in parser.read_events():
            if event == "start":
                stack.append(elem)
                continue
            stack.pop()
            piece = ""
            if elem.tag == _W + "t":
                piece = elem.text or ""
            elif elem.tag == _W + "tab":
                piece = "\t"
            elif elem.tag in (_W + "br", _W + "cr", _W + "p"):
                piece = "\n"
            if piece:
                out.append(piece)
                size += len(piece)
            if stack:
                stack[-1].remove(elem)  # keep memory flat on huge documents
        if size > cap:
            truncated = True
            break
    if not truncated:
        parser.close()
    return "".join(out), truncated


def _extract_docx(path: Path, limits: Limits) -> Extracted:
    try:
        zf = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ExtractError("not a docx") from None
    with zf:
        try:
            info = zf.getinfo("word/document.xml")
        except KeyError:
            raise ExtractError("no document.xml") from None
        text, cut_early = _docx_body(zf, info, limits.max_text_kb * 1024)
        title = _docx_title(zf)
    text, cut = _cap(_clean(text), limits)
    return Extracted(_title(title, path), text, cut_early or cut)


def extract(path: Path, kind: str, limits: Limits) -> Extracted:
    try:
        if kind in ("md", "txt"):
            return _extract_text_file(path, kind, limits)
        if kind == "pdf":
            return _extract_pdf(path, limits)
        if kind == "docx":
            return _extract_docx(path, limits)
    except (ExtractError, ExtractTimeout, MemoryError):
        raise
    except Exception as exc:  # zlib.error, RuntimeError (encrypted zip), pypdf and builtin errors, ...
        raise _failure(exc) from None
    raise ExtractError(f"unknown kind {kind[:20]!r}")
