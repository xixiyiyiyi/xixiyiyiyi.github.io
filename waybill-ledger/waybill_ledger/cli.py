import argparse
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile

import simplejson

from .extract import LangChainExtractor
from .ledger import materialize
from .ocr import HttpOcr
from .run import run
from .types import json_text


def read_json(path, default):
    if not path:
        return default
    with Path(path).open(encoding="utf-8") as stream:
        return simplejson.load(stream, use_decimal=True)


def _write_new(path, data):
    target = Path(path).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    stored = None
    try:
        with NamedTemporaryFile(dir=target.parent, encoding="utf-8", mode="w", delete=False) as stream:
            stored = Path(stream.name)
            stream.write(data + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        # Publishing the complete file with a hard link also refuses overwrites.
        os.link(stored, target)
    finally:
        if stored is not None:
            stored.unlink(missing_ok=True)


def build_parser():
    parser = argparse.ArgumentParser(description="Create evidence-backed freight ledger proposals.")
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--entity", required=True, help="Exact accounting entity")
    parser.add_argument("--existing", type=Path, help="Existing ledger JSON array")
    parser.add_argument("--party-aliases", type=Path, help="JSON object mapping observed name to canonical name")
    parser.add_argument("--mode", choices=("rules", "assist", "model"), default="rules")
    parser.add_argument("--ocr-endpoint", default=os.getenv("WAYBILL_OCR_ENDPOINT"))
    parser.add_argument("--ocr-url-map", type=Path, help="JSON object: attachment path or SHA-256 -> signed URL")
    parser.add_argument("--ocr-host", action="append", default=[], help="Allowed storage host (repeatable)")
    parser.add_argument("--output", type=Path, help="New proposals JSON file. Defaults to stdout.")
    parser.add_argument("--audit-out", type=Path, help="New JSON file with all input text blocks")
    parser.add_argument("--ledger-out", type=Path, help="New, simulated ledger snapshot")
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        ledger = read_json(args.existing, [])
        aliases = read_json(args.party_aliases, {})
        if not isinstance(aliases, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in aliases.items()):
            raise ValueError("Party aliases must be a string-to-string JSON object.")
        targets = [p.resolve() for p in (args.output, args.audit_out, args.ledger_out) if p]
        if len(set(targets)) != len(targets):
            raise ValueError("Output paths must be distinct.")
        for path in targets:
            if path.exists():
                raise FileExistsError(f"Output already exists: {path}")
        ocr = None
        if args.ocr_endpoint or args.ocr_url_map:
            if not (args.ocr_endpoint and args.ocr_url_map and args.ocr_host):
                raise ValueError("OCR requires an endpoint, a URL mapping and at least one storage hostname.")
            urls = read_json(args.ocr_url_map, {})
            if not isinstance(urls, dict) or not all(isinstance(value, str) for value in urls.values()):
                raise ValueError("OCR URL mapping must be a string-to-string JSON object.")
            ocr = HttpOcr(args.ocr_endpoint, args.ocr_host, urls)
        model = None
        if args.mode != "rules":
            name, key = os.getenv("WAYBILL_MODEL"), os.getenv("WAYBILL_API_KEY")
            if not name or not key:
                raise ValueError("Configure WAYBILL_MODEL and WAYBILL_API_KEY for model use.")
            model = LangChainExtractor.from_config(name, os.getenv("WAYBILL_BASE_URL"), key)
        proposals, audits = run(args.files, ledger, args.entity, ocr=ocr, model=model, mode=args.mode, aliases=aliases)
        outputs = [
            (args.output, proposals),
            (args.audit_out, audits),
            (args.ledger_out, materialize(ledger, proposals) if args.ledger_out else None),
        ]
        serialized = [(path, json_text(data, pretty=True)) for path, data in outputs if data is not None]
        for path, data in serialized:
            if path:
                _write_new(path, data)
            else:
                print(data)
    except (ValueError, OSError) as exc:
        print(f"waybill-ledger: {exc}", file=sys.stderr)
        return 2
    return 0
