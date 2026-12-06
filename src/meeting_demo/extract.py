"""Per-meeting extraction: call Dify → validate → save (JSON + SQLite).

Generation (Dify HTTP) and evaluation (schema/evidence) live in separate modules.
Real Dify is not exercised in CI; use mocks for HTTP.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path
from typing import Any

import yaml

from meeting_demo.dify_client import (
    DifyClientError,
    extract_output_text,
    run_workflow,
)
from meeting_demo.envutil import load_dotenv
from meeting_demo.store import (
    DEFAULT_DB_PATH,
    connect,
    dump_payload_json,
    replace_extraction,
    upsert_meeting,
)
from meeting_demo.validate_extraction import (
    evaluate_extraction,
    parse_extraction_json,
    structured_result,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCES = REPO_ROOT / "config" / "sources.yaml"
DEFAULT_TOPICS = REPO_ROOT / "config" / "topics.yaml"
DEFAULT_PROCESSED = REPO_ROOT / "data" / "processed"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "outputs" / "extract"
PROMPT_VERSION = "extract_v1"

MODEL_ALIASES = {
    "api": "api",
    "local": "local",
}


class ExtractError(Exception):
    def __init__(
        self,
        status: str,
        reason: str,
        evidence: dict[str, Any],
        *,
        repair_hint: str = "",
    ) -> None:
        self.status = status
        self.reason = reason
        self.evidence = evidence
        self.repair_hint = repair_hint
        super().__init__(f"{status}: {reason}")

    def as_result(self) -> dict[str, Any]:
        return structured_result(
            self.status,
            self.reason,
            self.evidence,
            self.repair_hint,
        )


def resolve_model_label(model_alias: str) -> str:
    """Map cli alias api|local to a model string recorded in JSON."""
    alias = MODEL_ALIASES.get(model_alias, model_alias)
    if alias == "api":
        return os.environ.get("DIFY_EXTRACT_MODEL_API", "openai").strip() or "openai"
    if alias == "local":
        return (
            os.environ.get("DIFY_EXTRACT_MODEL_LOCAL", "ollama:llama3.2:3b").strip()
            or "ollama:llama3.2:3b"
        )
    return alias


def resolve_api_key(model_alias: str) -> str:
    """Pick API key for api vs local without echoing values."""
    if model_alias == "local":
        key = os.environ.get("DIFY_API_KEY_EXTRACT_LOCAL") or os.environ.get(
            "DIFY_API_KEY_EXTRACT", ""
        )
    else:
        key = os.environ.get("DIFY_API_KEY_EXTRACT", "")
    return key.strip()


def load_meeting_meta(sources_path: Path, meeting_id: str) -> dict[str, Any]:
    if not sources_path.is_file():
        raise ExtractError(
            "FAIL",
            "sources.yaml not found",
            {"path": str(sources_path)},
            repair_hint="create config/sources.yaml",
        )
    with sources_path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ExtractError(
            "FAIL",
            "sources.yaml root must be a mapping",
            {"path": str(sources_path)},
        )
    for meeting in data.get("meetings") or []:
        if isinstance(meeting, dict) and meeting.get("id") == meeting_id:
            return meeting
    raise ExtractError(
        "FAIL",
        f"meeting_id {meeting_id!r} not found in sources.yaml",
        {"path": str(sources_path), "meeting_id": meeting_id},
        repair_hint="add the meeting to config/sources.yaml",
    )


def load_processed_texts(
    meeting_id: str,
    processed_dir: Path,
) -> tuple[str, str]:
    """Return (minutes_text, material_text). minutes may be empty for material-only."""
    minutes_path = processed_dir / f"{meeting_id}_minutes.txt"
    material_candidates = [
        processed_dir / f"{meeting_id}_secretariat_material.txt",
        processed_dir / f"{meeting_id}_material.txt",
    ]

    minutes_text = ""
    if minutes_path.is_file():
        minutes_text = minutes_path.read_text(encoding="utf-8")

    material_text = ""
    for path in material_candidates:
        if path.is_file():
            material_text = path.read_text(encoding="utf-8")
            break

    if not minutes_text.strip() and not material_text.strip():
        raise ExtractError(
            "FAIL",
            "no processed text found for meeting",
            {
                "meeting_id": meeting_id,
                "processed_dir": str(processed_dir),
                "looked_for": [
                    str(minutes_path),
                    *[str(p) for p in material_candidates],
                ],
            },
            repair_hint="run python -m meeting_demo.preprocess first",
        )
    return minutes_text, material_text


def load_topics_yaml(topics_path: Path) -> str:
    if not topics_path.is_file():
        return "topics: []\n"
    return topics_path.read_text(encoding="utf-8")


def build_source_corpus(minutes_text: str, material_text: str) -> str:
    """Concatenate available texts for evidence substring checks."""
    parts = [p for p in (minutes_text, material_text) if p and p.strip()]
    return "\n".join(parts)


def build_workflow_inputs(
    *,
    meeting_id: str,
    meeting_date: str,
    minutes_text: str,
    material_text: str,
    topics_yaml: str,
    model_label: str,
) -> dict[str, Any]:
    inputs: dict[str, Any] = {
        "meeting_id": meeting_id,
        "meeting_date": meeting_date,
        "minutes_text": minutes_text,
        "topics_yaml": topics_yaml,
        "model": model_label,
    }
    # material_text is optional for the Dify app
    if material_text.strip():
        inputs["material_text"] = material_text
    else:
        inputs["material_text"] = ""
    return inputs


def generate_via_dify(
    *,
    base_url: str,
    api_key: str,
    inputs: dict[str, Any],
    timeout_sec: float = 120.0,
    retries: int = 3,
) -> tuple[str, dict[str, Any]]:
    """Call Dify and return (raw_output_text, meta)."""
    started = time.perf_counter()
    response = run_workflow(
        base_url=base_url,
        api_key=api_key,
        inputs=inputs,
        timeout_sec=timeout_sec,
        retries=retries,
    )
    elapsed = time.perf_counter() - started
    raw = extract_output_text(response)
    data = response.get("data") if isinstance(response.get("data"), dict) else {}
    meta = {
        "elapsed_sec": round(elapsed, 3),
        "total_tokens": data.get("total_tokens"),
        "workflow_status": data.get("status"),
        "workflow_run_id": response.get("workflow_run_id"),
    }
    return raw, meta


def save_extraction(
    payload: dict[str, Any],
    *,
    output_path: Path,
    db_path: Path,
    meeting_title: str | None,
    eval_status: str,
    elapsed_sec: float | None,
    total_tokens: int | None,
) -> dict[str, Any]:
    dump_payload_json(output_path, payload)
    conn = connect(db_path)
    try:
        upsert_meeting(
            conn,
            meeting_id=payload["meeting_id"],
            title=meeting_title,
            meeting_date=payload.get("meeting_date"),
        )
        run_id = replace_extraction(
            conn,
            payload,
            elapsed_sec=elapsed_sec,
            total_tokens=total_tokens if isinstance(total_tokens, int) else None,
            status=eval_status,
            output_path=str(output_path),
        )
    finally:
        conn.close()
    return structured_result(
        "PASS",
        "saved extraction JSON and SQLite rows",
        {"output_path": str(output_path), "db_path": str(db_path), "run_id": run_id},
    )


def run_extract(
    *,
    meeting_id: str,
    model_alias: str,
    sources_path: Path = DEFAULT_SOURCES,
    topics_path: Path = DEFAULT_TOPICS,
    processed_dir: Path = DEFAULT_PROCESSED,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    db_path: Path = DEFAULT_DB_PATH,
    base_url: str | None = None,
    api_key: str | None = None,
    timeout_sec: float = 120.0,
    retries: int = 3,
    raw_response_provider: Any | None = None,
) -> dict[str, Any]:
    """
    Full pipeline. `raw_response_provider` is an optional callable(inputs)->str
    used by tests to bypass HTTP (deterministic validation/save path).
    """
    if model_alias not in MODEL_ALIASES:
        raise ExtractError(
            "FAIL",
            "model must be 'api' or 'local'",
            {"model": model_alias},
            repair_hint="pass --model api or --model local",
        )

    meeting = load_meeting_meta(sources_path, meeting_id)
    meeting_date = str(meeting.get("date") or "")
    meeting_title = meeting.get("title")
    minutes_text, material_text = load_processed_texts(meeting_id, processed_dir)
    topics_yaml = load_topics_yaml(topics_path)
    model_label = resolve_model_label(model_alias)
    corpus = build_source_corpus(minutes_text, material_text)

    inputs = build_workflow_inputs(
        meeting_id=meeting_id,
        meeting_date=meeting_date,
        minutes_text=minutes_text,
        material_text=material_text,
        topics_yaml=topics_yaml,
        model_label=model_label,
    )

    meta: dict[str, Any] = {"elapsed_sec": None, "total_tokens": None}
    if raw_response_provider is not None:
        raw = raw_response_provider(inputs)
        if not isinstance(raw, str):
            raise ExtractError(
                "FAIL",
                "raw_response_provider must return a string",
                {"type": type(raw).__name__},
            )
    else:
        url = (base_url if base_url is not None else os.environ.get("DIFY_BASE_URL", "")).strip()
        key = api_key if api_key is not None else resolve_api_key(model_alias)
        try:
            raw, meta = generate_via_dify(
                base_url=url,
                api_key=key,
                inputs=inputs,
                timeout_sec=timeout_sec,
                retries=retries,
            )
        except DifyClientError as exc:
            raise ExtractError(
                exc.status,
                exc.reason,
                exc.evidence,
                repair_hint=exc.repair_hint,
            ) from exc

    try:
        payload = parse_extraction_json(raw)
    except ValueError as exc:
        raise ExtractError(
            "FAIL",
            "failed to parse extraction JSON",
            {"error": str(exc)},
            repair_hint="ensure the Dify End node returns a JSON object string",
        ) from exc

    # Force recorded metadata from the run context (do not trust model drift)
    payload["meeting_id"] = meeting_id
    payload["meeting_date"] = meeting_date
    payload["model"] = model_label
    payload["prompt_version"] = PROMPT_VERSION

    evaluation = evaluate_extraction(payload, corpus)
    overall = evaluation["overall"]
    if overall["status"] == "FAIL" or evaluation["payload"] is None:
        raise ExtractError(
            "FAIL",
            overall["reason"],
            overall.get("evidence") or {},
            repair_hint=overall.get("repair_hint") or "",
        )

    annotated = evaluation["payload"]
    # File name uses cli alias (api|local) for stable paths
    out_path = output_dir / f"{meeting_id}__{model_alias}.json"
    save_result = save_extraction(
        annotated,
        output_path=out_path,
        db_path=db_path,
        meeting_title=str(meeting_title) if meeting_title else None,
        eval_status=overall["status"],
        elapsed_sec=meta.get("elapsed_sec"),
        total_tokens=meta.get("total_tokens"),
    )

    return {
        "status": overall["status"],
        "reason": overall["reason"],
        "evidence": {
            "evaluation": evaluation,
            "save": save_result,
            "output_path": str(out_path),
            "model_label": model_label,
            "dify_meta": meta,
            "note": "Real Dify end-to-end is unverified in this CI environment",
        },
        "repair_hint": overall.get("repair_hint") or "",
        "payload": annotated,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Extract decisions/actions/issues/risks for one meeting via Dify",
    )
    parser.add_argument("--meeting", required=True, help="meeting id (e.g. wg01)")
    parser.add_argument(
        "--model",
        required=True,
        choices=sorted(MODEL_ALIASES.keys()),
        help="api (OpenAI via Dify) or local (Ollama via Dify)",
    )
    parser.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    parser.add_argument("--topics", type=Path, default=DEFAULT_TOPICS)
    parser.add_argument("--processed-dir", type=Path, default=DEFAULT_PROCESSED)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH)
    parser.add_argument("--timeout", type=float, default=120.0)
    parser.add_argument("--retries", type=int, default=3)
    parser.add_argument(
        "--env-file",
        type=Path,
        default=REPO_ROOT / ".env",
        help="path to .env (default: repo .env)",
    )
    args = parser.parse_args(argv)

    load_dotenv(args.env_file)

    try:
        result = run_extract(
            meeting_id=args.meeting,
            model_alias=args.model,
            sources_path=args.sources,
            topics_path=args.topics,
            processed_dir=args.processed_dir,
            output_dir=args.output_dir,
            db_path=args.db,
            timeout_sec=args.timeout,
            retries=args.retries,
        )
    except ExtractError as exc:
        print(f"[{exc.status}] {exc.reason}: {exc.evidence}", file=sys.stderr)
        if exc.repair_hint:
            print(f"repair_hint: {exc.repair_hint}", file=sys.stderr)
        return 1

    print(
        f"[{result['status']}] {result['reason']} → {result['evidence']['output_path']}",
        flush=True,
    )
    ev = result["evidence"]["evaluation"]["evidence"]
    print(
        "evidence_check: "
        f"verified_rate={ev['evidence'].get('verified_rate')} "
        f"mismatches={ev['evidence'].get('mismatches')}",
        flush=True,
    )
    print(
        "note: Real Dify end-to-end is unverified here; HTTP is covered by mocks only.",
        flush=True,
    )
    return 0 if result["status"] in {"PASS", "WARN"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
