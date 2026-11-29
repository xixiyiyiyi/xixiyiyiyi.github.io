"""Run the synthetic benchmark and render the demo's embedded case data."""
import argparse
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from waybill_ledger.ocr import decode_ocr
from waybill_ledger.run import run
from waybill_ledger.types import json_text

from .fixtures import ENTITY, cases, existing


def evaluate(directory):
    suite, payloads = cases(directory)
    corpus, failures, counter = [], [], Counter()
    rows_counted = numeric_counterexample = expected_pending = wrongful_auto = 0
    for case_id, title, tag, story, paths, expected, reason in suite:
        records, audit = run(paths, existing(), ENTITY, ocr=lambda src: decode_ocr(payloads[src.name]))
        status = [record["operation"] for record in records]
        reasons = [note for record in records for note in record["audit_trail"]["reasons"]]
        correct = expected == status and (not reason or reason in reasons)
        if not correct:
            failures.append({"case": case_id, "expected": expected, "actual": status, "reasons": reasons})
        counter.update(status)
        rows_counted += len(records)
        for expected_status, record in zip(expected, records):
            if expected_status == "PENDING_REVIEW":
                expected_pending += 1
                if record["charge_details"]["amount"] is not None:
                    numeric_counterexample += 1
                if record["operation"] in {"CREATE", "UPDATE"}:
                    wrongful_auto += 1
        corpus.append({"id": case_id, "title": title, "tag": tag, "story": story, "expected": expected,
                       "records": records, "sources": audit["sources"]})
    summary = {
        "cases": len(suite), "cases_passed": len(suite) - len(failures), "results": rows_counted,
        "operations": dict(counter), "expected_review_rows_seen": expected_pending,
        "wrongful_auto_on_review_rows": wrongful_auto, "numeric_only_false_accepts": numeric_counterexample,
        "input": "Synthetic regression corpus; OCR page content is fixture replay except as noted in docs.",
        "failures": failures,
    }
    return {"summary": summary, "cases": corpus}


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--write", type=Path, help="Project destination for demo/data.js and docs/evaluation.json")
    parser.add_argument("--examples", type=Path, help="Keep generated fixture files in this folder")
    args = parser.parse_args(argv)
    if args.examples:
        data = evaluate(args.examples)
    else:
        with TemporaryDirectory(prefix="waybill-eval-") as temp:
            data = evaluate(Path(temp))
    if args.write:
        (args.write / "demo" / "data.js").write_text("window.WAYBILL = " + json_text(data) + ";\n", encoding="utf-8")
        (args.write / "docs" / "evaluation.json").write_text(json_text(data["summary"], pretty=True) + "\n", encoding="utf-8")
    print(json_text(data["summary"], pretty=True))
    return int(bool(args.check and data["summary"]["failures"]))


if __name__ == "__main__":
    raise SystemExit(main())
