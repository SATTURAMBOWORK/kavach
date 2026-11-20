from pathlib import Path

import pytest

from app.core.config import get_settings
from app.models.verdict import SCAM_TYPES
from app.rag.documents import (
    example_document,
    load_all,
    load_examples,
    load_taxonomy,
    parse_advisory,
)

DATA = get_settings().kb_data_dir


def test_taxonomy_matches_scam_types():
    taxonomy = load_taxonomy(DATA / "taxonomy.yaml")
    assert tuple(taxonomy) == SCAM_TYPES
    for key, entry in taxonomy.items():
        assert entry["name"] and entry["description"], key
        assert entry["recommended_actions"], key


def test_every_advisory_parses_with_official_https_source():
    files = [p for p in (DATA / "advisories").glob("*.md") if p.name != "README.md"]
    assert files
    for path in files:
        doc = parse_advisory(path)
        assert doc.source_url.startswith("https://")
        assert doc.published is not None
        assert all(c.content.strip() for c in doc.chunks)


def test_advisory_is_split_into_sections():
    doc = parse_advisory(DATA / "advisories" / "certin-senior-citizens-2025.md")
    sections = [c.section for c in doc.chunks]
    assert "Smishing (SMS phishing)" in sections
    assert "Vishing (fraud phone calls)" in sections
    assert doc.publisher.startswith("Indian Computer Emergency Response Team")


def test_seed_examples_are_valid_and_balanced():
    examples = load_examples(DATA / "examples" / "seed.jsonl")
    assert len(examples) >= 30
    labels = [e.label for e in examples]
    assert labels.count("genuine") >= 8
    assert {e.scam_type for e in examples if e.scam_type} >= {"fake_kyc", "digital_arrest"}


def test_example_text_is_redacted_before_embedding():
    [otp_example] = [
        e for e in load_examples(DATA / "examples" / "seed.jsonl") if e.text.startswith("482913")
    ]
    assert "482913" not in example_document(otp_example).chunks[0].content


def test_load_all_ignores_readme():
    ids = [d.doc_id for d in load_all(DATA)]
    assert "advisory:README" not in ids
    assert len(ids) == len(set(ids))


def _write(tmp_path: Path, front: str, body: str = "## A\ntext") -> Path:
    p = tmp_path / "x.md"
    p.write_text(f"---\n{front}\n---\n{body}", encoding="utf-8")
    return p


GOOD = "title: T\npublisher: P\nsource_url: https://x.gov.in/a\ndate: 2025-01-01\nlang: en"


def test_rejects_non_https_source(tmp_path):
    with pytest.raises(ValueError, match="https"):
        parse_advisory(_write(tmp_path, GOOD.replace("https://", "http://")))


def test_rejects_unknown_scam_type(tmp_path):
    with pytest.raises(ValueError, match="unknown"):
        parse_advisory(_write(tmp_path, GOOD + "\nscam_types: [made_up]"))


def test_long_sections_are_split(tmp_path):
    body = "## Big\n" + "\n\n".join("word " * 100 for _ in range(10))
    doc = parse_advisory(_write(tmp_path, GOOD, body))
    assert len(doc.chunks) > 1
    assert all(c.section == "Big" for c in doc.chunks)


def test_rejects_genuine_example_with_scam_type(tmp_path):
    p = tmp_path / "e.jsonl"
    p.write_text(
        '{"id": "a", "label": "genuine", "scam_type": "lottery", "lang": "en", '
        '"channel": "sms", "text": "hi"}\n',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="genuine"):
        load_examples(p)
