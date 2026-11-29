from dataclasses import asdict
from time import perf_counter

from .extract import rule_extract
from .ingest import ingest
from .ledger import propose


def run(paths, ledger, entity, *, ocr=None, model=None, mode="rules", aliases=None):
    if mode not in {"rules", "assist", "model"} or (mode != "rules" and model is None):
        raise ValueError("A model must be configured for assist/model mode.")
    if not entity.strip():
        raise ValueError("Accounting entity is required.")
    started = perf_counter()
    sources = ingest(paths, ocr=ocr)
    extractions = []
    for source in sources:
        baseline = rule_extract(source)
        bills = [d for d in baseline.extraction.documents if d.charges]
        run_model = mode == "model" or (mode == "assist" and not bills)
        if source.blocks and run_model:
            baseline = model.extract(source, baseline)
        extractions.append(baseline)
    records = propose(sources, extractions, ledger, entity, aliases)
    by_source = [
        {
            **asdict(source),
            "extractor": outcome.engine,
            "model_calls": outcome.calls,
            "model_elapsed_ms": outcome.elapsed_ms,
            "model_tokens": outcome.tokens,
            "extraction_events": outcome.issues,
        }
        for source, outcome in zip(sources, extractions, strict=True)
    ]
    return records, {
        "sources": by_source,
        "entity": entity,
        "mode": mode,
        "duration_ms": round((perf_counter() - started) * 1000),
    }
