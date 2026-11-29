"""Deterministic posting authority: identity, evidence, arithmetic and minimal patches."""
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import unicodedata

from .extract import CHANGE_NAMES, HEADER_LABELS, LINE_LABELS, normalized
from .types import digest, json_text


_CURRENCY = json.loads(Path(__file__).with_name("currency.json").read_text())["minor_units"]
_CHARGE_NAMES = {
    "Handling Charge": ("handling", "handling fee", "h/d fee", "操作费", "处理费", "frais de manutention"),
    "Documentation Fee": ("doc fee", "documentation charge", "文件费", "frais de dossier"),
    "Terminal Handling Charge": ("thc", "码头操作费", "terminal handling service - destination"),
    "Trucking Charge": ("trucking fee", "拖车费"),
    "Customs Clearance Fee": ("customs fee", "报关费"),
    "Storage Charge": ("storage fee", "仓储费"),
    "Ocean Freight": ("basic ocean freight", "ocean freight charge", "海运费"),
}
_ALIASES = {normalized(raw): label for label, synonyms in _CHARGE_NAMES.items() for raw in (label, *synonyms)}
_TYPES = {"invoice": "Invoice", "debit note": "Debit Note", "credit note": "Credit Note",
          "发票": "Invoice", "借记单": "Debit Note", "贷记单": "Credit Note"}
_TERMS = {"pp": "PP", "prepaid": "PP", "freight prepaid": "PP", "预付": "PP",
          "cc": "CC", "collect": "CC", "freight collect": "CC", "到付": "CC",
          "p": "PP", "c": "CC"}
_CURRENCY_ALIASES = {"rmb": "CNY", "cn¥": "CNY", "us$": "USD", "€": "EUR", "人民币": "CNY"}
_IDENT_FIELDS = ("reference_no", "bl_no", "booking_no", "container_no")
_FIELDS = {
    "document_info": ("document_type", "reference_no", "document_date", "bl_no", "booking_no", "container_no",
                      "credit_reference", "subtotal", "tax", "total"),
    "transaction_party": ("issuer", "recipient", "payer", "payee"),
    "charge_details": ("charge_item", "raw_charge_item", "amount", "currency", "payment_term",
                       "quantity", "unit_price", "line_no"),
    "financial_attributes": ("accounting_entity", "posting_type", "balance_effect"),
}
_MUTABLE = {"amount", "quantity", "unit_price", "payment_term"}
_DERIVED = {"raw_charge_item", "balance_effect"}
_MAX_AMOUNT = Decimal("999999999999999.9999")
_OCR_SWAP = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "｜": "1"})


def charge_name(value):
    return _ALIASES.get(normalized(value), value.strip()) if value else None


def currency(value):
    if not value:
        return None
    code = _CURRENCY_ALIASES.get(normalized(value), value.upper().strip())
    return code if code in _CURRENCY else None


def number(value):
    """Parse explicitly separable formats. A single grouping-like mark is ambiguous."""
    if not value or len(value) > 48:
        return None
    token = unicodedata.normalize("NFKC", value).strip().replace("−", "-")
    if token.startswith("(") and token.endswith(")"):
        token = "-" + token[1:-1]
    sign, body = ("-", token[1:]) if token.startswith("-") else ("", token.removeprefix("+"))
    if re.fullmatch(r"[0-9]+", body):
        canonical = body
    elif re.fullmatch(r"[0-9]+[.,][0-9]+", body):
        left, right = re.split(r"[.,]", body)
        if len(right) == 3 and len(left) <= 3 and int(left) > 0:
            return None
        canonical = f"{left}.{right}"
    elif re.fullmatch(r"[0-9]{1,3}(,[0-9]{3})+(\.[0-9]+)?", body):
        canonical = body.replace(",", "")
    elif re.fullmatch(r"[0-9]{1,3}(\.[0-9]{3})+(,[0-9]+)?", body):
        canonical = body.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"[0-9]{1,3}( [0-9]{3})+([.,][0-9]+)?", body):
        canonical = body.replace(" ", "").replace(",", ".")
    else:
        return None
    try:
        amount = Decimal(sign + canonical)
        return amount if amount.is_finite() and abs(amount) <= _MAX_AMOUNT and amount.as_tuple().exponent >= -6 else None
    except InvalidOperation:
        return None


def _date(value):
    try:
        return date.fromisoformat(value).isoformat()
    except (TypeError, ValueError):
        for pattern in ("%d %b %Y", "%b %d, %Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(value or "", pattern).date().isoformat()
            except ValueError:
                continue
        if (match := re.fullmatch(r"([0-9]{1,2})[-/]([0-9]{1,2})[-/]([0-9]{4})", value or "")):
            first, second, year = map(int, match.groups())
            if (first <= 12 < second) or (second <= 12 < first):
                month, day = (first, second) if first < second else (second, first)
                try:
                    return date(year, month, day).isoformat()
                except ValueError:
                    return None
        return None


def _id(value):
    return re.sub(r"\s+", "", str(value or "")).upper()


def _stable(value):
    return digest(json_text(value, sorted_keys=True).encode())


def _party(value, aliases):
    value = normalized(str(value or ""))
    return aliases.get(value, value)


def _read(record, section, key):
    return record.get(section, {}).get(key)


def _blank():
    return {section: dict.fromkeys(keys) for section, keys in _FIELDS.items()}


def _term(value):
    return _TERMS.get(normalized(value)) if value else None


def _money(raw, code, strict=True):
    if not raw:
        return None
    parts = re.fullmatch(r"(?:(\S{3})\s+)?(.+?)(?:\s+(\S{3}))?", raw.strip())
    if not parts:
        return None
    prefix, value, suffix = parts.groups()
    # A leading grouping token such as 123 in '123 456.00' is part of the number.
    direct = number(raw)
    if direct is not None:
        return direct
    qualifier = prefix or suffix
    if not qualifier or (strict and currency(qualifier) != code) or not currency(qualifier):
        return None
    return number(value)


def _claims(claims, keys, blocks, reasons):
    fields = {}
    evidence = {}
    for key, claim in claims.items():
        if key not in keys:
            reasons.append(f"UNKNOWN_FIELD:{key[:40]}")
            continue
        source = blocks.get(claim.block_id)
        if not source or claim.quote not in source.text or claim.value not in claim.quote:
            reasons.append(f"EVIDENCE_MISMATCH:{key}")
            continue
        if key in {"amount", "total", "subtotal", "tax", "currency", "quantity", "unit_price"}:
            left = r"(?<![\w.,+\-])"
            right = r"(?!\w|[.,]\d)"
            if not re.search(left + re.escape(claim.value) + right, claim.quote):
                reasons.append(f"PARTIAL_VALUE:{key}")
                continue
        if source.origin == "ocr-derived":
            reasons.append("OCR_VENDOR_ONLY_EVIDENCE")
        if source.confidence is not None and source.confidence < .85:
            reasons.append("OCR_LOW_CONFIDENCE")
        fields[key] = claim.value
        evidence[key] = {"block_id": source.id, "location": source.location, "raw_value": claim.value,
                         "quote": claim.quote, "origin": source.origin, "confidence": source.confidence}
    return fields, evidence


def _posting(record, entity, aliases, reasons):
    parties = record["transaction_party"]
    local = _party(entity, aliases)
    issuer = _party(parties["issuer"], aliases)
    recipient = _party(parties["recipient"], aliases)
    payer = _party(parties["payer"], aliases)
    payee = _party(parties["payee"], aliases)
    kind = record["document_info"]["document_type"]
    if not issuer or not recipient or issuer == recipient:
        reasons.append("PARTY_IDENTITY_UNCLEAR")
        return None
    if local not in {issuer, recipient}:
        reasons.append("ENTITY_NOT_A_PARTY")
        return None
    if kind == "Credit Note":
        reasons.append("CREDIT_REQUIRES_ORIGINAL_CHECK")
        return None
    if payer or payee:
        # One explicit role + two known distinct parties identifies the opposite side.
        if (payer and payer not in {issuer, recipient}) or (payee and payee not in {issuer, recipient}) or (payer and payer == payee):
            reasons.append("PAYMENT_DIRECTION_CONFLICT")
            return None
        payer = payer or (recipient if payee == issuer else issuer)
        payee = payee or (recipient if payer == issuer else issuer)
    elif kind in {"Invoice", "Debit Note"}:
        payer, payee = recipient, issuer
    else:
        reasons.append("DOCUMENT_TYPE_UNKNOWN")
        return None
    return "AP" if local == payer else "AR" if local == payee else None


@dataclass
class Line:
    source: object
    record: dict
    evidence: dict
    reasons: list
    change_fields: tuple
    notes: list
    matched: dict | None = None
    tier: str | None = None
    operation: str = "PENDING_REVIEW"
    patch: tuple = ()


def _prepare(source, document, extraction, entity, aliases):
    blocks = {block.id: block for block in source.blocks}
    common = [*source.issues, *(item for item in extraction.issues if item.startswith("MULTIPLE_HEADER_VALUES"))]
    if extraction.engine == "model" and "MODEL_EVIDENCE_REVIEW" in extraction.issues:
        common.append("MODEL_EVIDENCE_REVIEW")
    header, header_evidence = _claims(document.header, HEADER_LABELS, blocks, common)
    lines = []
    for candidate in document.charges:
        reasons = common.copy()
        fields, evidence = _claims(candidate.fields, LINE_LABELS, blocks, reasons)
        if candidate.change:
            change, change_evidence = _claims({"change": candidate.change}, {"change"}, blocks, reasons)
            evidence.update(change_evidence)
            requested = tuple(CHANGE_NAMES.get(normalized(key)) for key in re.split(r"[,，+]", change.get("change", "")))
            change_fields = tuple(dict.fromkeys(key for key in requested if key))
            if not requested or any(key is None for key in requested):
                reasons.append("UNSUPPORTED_EXPLICIT_CHANGE")
        else:
            change_fields = ()
        record = _blank()
        info, parties, charges, fin = (record[x] for x in _FIELDS)
        for key in _IDENT_FIELDS + ("credit_reference",):
            info[key] = header.get(key)
        info["document_type"] = _TYPES.get(normalized(header.get("document_type", "")))
        info["document_date"] = _date(header.get("document_date"))
        if header.get("document_date") and not info["document_date"]:
            reasons.append("INVALID_DATE")
        for key in parties:
            parties[key] = header.get(key)
        for key in ("amount", "quantity", "unit_price"):
            charges[key] = number(fields.get(key))
        if fields.get("currency") and header.get("currency") and currency(fields["currency"]) != currency(header["currency"]):
            reasons.append("CURRENCY_DISAGREEMENT")
        charges["currency"] = currency(fields.get("currency") or header.get("currency"))
        if (fields.get("currency") or header.get("currency")) and not charges["currency"]:
            reasons.append("INVALID_OR_AMBIGUOUS_CURRENCY")
        charges["raw_charge_item"] = fields.get("charge_item")
        charges["charge_item"] = charge_name(charges["raw_charge_item"])
        charges["line_no"] = fields.get("line_no")
        raw_term = fields.get("payment_term") or header.get("payment_term")
        charges["payment_term"] = _term(raw_term)
        if raw_term and not charges["payment_term"]:
            reasons.append("UNRECOGNIZED_PAYMENT_TERM")
        for key in ("subtotal", "tax", "total"):
            info[key] = _money(header.get(key), charges["currency"])
        fin["accounting_entity"] = entity
        combined = {f"header.{k}": v for k, v in header_evidence.items()}
        combined.update({f"line.{k}": v for k, v in evidence.items()})
        lines.append(Line(source, record, combined, reasons, change_fields, []))
    _reconcile(lines, header)
    return lines


def _reconcile(lines, header):
    if not lines:
        return
    amounts = [x.record["charge_details"] for x in lines]
    currencies = {x["currency"] for x in amounts}
    one_currency = len(currencies) == 1 and None not in currencies
    controls = lines[0].record["document_info"]
    source_controls = {key for key in ("subtotal", "tax", "total") if header.get(key)}
    for line, row in zip(lines, amounts):
        unsupported = [key for key in ("quantity", "unit_price") if f"line.{key}" in line.evidence and row[key] is None]
        line.reasons.extend(f"INVALID_NUMERIC_FIELD:{key}" for key in unsupported)
        direct = line.evidence.get("line.amount", {})
        if row["amount"] is None and direct.get("origin") == "ocr":
            raw = direct["raw_value"]
            correction = number(raw.translate(_OCR_SWAP)) if re.search(r"[OoIl｜]", raw) else None
            independent = (row["quantity"] * row["unit_price"]
                           if row["quantity"] is not None and row["unit_price"] is not None else None)
            if independent is None and one_currency and len(lines) == 1:
                independent = controls["subtotal"]
                if independent is None and controls["total"] is not None:
                    independent = controls["total"] - (controls["tax"] or Decimal(0))
            if correction is not None and correction == independent:
                row["amount"] = correction
                line.notes.append(f"OCR_DIGIT_REPAIR: {raw} → {correction}; independently reconciled")
        if direct and row["amount"] is None:
            line.reasons.append("INVALID_OR_AMBIGUOUS_AMOUNT")
        if row["amount"] is not None and row["currency"]:
            quantum = Decimal(1).scaleb(-_CURRENCY[row["currency"]])
            if row["amount"] != row["amount"].quantize(quantum):
                line.reasons.append("CURRENCY_MINOR_UNIT_VIOLATION")
            if row["quantity"] is not None and row["unit_price"] is not None:
                product = row["quantity"] * row["unit_price"]
                if product != row["amount"]:
                    line.reasons.append("QUANTITY_RATE_MISMATCH")
                elif direct.get("block_id") or "line.amount" in line.evidence:
                    line.notes.append("LINE_ARITHMETIC_RECONCILED")
    for line in lines:
        for key in source_controls:
            if line.record["document_info"][key] is None and one_currency:
                line.reasons.append(f"INVALID_OR_CROSS_CURRENCY_CONTROL:{key}")
        if source_controls and not one_currency:
            line.reasons.append("MIXED_OR_UNKNOWN_CURRENCY_CONTROLS")
    valid_amounts = all(x["amount"] is not None for x in amounts)
    if one_currency and valid_amounts and source_controls:
        subtotal, tax, total = (controls[x] for x in ("subtotal", "tax", "total"))
        computed = sum((x["amount"] for x in amounts), Decimal(0))
        consistent = (subtotal is None or computed == subtotal) and (
            total is None or computed + (tax or Decimal(0)) == total
        )
        for line in lines:
            if not consistent:
                line.reasons.append("DOCUMENT_TOTAL_MISMATCH")
            elif subtotal is not None or total is not None:
                line.notes.append("DOCUMENT_TOTAL_RECONCILED")
    for line in lines:
        source_is_ocr = any(x["origin"] == "ocr" for x in line.evidence.values())
        has_independent = any("RECONCILED" in n for n in line.notes)
        if source_is_ocr and not has_independent:
            line.reasons.append("OCR_WITHOUT_NUMERIC_CONTROL")


def validate_existing(records):
    if not isinstance(records, list):
        raise ValueError("Existing ledger must be a JSON array.")
    used_ids = set()
    for index, entry in enumerate(records, 1):
        if not isinstance(entry, dict) or any(not isinstance(entry.get(key), dict) for key in _FIELDS):
            raise ValueError(f"Existing row {index} must have the four billing sections.")
        if not all(isinstance(_read(entry, section, key), str) and _read(entry, section, key).strip()
                   for section, key in [("charge_details", "charge_item"), ("financial_attributes", "accounting_entity")]):
            raise ValueError(f"Existing row {index} lacks charge_item or accounting_entity.")
        amount = _read(entry, "charge_details", "amount")
        if type(amount) not in (int, float, Decimal) or not Decimal(str(amount)).is_finite():
            raise ValueError(f"Existing row {index} amount must be a finite JSON number.")
        key = entry.get("record_id")
        if key is not None:
            if not isinstance(key, str) or not key or key in used_ids:
                raise ValueError(f"Existing row {index} record_id is invalid or duplicated.")
            used_ids.add(key)


def _match(line, ledger, aliases):
    draft = line.record
    info, parties, row, fin = (draft[k] for k in _FIELDS)
    name = normalized(row["charge_item"] or "")
    local = _party(fin["accounting_entity"], aliases)
    if not name:
        return
    pool = [
        entry for entry in ledger
        if normalized(charge_name(_read(entry, "charge_details", "charge_item")) or "") == name
        and _party(_read(entry, "financial_attributes", "accounting_entity"), aliases) == local
    ]
    if info["document_type"] == "Credit Note":
        pool = [old for old in pool if _read(old, "document_info", "document_type") == "Credit Note"]
    for tier, key in (("reference+charge", "reference_no"), ("BL+charge+currency", "bl_no"),
                      ("booking+charge+currency", "booking_no"), ("container+parties+date+amount", "container_no")):
        if not info[key]:
            continue
        hits = [old for old in pool if _id(_read(old, "document_info", key)) == _id(info[key])]
        if key in {"bl_no", "booking_no"} and hits:
            known = [old for old in hits if row["currency"] and row["currency"] == _read(old, "charge_details", "currency")]
            if not known:
                line.reasons.append("FALLBACK_CURRENCY_MISMATCH")
                return
            hits = known
        if key == "container_no":
            if not all(parties[k] for k in ("issuer", "recipient")) or not info["document_date"] or row["amount"] is None:
                if hits:
                    line.reasons.append("WEAK_CONTAINER_MATCH")
                return
            hits = [old for old in hits
                    if all(_party(parties[k], aliases) == _party(_read(old, "transaction_party", k), aliases) for k in ("issuer", "recipient"))
                    and info["document_date"] == _read(old, "document_info", "document_date")
                    and row["amount"] == _read(old, "charge_details", "amount")
                    and row["currency"] == _read(old, "charge_details", "currency")]
        if row["line_no"] and hits:
            exact_line = [old for old in hits if _id(row["line_no"]) == _id(_read(old, "charge_details", "line_no"))]
            # A different explicit line under the same document can be a new line.
            if not exact_line and all(_read(old, "charge_details", "line_no") for old in hits) and key == "reference_no":
                return
            hits = exact_line or hits
        if not hits:
            continue
        compatible = [old for old in hits if not any(
            parties[k] and _read(old, "transaction_party", k)
            and _party(parties[k], aliases) != _party(_read(old, "transaction_party", k), aliases)
            for k in ("issuer", "recipient")
        )]
        if not compatible:
            line.reasons.append("MATCH_PARTY_CONFLICT")
        elif len(compatible) != 1:
            line.reasons.append("AMBIGUOUS_LEDGER_MATCH")
        else:
            line.matched, line.tier = compatible[0], tier
        return


def _credit(line, ledger, aliases):
    draft = line.record
    info, parties, row, fin = (draft[k] for k in _FIELDS)
    reference = info["credit_reference"]
    originals = [old for old in ledger if reference
                 and _id(_read(old, "document_info", "reference_no")) == _id(reference)
                 and _party(_read(old, "financial_attributes", "accounting_entity"), aliases) == _party(fin["accounting_entity"], aliases)
                 and _read(old, "document_info", "document_type") in {"Invoice", "Debit Note"}
                 and _read(old, "charge_details", "currency") == row["currency"]
                 and normalized(charge_name(_read(old, "charge_details", "charge_item")) or "") == normalized(row["charge_item"] or "")
                 and all(_party(parties[k], aliases) and _party(parties[k], aliases) == _party(_read(old, "transaction_party", k), aliases)
                         for k in ("issuer", "recipient"))]
    if len(originals) == 1:
        original = originals[0]
        old_direction = _read(original, "financial_attributes", "posting_type")
        old_amount = _read(original, "charge_details", "amount")
        if old_direction in {"AP", "AR"} and old_amount is not None and row["amount"] is not None and abs(row["amount"]) <= abs(old_amount):
            if parties["payer"] or parties["payee"]:
                local = _party(fin["accounting_entity"], aliases)
                payer = _party(parties["payer"], aliases)
                payee = _party(parties["payee"], aliases)
                expected_payer = local if old_direction == "AR" else _party(parties["issuer"] if local == _party(parties["recipient"], aliases) else parties["recipient"], aliases)
                expected_payee = local if old_direction == "AP" else _party(parties["issuer"] if local == _party(parties["recipient"], aliases) else parties["recipient"], aliases)
                # Explicit payer/payee on a credit describe the refund leg.
                if (payer and payer != expected_payer) or (payee and payee != expected_payee):
                    line.reasons.append("CREDIT_REFUND_DIRECTION_CONFLICT")
            fin["posting_type"] = old_direction
            fin["balance_effect"] = "DECREASE"
            line.notes.append(f"CREDIT_LINKED_TO_ORIGINAL: {reference}")
            return
    line.reasons.append("CREDIT_REQUIRES_ORIGINAL_CHECK")


def _select(line, ledger, aliases):
    _match(line, ledger, aliases)
    record, old = line.record, line.matched
    info, parties, row, fin = (record[k] for k in _FIELDS)
    if old is not None:
        for section in _FIELDS:
            for key, value in record[section].items():
                prior = _read(old, section, key)
                if value is None or prior is None or key in _DERIVED or key == "accounting_entity":
                    continue
                if section == "charge_details" and key in line.change_fields and key in _MUTABLE:
                    continue
                if key in {"subtotal", "tax", "total"} and line.change_fields:
                    # These are source-document controls, not row update permissions.
                    continue
                if key == "charge_item":
                    same = normalized(charge_name(prior) or "") == normalized(value)
                elif section == "transaction_party":
                    same = _party(value, aliases) == _party(prior, aliases)
                elif key in _IDENT_FIELDS or key == "line_no":
                    same = _id(value) == _id(prior)
                else:
                    same = value == prior
                if not same:
                    line.reasons.append(f"UNAUTHORIZED_FIELD_DRIFT:{section}.{key}")
        if line.change_fields and (set(line.change_fields) - _MUTABLE):
            line.reasons.append("CHANGE_REQUIRES_RECLASSIFICATION")
        # Reconcile inherited rate/quantity as well as explicit source values.
        merged = {**old["charge_details"], **{k: row[k] for k in line.change_fields if k in _MUTABLE and row[k] is not None}}
        if row["amount"] is not None and row["amount"] < 0 and _read(old, "document_info", "document_type") != "Credit Note":
            line.reasons.append("UNEXPECTED_NEGATIVE_CHARGE")
        if info["document_type"] in {"Invoice", "Debit Note"} and all(parties[k] for k in ("issuer", "recipient")):
            direction = _posting(record, fin["accounting_entity"], aliases, line.reasons)
            if direction and _read(old, "financial_attributes", "posting_type") not in {None, direction}:
                line.reasons.append("EXISTING_POSTING_DIRECTION_CONFLICT")
        if line.change_fields and merged.get("amount") is not None and merged.get("quantity") is not None and merged.get("unit_price") is not None:
            if Decimal(str(merged["quantity"])) * Decimal(str(merged["unit_price"])) != Decimal(str(merged["amount"])):
                line.reasons.append("PATCH_BREAKS_EXISTING_LINE_ARITHMETIC")
        patch = []
        for key in line.change_fields:
            if key in _MUTABLE and row.get(key) is not None:
                if key == "amount" and not row["currency"]:
                    line.reasons.append("AMENDMENT_CURRENCY_REQUIRED")
                prior = _read(old, "charge_details", key)
                if row[key] != prior:
                    patch.append({"path": f"/charge_details/{key}", "before": prior, "after": row[key],
                                  "evidence": line.evidence.get(f"line.{key}"),
                                  "authorized_by": line.evidence.get("line.change")})
            elif key in _MUTABLE:
                line.reasons.append(f"UNSUPPORTED_CHANGE_VALUE:{key}")
        line.patch = tuple(patch)
        if not line.reasons:
            line.operation = "UPDATE" if patch else "NO_CHANGE"
        return
    if line.change_fields or "line.change" in line.evidence:
        line.reasons.append("CHANGE_WITHOUT_UNIQUE_MATCH")
    if not row["charge_item"] or row["amount"] is None or not row["currency"]:
        line.reasons.append("REQUIRED_CHARGE_FIELDS_MISSING")
    if not any(info[k] for k in ("reference_no", "bl_no", "booking_no")):
        line.reasons.append("STABLE_DOCUMENT_ID_REQUIRED")
    if info["document_type"] == "Credit Note":
        _credit(line, ledger, aliases)
    else:
        if row["amount"] is not None and row["amount"] < 0:
            line.reasons.append("UNEXPECTED_NEGATIVE_CHARGE")
        fin["posting_type"] = _posting(record, fin["accounting_entity"], aliases, line.reasons)
        if fin["posting_type"]:
            fin["balance_effect"] = "INCREASE"
    if not line.reasons:
        line.operation = "CREATE"


def _group_key(line, aliases):
    if line.matched is not None:
        return ("ledger", _stable(line.matched))
    info, party, row, fin = (line.record[k] for k in _FIELDS)
    doc_id = next((_id(info[k]) for k in _IDENT_FIELDS if info[k]), None)
    if not doc_id or not row["charge_item"]:
        return None
    return (_party(fin["accounting_entity"], aliases), _party(party["issuer"], aliases),
            _party(party["recipient"], aliases), doc_id, normalized(row["charge_item"]),
            _id(row["line_no"]))


def _business_signature(line):
    row = line.record["charge_details"]
    info = line.record["document_info"]
    return (tuple(row[k] for k in ("amount", "currency", "payment_term", "quantity", "unit_price")),
            tuple(info[k] for k in ("document_type", "document_date", "credit_reference")),
            line.record["financial_attributes"]["posting_type"], line.change_fields)


def _duplicate_guard(lines, aliases):
    by_key = defaultdict(list)
    for line in lines:
        key = _group_key(line, aliases)
        if key is not None:
            by_key[key].append(line)
    for cluster in by_key.values():
        if len(cluster) < 2:
            continue
        within_source = Counter(x.source.name for x in cluster)
        different = len({_business_signature(x) for x in cluster}) != 1
        blocked = any(x.operation == "PENDING_REVIEW" for x in cluster)
        if max(within_source.values()) > 1 or different or blocked:
            code = "REPEATED_FEE_IN_DOCUMENT" if max(within_source.values()) > 1 else "CONFLICTING_BATCH_EVIDENCE"
            for line in cluster:
                line.operation = "PENDING_REVIEW"
                line.reasons.append(code)
            continue
        for line in cluster[1:]:
            line.operation = "NO_CHANGE"
            line.patch = ()
            line.notes.append(f"DUPLICATE_SUPPRESSED: {cluster[0].source.name}")


def _credit_budget(lines, ledger, aliases):
    def key(record):
        info, parties, charges, fin = (record[k] for k in _FIELDS)
        reference = info.get("credit_reference") if info.get("document_type") == "Credit Note" else info.get("reference_no")
        return (_party(fin.get("accounting_entity"), aliases), _id(reference),
                normalized(charge_name(charges.get("charge_item")) or ""), charges.get("currency"),
                _party(parties.get("issuer"), aliases), _party(parties.get("recipient"), aliases))

    prior = defaultdict(lambda: Decimal(0))
    remaining = {}
    for old in ledger:
        info, _, row, _ = (old[k] for k in _FIELDS)
        if info.get("document_type") == "Credit Note" and info.get("credit_reference"):
            prior[key(old)] += abs(Decimal(str(row["amount"])))
        elif info.get("document_type") in {"Invoice", "Debit Note"}:
            remaining[key(old)] = abs(Decimal(str(row["amount"])))
    groups = defaultdict(list)
    for line in lines:
        if (line.operation == "CREATE" and line.record["document_info"]["document_type"] == "Credit Note"):
            groups[key(line.record)].append(line)
    for k, group in groups.items():
        new = sum((abs(line.record["charge_details"]["amount"]) for line in group), Decimal(0))
        # Compute existing adjustments independent of input iteration order.
        if new + prior[k] > remaining.get(k, Decimal(0)):
            for line in group:
                line.reasons.append("CREDIT_BALANCE_EXCEEDED")
                line.operation = "PENDING_REVIEW"


def _blank_review(source, extraction, code, info=None, ledger_entity=None):
    record = _blank()
    record["financial_attributes"]["accounting_entity"] = ledger_entity
    return {
        "operation": "PENDING_REVIEW",
        **record,
        "audit_trail": {
            "source": source.name, "source_sha256": source.sha256, "ocr_status": source.ocr_status,
            "engine": extraction.engine, "reasons": list(dict.fromkeys([*source.issues, code])),
            "ai_reasoning": ["没有可安全生成账单的费用行，保留原始材料以便复核。"],
            "evidence": {}, "patch": [], "model_events": extraction.issues,
            "source_summary": info,
        },
    }


def _format(line, extraction):
    final = deepcopy(line.record)
    matched = line.matched
    if matched is not None and line.operation in {"UPDATE", "NO_CHANGE"}:
        final = {section: {**dict.fromkeys(keys), **deepcopy(matched[section])} for section, keys in _FIELDS.items()}
        if line.operation == "UPDATE":
            for change in line.patch:
                final["charge_details"][change["path"].rsplit("/", 1)[-1]] = change["after"]
    notes = []
    if line.tier:
        notes.append(f"匹配层级 {line.tier}。")
    if line.operation == "UPDATE":
        notes.append("仅更新来源明确授权且校验通过的字段，其余原值继承。")
    if line.operation == "CREATE":
        notes.append("费用行已通过证据、记账主体和账单冲突检查。")
    if line.operation == "PENDING_REVIEW":
        notes.append("此行需要人工判断，模拟入账时跳过。")
    notes.extend(line.notes)
    patch = list(line.patch) if line.operation == "UPDATE" else []
    return {
        "operation": line.operation,
        **final,
        "audit_trail": {
            "source": line.source.name, "source_sha256": line.source.sha256, "ocr_status": line.source.ocr_status,
            "engine": extraction.engine, "match_tier": line.tier,
            "matched_id": matched.get("record_id") if matched is not None else None,
            "basis_sha256": _stable(matched) if matched is not None else None,
            "reasons": list(dict.fromkeys(line.reasons)), "ai_reasoning": notes,
            "evidence": line.evidence, "patch": patch, "model_events": extraction.issues,
            "draft_patch": list(line.patch) if line.operation == "PENDING_REVIEW" else [],
        },
    }


def propose(sources, extractions, ledger, entity, party_aliases=None):
    validate_existing(ledger)
    aliases = {normalized(k): normalized(v) for k, v in (party_aliases or {}).items()}
    lines = []
    empty = []
    for source, extraction in zip(sources, extractions, strict=True):
        docs = extraction.extraction.documents
        if not any(document.charges for document in docs):
            if source.issues or docs or source.kind != "eml" or extraction.issues:
                empty.append(_blank_review(source, extraction, "NO_VERIFIED_CHARGE_ROWS", ledger_entity=entity))
            continue
        for document in docs:
            output = _prepare(source, document, extraction, entity, aliases)
            for line in output:
                _select(line, ledger, aliases)
                lines.append((line, extraction))
    # A failed attachment to the same mail could contain a competing amendment.
    for line, _ in lines:
        root = line.source.name.split("!", 1)[0]
        if any(src.name.startswith(f"{root}!") and src.issues for src in sources):
            line.reasons.append("RELATED_ATTACHMENT_REQUIRES_REVIEW")
            line.operation = "PENDING_REVIEW"
    _duplicate_guard([line for line, _ in lines], aliases)
    _credit_budget([line for line, _ in lines], ledger, aliases)
    records = [_format(line, extraction) for line, extraction in lines] + empty
    for record in records:
        audit = record["audit_trail"]
        # Stable IDs locate proposals, including source-specific evidence and status.
        audit["proposal_id"] = _stable(record)[:16]
    return records


def materialize(existing, proposals):
    """Apply this proposal batch to a copy with a compare-and-swap basis."""
    validate_existing(existing)
    result = deepcopy(existing)
    applied = set()
    for proposal in proposals:
        action = proposal["operation"]
        if action not in {"CREATE", "UPDATE"}:
            continue
        audit = proposal["audit_trail"]
        if action == "CREATE":
            key = "wl-" + audit["proposal_id"]
            if key not in applied and not any(row.get("record_id") == key for row in result):
                result.append({"record_id": key, **{section: deepcopy(proposal[section]) for section in _FIELDS}})
                applied.add(key)
            continue
        index = [i for i, row in enumerate(result) if _stable(row) == audit["basis_sha256"]]
        if len(index) != 1:
            raise ValueError("STALE_OR_AMBIGUOUS_LEDGER_BASIS")
        row = result[index[0]]["charge_details"]
        for change in audit["patch"]:
            section, field = change["path"].strip("/").split("/")
            if section != "charge_details" or field not in _MUTABLE or row.get(field) != change["before"]:
                raise ValueError("PATCH_PRECONDITION_FAILED")
            row[field] = change["after"]
    return result
