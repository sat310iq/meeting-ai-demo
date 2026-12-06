"""Deterministic tests for schema + evidence evaluation (no LLM)."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest

from meeting_demo.validate_extraction import (
    annotate_evidence_unverified,
    evaluate_extraction,
    parse_extraction_json,
    validate_evidence,
    validate_schema,
)

SCHEMA = Path(__file__).resolve().parents[1] / "schemas" / "extraction.schema.json"

SOURCE = (
    "本日の方針を了承した。次回までに事務局が資料を修正する。"
    "利用者への影響が懸念されるとの指摘があった。"
)


def _valid_payload() -> dict:
    return {
        "meeting_id": "wg01",
        "meeting_date": "2026-10-01",
        "model": "openai",
        "prompt_version": "extract_v1",
        "decisions": [
            {
                "id": "wg01-D01",
                "summary": "方針を了承",
                "evidence": "本日の方針を了承した。",
                "speaker_role": "座長",
                "topic_ids": [],
            }
        ],
        "actions": [
            {
                "id": "wg01-A01",
                "summary": "資料修正",
                "owner_role": "事務局",
                "due": None,
                "evidence": "次回までに事務局が資料を修正する。",
                "topic_ids": [],
            }
        ],
        "issues": [],
        "risks": [
            {
                "id": "wg01-R01",
                "summary": "利用者影響",
                "evidence": "利用者への影響が懸念されるとの指摘があった。",
                "severity": "medium",
                "topic_ids": [],
            }
        ],
    }


def test_parse_extraction_json_strips_fence() -> None:
    raw = '```json\n{"meeting_id":"wg01","x":1}\n```'
    data = parse_extraction_json(raw)
    assert data["meeting_id"] == "wg01"


def test_validate_schema_pass() -> None:
    result = validate_schema(_valid_payload(), schema_path=SCHEMA)
    assert result["status"] == "PASS"


def test_validate_schema_fail_missing_field() -> None:
    bad = _valid_payload()
    del bad["decisions"]
    result = validate_schema(bad, schema_path=SCHEMA)
    assert result["status"] == "FAIL"
    assert result["repair_hint"]


def test_validate_evidence_pass() -> None:
    result = validate_evidence(_valid_payload(), SOURCE)
    assert result["status"] == "PASS"
    assert result["evidence"]["verified_rate"] == 1.0


def test_validate_evidence_warn_and_annotate() -> None:
    payload = _valid_payload()
    payload["decisions"][0]["evidence"] = "存在しない引用文"
    annotated, mismatches = annotate_evidence_unverified(payload, SOURCE)
    assert len(mismatches) == 1
    assert annotated["decisions"][0]["evidence_unverified"] is True
    # Original must not be mutated
    assert "evidence_unverified" not in payload["decisions"][0]

    result = validate_evidence(payload, SOURCE)
    assert result["status"] == "WARN"
    assert result["evidence"]["mismatches"] == 1


def test_validate_evidence_fail_empty_source() -> None:
    result = validate_evidence(_valid_payload(), "   ")
    assert result["status"] == "FAIL"


def test_evaluate_extraction_overall_pass() -> None:
    out = evaluate_extraction(_valid_payload(), SOURCE, schema_path=SCHEMA)
    assert out["overall"]["status"] == "PASS"
    assert out["payload"] is not None
    assert out["payload"]["prompt_version"] == "extract_v1"


def test_evaluate_extraction_schema_fail_skips_save_payload() -> None:
    bad = copy.deepcopy(_valid_payload())
    bad["risks"][0]["severity"] = "extreme"
    out = evaluate_extraction(bad, SOURCE, schema_path=SCHEMA)
    assert out["overall"]["status"] == "FAIL"
    assert out["payload"] is None


def test_empty_arrays_are_valid() -> None:
    payload = _valid_payload()
    payload["decisions"] = []
    payload["actions"] = []
    payload["issues"] = []
    payload["risks"] = []
    assert validate_schema(payload, schema_path=SCHEMA)["status"] == "PASS"
    assert validate_evidence(payload, SOURCE)["status"] == "PASS"


def test_parse_invalid_json_raises() -> None:
    with pytest.raises(ValueError, match="not valid JSON"):
        parse_extraction_json("{not json")
