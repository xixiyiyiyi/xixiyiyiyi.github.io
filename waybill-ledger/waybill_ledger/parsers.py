"""Extract literal fragments and original row/attachment locations."""
from dataclasses import dataclass
from datetime import date
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

from docx import Document
from docx.table import Table
from docx.text.paragraph import Paragraph
from openpyxl import load_workbook
import xlrd


@dataclass(frozen=True)
class Fragment:
    location: str
    text: str
    cells: tuple[str, ...] = ()


class _MailHTML(HTMLParser):
    BLOCKS = {"br", "p", "div", "tr", "li", "blockquote", "section", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "head"}:
            self.hidden += 1
        elif not self.hidden and tag in self.BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "head"} and self.hidden:
            self.hidden -= 1
        elif not self.hidden:
            if tag in self.BLOCKS:
                self.parts.append("\n")
            elif tag in {"th", "td"}:
                self.parts.append(" | ")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def _read_body(part):
    data = part.get_payload(decode=True)
    if data is None:
        return ""
    encoding = part.get_content_charset() or "utf-8"
    try:
        text = data.decode(encoding, errors="replace")
    except LookupError:
        text = data.decode("utf-8", errors="replace")
    if part.get_content_type() == "text/html":
        renderer = _MailHTML()
        renderer.feed(text)
        renderer.close()
        text = "".join(renderer.parts)
    return text


def _parts(part, body, output):
    content_type = part.get_content_type()
    if part is body:
        return
    if content_type == "message/rfc822":
        filename = part.get_filename() or "forwarded.eml"
        nested = part.get_payload()
        if part.get("Content-Transfer-Encoding", "").casefold() in {"base64", "quoted-printable"} and isinstance(nested, list):
            import base64
            import quopri
            for message in nested:
                value = message.get_payload(decode=False)
                if isinstance(value, str):
                    raw = value.encode("ascii", errors="replace")
                    data = base64.b64decode(raw) if part["Content-Transfer-Encoding"].casefold() == "base64" else quopri.decodestring(raw)
                    output.append((filename, data))
        elif isinstance(nested, list):
            output.extend((filename, message.as_bytes(policy=policy.default)) for message in nested)
        return
    if part.get_filename() or part.get_content_disposition() == "attachment":
        data = part.get_payload(decode=True)
        if data is not None:
            output.append((part.get_filename() or f"unknown-{len(output) + 1}", data))
        return
    if part.is_multipart():
        for subpart in part.iter_parts():
            _parts(subpart, body, output)


def read_mail(data):
    message = BytesParser(policy=policy.default).parsebytes(data)
    fields = ("Subject", "From", "To", "Cc", "Date", "Message-ID", "In-Reply-To", "References")
    fragments = [
        Fragment(f"Header: {key}", f"{key}: {str(value)}")
        for key in fields for value in message.get_all(key, [])
    ]
    body = message.get_body(preferencelist=("plain", "html"))
    if body:
        fragments.extend(
            Fragment(f"Body / line {n}", line)
            for n, line in enumerate(_read_body(body).splitlines(), 1)
            if line.strip()
        )
    attachments = []
    _parts(message, body, attachments)
    return fragments, attachments


def _display(value):
    if value is None:
        return ""
    if isinstance(value, date):
        return value.isoformat()[:10]
    return str(value).strip()


def _table_row(location, values):
    cells = tuple(_display(value) for value in values)
    return Fragment(location, " | ".join(cells), cells) if any(cells) else None


def _xlsx(data):
    cached = load_workbook(BytesIO(data), read_only=True, data_only=True, keep_links=False)
    formulas = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
    try:
        for sheet in cached:
            check = formulas[sheet.title]
            if (sheet.max_row or 0) > 1600 or (sheet.max_column or 0) > 50:
                raise ValueError("WORKSHEET_DIMENSION_LIMIT")
            for n, (values, cells) in enumerate(zip(
                sheet.iter_rows(max_row=min(sheet.max_row or 1601, 1601), max_col=min(sheet.max_column or 51, 51), values_only=True),
                check.iter_rows(max_row=min(sheet.max_row or 1601, 1601), max_col=min(sheet.max_column or 51, 51)),
                strict=True,
            ), 1):
                if n > 1600 or (len(values) > 50 and values[50] is not None):
                    raise ValueError("WORKSHEET_DIMENSION_LIMIT")
                if any(cell.data_type == "f" and value is None for value, cell in zip(values, cells, strict=True)):
                    raise ValueError("WORKBOOK_FORMULA_WITHOUT_CACHE")
                if item := _table_row(f"Sheet {sheet.title} / row {n}", values):
                    yield item
    finally:
        cached.close()
        formulas.close()


def _xls(data):
    book = xlrd.open_workbook(file_contents=data, on_demand=True)
    try:
        for sheet in book.sheets():
            if sheet.nrows > 1600 or sheet.ncols > 50:
                raise ValueError("WORKSHEET_DIMENSION_LIMIT")
            for index in range(sheet.nrows):
                values = [
                    xlrd.xldate_as_datetime(cell.value, book.datemode)
                    if cell.ctype == xlrd.XL_CELL_DATE else cell.value
                    for cell in sheet.row(index)
                ]
                if item := _table_row(f"Sheet {sheet.name} / row {index + 1}", values):
                    yield item
    finally:
        book.release_resources()


def _word(data):
    document = Document(BytesIO(data))
    for index, element in enumerate(document.element.body.iterchildren(), 1):
        if element.tag.endswith("}p"):
            for part, line in enumerate(Paragraph(element, document).text.splitlines(), 1):
                if line.strip():
                    yield Fragment(f"Paragraph {index} / line {part}", line)
        elif element.tag.endswith("}tbl"):
            table = Table(element, document)
            for n, row in enumerate(table.rows, 1):
                if item := _table_row(f"Table {index} / row {n}", [cell.text for cell in row.cells]):
                    yield item


def _legacy_doc(data):
    with TemporaryDirectory(prefix="waybill-doc-") as temp:
        directory = Path(temp)
        source, target = directory / "source.doc", directory / "source.docx"
        source.write_bytes(data)
        soffice = shutil.which("libreoffice") or shutil.which("soffice")
        if soffice:
            profile = (directory / "profile").as_uri()
            command = [soffice, f"-env:UserInstallation={profile}", "--headless", "--convert-to",
                       "docx", "--outdir", temp, str(source)]
        elif shutil.which("textutil"):
            command = ["textutil", "-convert", "docx", "-noload", "-output", str(target), str(source)]
        else:
            raise ValueError("DOC_CONVERTER_NOT_INSTALLED")
        try:
            subprocess.run(command, check=True, capture_output=True, timeout=20, cwd=temp)
        except (subprocess.SubprocessError, OSError) as exc:
            raise ValueError("DOC_CONVERSION_FAILED") from exc
        if not target.is_file() or target.stat().st_size > 16_000_000:
            raise ValueError("DOC_CONVERSION_FAILED")
        return target.read_bytes()


def read_native(name, data):
    suffix = Path(name).suffix.lower()
    if suffix == ".xlsx":
        return list(_xlsx(data))
    if suffix == ".xls":
        return list(_xls(data))
    if suffix == ".docx":
        return list(_word(data))
    if suffix == ".doc":
        return list(_word(_legacy_doc(data)))
    raise ValueError("UNSUPPORTED_INPUT_FORMAT")
