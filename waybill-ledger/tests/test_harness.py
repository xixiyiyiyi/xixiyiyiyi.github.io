from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread

from langchain_core.runnables import RunnableLambda
import pytest

from examples.fixtures import ENTITY, billing, lines, ocr_pages
from waybill_ledger.extract import LangChainExtractor, rule_extract
from waybill_ledger.ledger import propose
from waybill_ledger.ocr import HttpOcr, OcrError, decode_ocr
from waybill_ledger.types import CandidateDocument, CandidateLine, Claim, Extraction, Source


class FakeChat:
    def __init__(self, response):
        self.response = response

    def with_structured_output(self, schema, **kwargs):
        assert schema is Extraction
        assert kwargs == {"method": "json_mode", "include_raw": True}
        return RunnableLambda(self.response)


def test_model_gets_bounded_schema_retry_then_rule_fallback():
    source = Source("cost.xlsx", "xlsx", "abc")
    for i, line in enumerate(lines(billing("INV-88")), 1):
        source.put(str(i), line)
    seen = []

    def bad(prompt):
        seen.append(prompt.messages)
        assert prompt.messages[0].type == "system"
        assert prompt.messages[1].type == "human"
        return {"parsed": None, "parsing_error": "schema required"}

    outcome = LangChainExtractor(FakeChat(bad)).extract(source, rule_extract(source))
    assert outcome.calls == 2 and outcome.engine == "rules"
    assert "MODEL_SCHEMA_FAILURE" in outcome.issues
    assert "Previous output failed schema validation" in seen[1][1].content
    assert propose([source], [outcome], [], ENTITY)[0]["operation"] == "CREATE"


def test_unsupported_model_candidate_held_and_spoofed_amount_ignored():
    source = Source("model-only.eml", "eml", "abc")
    source.put("Body / line 1", "Operator prose says a Doc Fee of USD 140.00.")
    block = source.blocks[0]
    extraction = Extraction(documents=[CandidateDocument(header={}, charges=[CandidateLine(fields={
        "charge_item": Claim(value="Doc Fee", block_id=block.id, quote=block.text),
        "currency": Claim(value="USD", block_id=block.id, quote=block.text),
        "amount": Claim(value="40.00", block_id=block.id, quote=block.text),
    })])])
    outcome = LangChainExtractor(FakeChat(lambda _: {"parsed": extraction})).extract(source, rule_extract(source))
    row = propose([source], [outcome], [], ENTITY)[0]
    assert row["operation"] == "PENDING_REVIEW"
    assert row["charge_details"]["amount"] is None
    assert "PARTIAL_VALUE:amount" in row["audit_trail"]["reasons"]
    assert "MODEL_EVIDENCE_REVIEW" in row["audit_trail"]["reasons"]


def test_valid_model_output_is_equivalent_to_rules_when_evidence_agrees():
    source = Source("agreed.xlsx", "xlsx", "xyz")
    for index, text in enumerate(lines(billing("AGREED-01")), 1):
        source.put(f"row {index}", text)
    baseline = rule_extract(source)
    outcome = LangChainExtractor(FakeChat(lambda _: {"parsed": baseline.extraction})).extract(source, baseline)
    assert outcome.engine == "model"
    from_model = propose([source], [outcome], [], ENTITY)
    assert from_model[0]["operation"] == "CREATE"
    assert from_model[0]["charge_details"] == propose([source], [baseline], [], ENTITY)[0]["charge_details"]


@contextmanager
def service(payload):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, json.loads(raw)))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(payload).encode())

        def log_message(self, *args):
            return

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        t = Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/ai/process", seen
        finally:
            server.shutdown()
            t.join()


def test_ocr_post_contract_and_safe_url_resolution():
    source = Source("forward.eml!image.png", "png", "abc")
    url = "https://fixtures.example.test/scan.png?token=synthetic"
    with service(ocr_pages(billing("REAL-POST"))) as (endpoint, seen):
        client = HttpOcr(endpoint, ["fixtures.example.test"], {source.name: url})
        result, status = client(source)
        assert result[0].origin == "ocr" and status == "RAW_PAGES"
        assert seen == [("/ai/process", {"file": url, "task": "orderChange", "callBack": "", "taskType": ""})]
        with pytest.raises(OcrError, match="OCR_URL_NOT_ALLOWED"):
            HttpOcr(endpoint, ["fixtures.example.test"], {source.name: "https://other.example.test/a"})(source)
        assert len(seen) == 1


def test_ocr_splits_raw_tables_and_protects_unknown_envelope():
    data = {"data": {"pages": [{"page": 3, "tables": [{"rows": [[{"text": "THC"}, "", {"text": "20.00"}]]}]}]}}
    result, status = decode_ocr(data)
    assert status == "RAW_PAGES"
    assert result[0].cells == ("THC", "", "20.00")
    assert result[0].location == "p.3 / table 1 / row 1"
    with pytest.raises(OcrError, match="OCR_PROVIDER_REJECTED"):
        decode_ocr({"success": False, "message": "private request details"})
    with pytest.raises(OcrError, match="OCR_ASYNC_RESULT_UNAVAILABLE"):
        decode_ocr({"success": True, "task_id": "123"})
