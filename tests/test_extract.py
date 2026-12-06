"""Extract pipeline tests — LLM/Dify HTTP bypassed via raw_response_provider."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
import yaml

from meeting_demo.extract import ExtractError, run_extract
from meeting_demo.validate_extraction import evaluate_extraction

SOURCE_SNIP = "本会合の進め方について了承した。事務局が次回資料を用意する。"


def _write_fixture(tmp_path: Path) -> dict[str, Path]:
    sources = {
        "meetings": [
            {
                "id": "wg01",
                "title": "テスト会合",
                "date": "2026-10-01",
                "docs": [],
            }
        ]
    }
    sources_path = tmp_path / "sources.yaml"
    sources_path.write_text(yaml.safe_dump(sources, allow_unicode=True), encoding="utf-8")

    topics_path = tmp_path / "topics.yaml"
    topics_path.write_text("topics: []\n", encoding="utf-8")

    processed = tmp_path / "processed"
    processed.mkdir()
    (processed / "wg01_minutes.txt").write_text(SOURCE_SNIP + "\n", encoding="utf-8")

    return {
        "sources": sources_path,
        "topics": topics_path,
        "processed": processed,
        "output": tmp_path / "out",
        "db": tmp_path / "demo.db",
    }


def _good_json() -> str:
    return json.dumps(
        {
            "meeting_id": "wg01",
            "meeting_date": "2026-10-01",
            "model": "will-be-overwritten",
            "prompt_version": "wrong",
            "decisions": [
                {
                    "id": "wg01-D01",
                    "summary": "進め方を了承",
                    "evidence": "本会合の進め方について了承した。",
                    "speaker_role": "座長",
                    "topic_ids": [],
                }
            ],
            "actions": [
                {
                    "id": "wg01-A01",
                    "summary": "次回資料",
                    "owner_role": "事務局",
                    "due": None,
                    "evidence": "事務局が次回資料を用意する。",
                    "topic_ids": [],
                }
            ],
            "issues": [],
            "risks": [],
        },
        ensure_ascii=False,
    )


def test_run_extract_saves_json_and_sqlite(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)

    result = run_extract(
        meeting_id="wg01",
        model_alias="api",
        sources_path=paths["sources"],
        topics_path=paths["topics"],
        processed_dir=paths["processed"],
        output_dir=paths["output"],
        db_path=paths["db"],
        raw_response_provider=lambda _inputs: _good_json(),
    )

    assert result["status"] == "PASS"
    out = paths["output"] / "wg01__api.json"
    assert out.is_file()
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["prompt_version"] == "extract_v1"
    assert payload["model"] == "openai"  # default from env util / resolve_model_label
    assert payload["meeting_id"] == "wg01"

    conn = sqlite3.connect(paths["db"])
    try:
        n_items = conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
        n_runs = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
        n_meetings = conn.execute("SELECT COUNT(*) FROM meetings").fetchone()[0]
    finally:
        conn.close()
    assert n_items == 2
    assert n_runs == 1
    assert n_meetings == 1


def test_run_extract_marks_unverified_evidence(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    bad = json.loads(_good_json())
    bad["decisions"][0]["evidence"] = "これは原文に無い文"

    result = run_extract(
        meeting_id="wg01",
        model_alias="local",
        sources_path=paths["sources"],
        topics_path=paths["topics"],
        processed_dir=paths["processed"],
        output_dir=paths["output"],
        db_path=paths["db"],
        raw_response_provider=lambda _inputs: json.dumps(bad, ensure_ascii=False),
    )
    assert result["status"] == "WARN"
    payload = result["payload"]
    assert payload["decisions"][0]["evidence_unverified"] is True
    assert payload["model"].startswith("ollama:")

    saved = json.loads((paths["output"] / "wg01__local.json").read_text(encoding="utf-8"))
    assert saved["decisions"][0]["evidence_unverified"] is True


def test_run_extract_schema_fail(tmp_path: Path) -> None:
    paths = _write_fixture(tmp_path)
    with pytest.raises(ExtractError) as ei:
        run_extract(
            meeting_id="wg01",
            model_alias="api",
            sources_path=paths["sources"],
            topics_path=paths["topics"],
            processed_dir=paths["processed"],
            output_dir=paths["output"],
            db_path=paths["db"],
            raw_response_provider=lambda _inputs: '{"meeting_id":"wg01"}',
        )
    assert ei.value.status == "FAIL"
    assert not (paths["output"] / "wg01__api.json").exists()


def test_generation_and_evaluation_are_separated() -> None:
    """Smoke: evaluation module does not import dify_client (generation)."""
    import meeting_demo.validate_extraction as ve

    source = ve.__file__
    text = Path(source).read_text(encoding="utf-8")
    assert "dify_client" not in text
    assert "run_workflow" not in text
    # evaluate_extraction is usable without network
    payload = json.loads(_good_json())
    out = evaluate_extraction(payload, SOURCE_SNIP)
    assert out["overall"]["status"] in {"PASS", "WARN", "FAIL"}
