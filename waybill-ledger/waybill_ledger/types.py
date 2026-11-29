from dataclasses import dataclass, field
from hashlib import sha256
from typing import Literal

import simplejson
from pydantic import BaseModel, ConfigDict, Field


def digest(value: bytes) -> str:
    return sha256(value).hexdigest()


def json_text(value, *, pretty=False, sorted_keys=False) -> str:
    return simplejson.dumps(
        value, ensure_ascii=False, use_decimal=True, allow_nan=False,
        indent=2 if pretty else None, sort_keys=sorted_keys,
    )


@dataclass(frozen=True)
class Block:
    id: str
    location: str
    text: str
    cells: tuple[str, ...] = ()
    origin: str = "native"
    confidence: float | None = None


@dataclass
class Source:
    name: str
    kind: str
    sha256: str
    blocks: list[Block] = field(default_factory=list)
    issues: list[str] = field(default_factory=list)
    ocr_status: str | None = None

    def put(self, location, text, cells=(), origin="native", confidence=None):
        if not text.strip():
            return
        key = digest(f"{self.name}\0{self.sha256}\0{location}\0{len(self.blocks)}".encode())[:16]
        self.blocks.append(Block(key, location, text, tuple(cells), origin, confidence))


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(min_length=1, max_length=300)
    block_id: str
    quote: str = Field(min_length=1, max_length=1200)


class CandidateLine(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fields: dict[str, Claim]
    change: Claim | None = None


class CandidateDocument(BaseModel):
    model_config = ConfigDict(extra="forbid")
    header: dict[str, Claim]
    charges: list[CandidateLine] = Field(max_length=300)


class Extraction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    documents: list[CandidateDocument] = Field(max_length=40)


@dataclass
class ExtractionResult:
    extraction: Extraction
    engine: Literal["rules", "model"]
    issues: list[str] = field(default_factory=list)
    calls: int = 0
    elapsed_ms: int | None = None
    tokens: dict[str, int] = field(default_factory=dict)
