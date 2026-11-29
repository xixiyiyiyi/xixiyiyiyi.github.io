"""OCR wire contract and provenance. A vendor semantic field is never raw OCR."""
import json
from dataclasses import dataclass
from urllib.parse import urlsplit

import requests


class OcrError(ValueError):
    pass


@dataclass(frozen=True)
class OcrFragment:
    location: str
    text: str
    cells: tuple[str, ...] = ()
    origin: str = "ocr"
    confidence: float | None = None


def _string(value):
    return str(value).strip() if isinstance(value, (str, int, float)) else ""


def _trust(value):
    return float(value) if type(value) in (int, float) and 0 <= value <= 1 else None


def _pages(payload):
    if isinstance(payload, str) and payload.strip():
        return [OcrFragment("OCR text", payload)]
    if not isinstance(payload, dict):
        return []
    pages = payload.get("pages")
    if not isinstance(pages, list):
        pages = [payload] if {"text", "markdown", "tables"} & payload.keys() else []
    results = []
    for index, page in enumerate(pages, 1):
        if not isinstance(page, dict):
            continue
        label = _string(page.get("page")) or str(index)
        confidence = _trust(page.get("confidence"))
        content = _string(page.get("text") or page.get("markdown"))
        for line, value in enumerate(content.splitlines(), 1):
            results.append(OcrFragment(f"p.{label} / line {line}", value, confidence=confidence))
        tables = page.get("tables")
        for t, table in enumerate(tables if isinstance(tables, list) else [], 1):
            rows = table.get("rows") if isinstance(table, dict) else table
            for row_index, row in enumerate(rows if isinstance(rows, list) else [], 1):
                if isinstance(row, list):
                    cells = tuple(_string(cell.get("text") if isinstance(cell, dict) else cell) for cell in row)
                    results.append(OcrFragment(
                        f"p.{label} / table {t} / row {row_index}",
                        " | ".join(cells), cells, confidence=confidence,
                    ))
    return [item for item in results if item.text.strip(" |\t\r\n")]


_VENDOR_HEADER = {
    "invoiceNumber": "Reference No", "invoiceDate": "Document Date",
    "mblNumber": "B/L No", "bookingNumber": "Booking No",
    "issuer": "Issuer", "recipient": "Recipient", "fileType": "Vendor document type",
    "shipper": "Vendor shipper", "consignee": "Vendor consignee",
}
_VENDOR_COLUMNS = {
    "Charge": ("chargeName", "chargeItem", "chargeCode", "feeName", "description", "name"),
    "Amount": ("amount", "chargeAmount", "totalAmount"),
    "Currency": ("currency", "currencyCode", "currCode"),
    "Payment Term": ("paymentTerm", "paymentType", "paymentMethod", "prepaidCollect"),
    "Quantity": ("quantity", "qty"), "Unit Price": ("unitPrice", "rate"),
}


def _semantic_fragments(data):
    entries = data.get("list") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    result = []
    for index, entry in enumerate(entries, 1):
        if not isinstance(entry, dict):
            continue
        pages = entry.get("page_index")
        label = f"Vendor item {index} / page_index {pages}" if isinstance(pages, list) else f"Vendor item {index}"
        for key, display in _VENDOR_HEADER.items():
            if value := _string(entry.get(key)):
                result.append(OcrFragment(f"{label} / {key}", f"{display}: {value}", origin="ocr-derived"))
        rows = entry.get("chargeList")
        if not isinstance(rows, list) or not rows:
            continue
        columns = tuple(_VENDOR_COLUMNS)
        result.append(OcrFragment(f"{label} / chargeList / columns", " | ".join(columns), columns, "ocr-derived"))
        for row_index, row in enumerate(rows, 1):
            if not isinstance(row, dict):
                continue
            cells = tuple(
                next((value for key in keys if (value := _string(row.get(key)))), "")
                for keys in _VENDOR_COLUMNS.values()
            )
            if any(cells):
                result.append(OcrFragment(f"{label} / chargeList[{row_index - 1}]", " | ".join(cells), cells, "ocr-derived"))
    return result


def decode_ocr(payload):
    if not isinstance(payload, dict):
        raise OcrError("OCR_UNEXPECTED_RESPONSE")
    if payload.get("success") is False or payload.get("error_code") not in (None, 0, "0", ""):
        raise OcrError("OCR_PROVIDER_REJECTED")
    data = payload.get("data", payload.get("result", payload))
    fragments = _pages(data)
    if fragments:
        return fragments, "RAW_PAGES"
    fragments = _semantic_fragments(data)
    if fragments:
        return fragments, "DERIVED_ONLY"
    if payload.get("task_id"):
        raise OcrError("OCR_ASYNC_RESULT_UNAVAILABLE")
    raise OcrError("OCR_EMPTY_OR_UNKNOWN_SCHEMA")


class HttpOcr:
    def __init__(self, endpoint, allowed_hosts, urls, *, allow_http=False, client=requests):
        self.endpoint = endpoint
        self.allowed_hosts = {host.lower() for host in allowed_hosts}
        self.urls = urls
        self.allow_http = allow_http
        self.client = client

    def __call__(self, source):
        url = self.urls.get(source.name) or self.urls.get(source.sha256)
        if not isinstance(url, str):
            raise OcrError("OCR_URL_NOT_MAPPED")
        parsed = urlsplit(url)
        allowed_schemes = {"https", "http"} if self.allow_http else {"https"}
        if (parsed.scheme not in allowed_schemes or parsed.hostname not in self.allowed_hosts
                or parsed.username or parsed.password or parsed.fragment):
            raise OcrError("OCR_URL_NOT_ALLOWED")
        try:
            with self.client.post(
                self.endpoint, json={"file": url, "task": "orderChange", "callBack": "", "taskType": ""},
                timeout=(10, 300), allow_redirects=False, stream=True,
            ) as response:
                if not 200 <= response.status_code < 300:
                    raise OcrError(f"OCR_HTTP_{response.status_code}")
                content = bytearray()
                for chunk in response.iter_content(65536):
                    content.extend(chunk)
                    if len(content) > 8_000_000:
                        raise OcrError("OCR_RESPONSE_LIMIT")
            return decode_ocr(json.loads(content))
        except requests.Timeout as exc:
            raise OcrError("OCR_TIMEOUT") from exc
        except requests.RequestException as exc:
            raise OcrError("OCR_NETWORK_FAILURE") from exc
        except (UnicodeError, ValueError) as exc:
            if isinstance(exc, OcrError):
                raise
            raise OcrError("OCR_INVALID_JSON") from exc
