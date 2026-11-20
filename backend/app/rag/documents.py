"""Load the knowledge base from data/: advisories (Markdown), examples (JSONL), taxonomy."""

import json
import re
from datetime import date
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator

from app.core.redaction import redact
from app.models.verdict import SCAM_TYPES, Language

MAX_CHUNK_CHARS = 1500
_FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)


class Chunk(BaseModel):
    index: int
    section: str | None
    content: str

    def embedding_text(self, title: str) -> str:
        heading = f"{title} — {self.section}" if self.section else title
        return f"{heading}\n{self.content}"


class Document(BaseModel):
    doc_id: str
    kind: Literal["advisory", "example"]
    title: str
    source_url: str | None = None
    publisher: str | None = None
    published: date | None = None
    lang: Language
    scam_types: list[str] = Field(default_factory=list)
    label: Literal["scam", "genuine"] | None = None
    chunks: list[Chunk]


class AdvisoryMeta(BaseModel):
    title: str
    publisher: str
    source_url: str
    date: date
    lang: Language
    scam_types: list[str] = Field(default_factory=list)

    @field_validator("source_url")
    @classmethod
    def _https(cls, v: str) -> str:
        if not v.startswith("https://"):
            raise ValueError("source_url must be an https:// link to the official source")
        return v

    @field_validator("scam_types")
    @classmethod
    def _known_types(cls, v: list[str]) -> list[str]:
        unknown = set(v) - set(SCAM_TYPES)
        if unknown:
            raise ValueError(f"unknown scam_types: {sorted(unknown)}")
        return v


class Example(BaseModel):
    id: str
    label: Literal["scam", "genuine"]
    scam_type: str | None
    lang: Language
    channel: Literal["sms", "whatsapp", "call_transcript", "email"]
    text: str
    notes: str = ""
    reviewed: bool = False

    @field_validator("scam_type")
    @classmethod
    def _known_type(cls, v: str | None) -> str | None:
        if v is not None and v not in SCAM_TYPES:
            raise ValueError(f"unknown scam_type {v!r}")
        return v


def _split_long(text: str, limit: int = MAX_CHUNK_CHARS) -> list[str]:
    """Split on blank lines so no piece is longer than `limit` (unless one paragraph is)."""
    pieces, current = [], ""
    for para in re.split(r"\n\s*\n", text.strip()):
        if current and len(current) + len(para) + 2 > limit:
            pieces.append(current)
            current = para
        else:
            current = f"{current}\n\n{para}" if current else para
    if current:
        pieces.append(current)
    return pieces


def parse_advisory(path: Path) -> Document:
    raw = path.read_text(encoding="utf-8")
    m = _FRONT_MATTER.match(raw)
    if not m:
        raise ValueError(f"{path.name}: missing YAML front matter")
    meta = AdvisoryMeta.model_validate(yaml.safe_load(m.group(1)))
    body = raw[m.end() :]

    # Split into "## " sections. Text before the first section (title, intro) is kept only if
    # it has more than a heading.
    parts = re.split(r"^##\s+(.+?)\s*$", body, flags=re.MULTILINE)
    sections: list[tuple[str | None, str]] = []
    intro = re.sub(r"^#\s+.*$", "", parts[0], flags=re.MULTILINE).strip()
    if intro:
        sections.append((None, intro))
    sections += [(parts[i].strip(), parts[i + 1].strip()) for i in range(1, len(parts), 2)]

    chunks: list[Chunk] = []
    for section, text in sections:
        for piece in _split_long(text):
            chunks.append(Chunk(index=len(chunks), section=section, content=piece))
    if not chunks:
        raise ValueError(f"{path.name}: no content")

    return Document(
        doc_id=f"advisory:{path.stem}",
        kind="advisory",
        title=meta.title,
        source_url=meta.source_url,
        publisher=meta.publisher,
        published=meta.date,
        lang=meta.lang,
        scam_types=meta.scam_types,
        chunks=chunks,
    )


def load_examples(path: Path) -> list[Example]:
    examples, seen = [], set()
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            ex = Example.model_validate(json.loads(line))
        except Exception as exc:
            raise ValueError(f"{path.name} line {n}: {exc}") from exc
        if ex.id in seen:
            raise ValueError(f"{path.name} line {n}: duplicate id {ex.id}")
        if (ex.label == "genuine") != (ex.scam_type is None):
            raise ValueError(f"{path.name} line {n}: genuine examples must have scam_type null")
        seen.add(ex.id)
        examples.append(ex)
    return examples


def example_document(ex: Example) -> Document:
    kind = ex.scam_type or "genuine"
    return Document(
        doc_id=f"example:{ex.id}",
        kind="example",
        title=f"Example {ex.id}: {ex.label} ({kind}, {ex.channel})",
        lang=ex.lang,
        scam_types=[ex.scam_type] if ex.scam_type else [],
        label=ex.label,
        # Redacted like any user input, so OTP-like numbers never reach the embedding API.
        chunks=[Chunk(index=0, section=None, content=redact(ex.text).text)],
    )


def load_taxonomy(path: Path) -> dict[str, dict]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_all(data_dir: Path) -> list[Document]:
    docs = [
        parse_advisory(p)
        for p in sorted((data_dir / "advisories").glob("*.md"))
        if p.name.lower() != "readme.md"
    ]
    for p in sorted((data_dir / "examples").glob("*.jsonl")):
        docs += [example_document(ex) for ex in load_examples(p)]
    return docs
