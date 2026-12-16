"""Plain-text extraction from .docx and .pdf resumes.

The .docx reader is a port of src/lib/docx-text.server.js (no dependencies).
PDFs use pypdf, which reads the text layer — scanned/image-only PDFs have no
text layer and cannot be read this way.
"""

import html
import re
import zipfile
from pathlib import Path

MAX_CHARS = 24000  # maximum text sent to the local model; extraction itself is not truncated


class ExtractError(Exception):
    """Raised when a file cannot be read as text."""


def _xml_to_text(xml):
    xml = re.sub(r"(?is)<w:tab[^>]*/>", " ", xml)
    xml = re.sub(r"(?is)</w:tc>", " | ", xml)
    xml = re.sub(r"(?is)</w:tr>", "\n", xml)
    xml = re.sub(r"(?is)</w:p>", "\n", xml)
    xml = re.sub(r"(?is)<w:br[^>]*/>", "\n", xml)
    xml = re.sub(r"(?is)<[^>]+>", "", xml)
    text = html.unescape(xml)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_docx_text(path):
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            main = ["word/document.xml"] if "word/document.xml" in names else []
            extras = sorted(
                name for name in names
                if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name)
            )
            parts = [archive.read(name).decode("utf-8", errors="replace") for name in main + extras]
    except (zipfile.BadZipFile, KeyError) as error:
        raise ExtractError("That .docx file could not be opened: %s" % error) from error

    text = "\n".join(_xml_to_text(part) for part in parts)
    if not text:
        raise ExtractError("No readable text was found in that .docx file")
    return text


def extract_pdf_text(path):
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise ExtractError(
            "Reading PDFs needs the pypdf package — run: pip install -r requirements.txt"
        ) from error

    try:
        reader = PdfReader(str(path))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as error:  # pypdf raises its own error types per damage case
        raise ExtractError("That PDF could not be opened: %s" % error) from error

    text = re.sub(r"[ \t]+", " ", text).strip()
    if len(text) < 40:
        raise ExtractError(
            "That PDF has little or no text layer — it looks scanned. "
            "Export a text-based PDF, or upload the .docx instead."
        )
    return text


def extract_text(path):
    """Return all selectable resume text; the original is retained in the output appendix."""
    suffix = Path(path).suffix.lower()
    if suffix == ".docx":
        text = extract_docx_text(path)
    elif suffix == ".pdf":
        text = extract_pdf_text(path)
    elif suffix == ".doc":
        raise ExtractError("Legacy .doc isn't supported — save the file as .docx and retry")
    else:
        raise ExtractError("Please give me a PDF or a .docx Word file")

    return text
