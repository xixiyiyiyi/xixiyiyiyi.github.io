from copy import deepcopy
from decimal import Decimal
from pathlib import Path
import shutil
import subprocess

from jsonschema import Draft202012Validator
import pytest
import simplejson

from examples.bench import evaluate
from examples.fixtures import ENTITY, billing, existing, packet, word
from waybill_ledger.cli import main
from waybill_ledger.ledger import materialize, number
from waybill_ledger.run import run


def test_acceptance_matrix(tmp_path):
    result = evaluate(tmp_path)
    assert result["summary"]["failures"] == []
    assert result["summary"]["cases"] == 27
    assert result["summary"]["wrongful_auto_on_review_rows"] == 0
    schema = simplejson.loads((Path(__file__).parents[1] / "docs" / "proposals.schema.json").read_text())
    validator = Draft202012Validator(schema)
    validator.check_schema(schema)
    for case in result["cases"]:
        validator.validate(case["records"])
    scan = next(case for case in result["cases"] if case["id"] == "scan")["records"][0]
    assert scan["charge_details"]["amount"] == Decimal("40.00")
    assert scan["audit_trail"]["evidence"]["line.amount"]["raw_value"] == "4O.00"
    credit = next(case for case in result["cases"] if case["id"] == "credit")["records"][0]
    assert credit["financial_attributes"]["posting_type"] == "AR"
    assert credit["financial_attributes"]["balance_effect"] == "DECREASE"
    nested = result["cases"][0]["records"][1]
    assert nested["audit_trail"]["source"] == "freight-inbox.eml!forwarded.eml!terminal-charges.xlsx"
    assert nested["audit_trail"]["evidence"]["line.amount"]["location"] == "Sheet Freight detail / row 7"
    base, combined = result["cases"][:2]
    assert base["snapshot"] == {"before": 35, "after": 40, "currency": "USD"}
    assert combined["snapshot"] == {"before": 35, "after": 35, "currency": "USD"}
    assert combined["sources"][:3] == base["sources"]
    assert combined["records"][1:3] == base["records"][1:3]
    for record in (combined["records"][0], combined["records"][-1]):
        assert "CONFLICTING_BATCH_EVIDENCE" in record["audit_trail"]["reasons"]
        assert record["audit_trail"]["patch"] == []


def test_materialized_patch_is_atomic_and_field_scoped(tmp_path):
    ledger = existing()
    records, audit = run([packet(tmp_path)], ledger, ENTITY)
    snapshot = materialize(ledger, records)
    assert [x["path"] for x in records[0]["audit_trail"]["patch"]] == ["/charge_details/amount"]
    expected = deepcopy(ledger[0])
    expected["charge_details"]["amount"] = Decimal("40.00")
    assert snapshot[0] == expected
    assert ledger[0]["charge_details"]["amount"] == 35
    assert len(snapshot) == 4
    assert len(audit["sources"]) == 3
    stale = deepcopy(ledger)
    stale[0]["erp_metadata"]["version"] = 9
    with pytest.raises(ValueError, match="STALE_OR_AMBIGUOUS_LEDGER_BASIS"):
        materialize(stale, records)


def test_cli_emits_numeric_json_and_refuses_overwrite(tmp_path):
    source = packet(tmp_path)
    proposals = tmp_path / "proposals.json"
    snapshot = tmp_path / "after.json"
    args = [str(source), "--entity", ENTITY, "--existing", str(tmp_path / "existing.json"), "--output", str(proposals),
            "--ledger-out", str(snapshot)]
    assert main(args) == 0
    with proposals.open() as stream:
        result = simplejson.load(stream, use_decimal=True)
    assert isinstance(result[0]["charge_details"]["amount"], Decimal)
    assert main(args) == 2
    assert len(simplejson.loads(snapshot.read_text())) == 4


@pytest.mark.parametrize(("text", "expected"), [
    ("1,234.50", "1234.50"), ("1.234,50", "1234.50"), ("12,25", "12.25"), ("1 250,25", "1250.25"),
    ("(16.25)", "-16.25"), ("１２０．５０", "120.50"),
    ("1.234", None), ("NaN", None), ("Infinity", None), ("40O.00", None), ("1e4", None),
])
def test_money_formats_without_guessing(text, expected):
    assert number(text) == (Decimal(expected) if expected is not None else None)


def test_xlsx_with_uncached_formula_is_reviewed(tmp_path):
    from openpyxl import Workbook
    source = tmp_path / "broken-formula.xlsx"
    book = Workbook()
    book.active.append(["Charge", "Amount", "Currency"])
    book.active.append(["Doc Fee", "=SUM(10,20)", "USD"])
    book.save(source)
    result, audit = run([source], [], ENTITY)
    assert result[0]["operation"] == "PENDING_REVIEW"
    assert "PARSE_FAILURE:WORKBOOK_FORMULA_WITHOUT_CACHE" in audit["sources"][0]["issues"]


def test_mac_word_97_doc_roundtrip(tmp_path):
    textutil = shutil.which("textutil")
    if not textutil:
        pytest.skip("macOS fixture creation requires textutil")
    source = word(tmp_path / "source.docx", billing("DOC-97", totals=[("Total", "USD 40.00")]))
    target = tmp_path / "converted.doc"
    subprocess.run([textutil, "-convert", "doc", "-output", str(target), str(source)], check=True)
    assert target.read_bytes()[:8] == bytes.fromhex("d0cf11e0a1b11ae1")
    records, _ = run([target], [], ENTITY)
    assert records[0]["operation"] == "CREATE"
    assert records[0]["document_info"]["reference_no"] == "DOC-97"


def test_archive_and_demo_uses_no_network_resources():
    demo = Path(__file__).parents[1] / "demo" / "index.html"
    assert "https://" not in demo.read_text()
