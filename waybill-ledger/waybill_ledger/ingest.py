"""Bounded input tree. Attachment bytes never become filesystem paths."""
from io import BytesIO
from pathlib import Path, PurePosixPath
import zipfile

from pypdf import PdfReader

from .ocr import OcrError
from .parsers import read_mail, read_native
from .types import Source, digest

MAX_FILE = 16_000_000
MAX_BATCH = 72_000_000
MAX_NODES = 120
MAX_DEPTH = 5
MAX_BLOCKS = 1_600
MAX_CHARS = 125_000
OCR_TYPES = {".pdf", ".png", ".jpg", ".jpeg", ".tiff", ".tif"}


def _part_name(name):
    return PurePosixPath(name.replace("\\", "/")).name.replace("!", "_")[:180] or "attachment"


def _validate_container(suffix, data):
    if suffix not in {".docx", ".xlsx"}:
        return
    with zipfile.ZipFile(BytesIO(data)) as archive:
        members = archive.infolist()
        if len(members) > 3_000 or sum(item.file_size for item in members) > 64_000_000:
            raise ValueError("ZIP_EXPANSION_LIMIT")


def _pdf_text(source, data):
    with BytesIO(data) as stream:
        reader = PdfReader(stream, strict=False)
        if reader.is_encrypted or len(reader.pages) > 40:
            raise ValueError("PDF_PAGE_LIMIT_OR_ENCRYPTED")
        for page_no, page in enumerate(reader.pages, 1):
            for line_no, text in enumerate((page.extract_text(extraction_mode="layout") or "").splitlines(), 1):
                source.put(f"p.{page_no} / text layer / line {line_no}", text, origin="pdf-text")


def ingest(paths, *, ocr=None):
    sources = []
    total_bytes = 0

    def visit(name, data, depth):
        nonlocal total_bytes
        if len(sources) >= MAX_NODES:
            raise ValueError("ATTACHMENT_COUNT_LIMIT")
        total_bytes += len(data)
        suffix = Path(name.rsplit("!", 1)[-1]).suffix.lower()
        source = Source(name, suffix.lstrip("."), digest(data))
        sources.append(source)
        if total_bytes > MAX_BATCH or len(data) > MAX_FILE or depth > MAX_DEPTH:
            source.issues.append("INPUT_LIMIT")
            return
        try:
            _validate_container(suffix, data)
            if suffix == ".eml":
                fragments, attachments = read_mail(data)
                for fragment in fragments:
                    source.put(fragment.location, fragment.text, fragment.cells)
                seen = {}
                attachment_count = max(0, MAX_NODES - len(sources))
                for filename, content in attachments[:attachment_count]:
                    safe = _part_name(filename)
                    seen[safe] = seen.get(safe, 0) + 1
                    qualifier = f"{seen[safe]}-" if seen[safe] > 1 else ""
                    visit(f"{name}!{qualifier}{safe}", content, depth + 1)
                if len(attachments) > attachment_count:
                    source.issues.append("ATTACHMENT_COUNT_LIMIT")
            elif suffix in OCR_TYPES:
                if ocr:
                    try:
                        fragments, source.ocr_status = ocr(source)
                        for item in fragments:
                            source.put(item.location, item.text, item.cells, item.origin, item.confidence)
                    except OcrError as exc:
                        source.ocr_status = str(exc)
                else:
                    source.ocr_status = "OCR_NOT_CONFIGURED"
                if suffix == ".pdf":
                    try:
                        _pdf_text(source, data)
                    except Exception:
                        if not source.blocks:
                            raise
                if source.ocr_status not in {"RAW_PAGES", "DERIVED_ONLY"}:
                    source.issues.append(source.ocr_status)
                elif source.ocr_status == "DERIVED_ONLY" and not any(b.origin == "pdf-text" for b in source.blocks):
                    source.issues.append("OCR_DERIVED_WITHOUT_RAW")
            else:
                for fragment in read_native(name, data):
                    source.put(fragment.location, fragment.text, fragment.cells)
            if len(source.blocks) > MAX_BLOCKS or sum(len(b.text) for b in source.blocks) > MAX_CHARS:
                source.blocks.clear()
                source.issues.append("EXTRACTION_INPUT_LIMIT")
        except Exception as exc:
            code = str(exc) if str(exc).isupper() and len(str(exc)) <= 90 else type(exc).__name__
            source.issues.append(f"PARSE_FAILURE:{code}")

    root_names = set()
    for value in paths:
        path = Path(value)
        if path.name in root_names:
            raise ValueError(f"INPUT_BASENAME_COLLISION: {path.name}")
        root_names.add(path.name)
        if path.stat().st_size > MAX_FILE:
            sources.append(Source(path.name, path.suffix.lstrip("."), "", issues=["INPUT_LIMIT"]))
            continue
        visit(path.name, path.read_bytes(), 0)
    return sources
