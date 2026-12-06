"""Evaluate extraction JSON (schema + evidence) — separate from generation.

Returns structured results: status (PASS/WARN/FAIL), reason, evidence, repair_hint.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError, ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCHEMA_PATH = REPO_ROOT / "schemas" / "extraction.schema.json"

ITEM_KINDS = ("decisions", "actions", "issues", "risks")


def structured_result(
    status: str,
    reason: str,
    evidence: dict[str, Any] | None = None,
    repair_hint: str = "",
) -> dict[str, Any]:
    if status not in {"PASS", "WARN", "FAIL"}:
        raise ValueError(f"invalid status: {status!r}")
    return {
        "status": status,
        "reason": reason,
        "evidence": evidence or {},
        "repair_hint": repair_hint,
    }


def load_schema(path: Path = DEFAULT_SCHEMA_PATH) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"schema not found: {path}")
    with path.open(encoding="utf-8") as fh:
        schema = json.load(fh)
    if not isinstance(schema, dict):
        raise ValueError("schema root must be an object")
    return schema


def parse_extraction_json(raw: str) -> dict[str, Any]:
    """Parse model output text into a dict. Strips optional markdown fences."""
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        # drop opening fence
        lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        text = "\n".join(lines).strip()
        if text.lower().startswith("json"):
            text = text[4:].lstrip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"extraction output is not valid JSON: {exc.msg} (line {exc.lineno})"
        ) from exc
    if not isinstance(data, dict):
        raise ValueError(f"extraction root must be object, got {type(data).__name__}")
    return data


def validate_schema(
    payload: dict[str, Any],
    schema: dict[str, Any] | None = None,
    *,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> dict[str, Any]:
    """Validate payload against extraction.schema.json."""
    sch = schema if schema is not None else load_schema(schema_path)
    try:
        validator = Draft202012Validator(sch)
        errors = sorted(validator.iter_errors(payload), key=lambda e: list(e.path))
    except SchemaError as exc:
        return structured_result(
            "FAIL",
            "JSON schema itself is invalid",
            {"error": str(exc)},
            repair_hint="fix schemas/extraction.schema.json",
        )

    if not errors:
        return structured_result(
            "PASS",
            "schema validation passed",
            {"error_count": 0},
        )

    first: ValidationError = errors[0]
    path = ".".join(str(p) for p in first.absolute_path) or "(root)"
    return structured_result(
        "FAIL",
        "schema validation failed",
        {
            "error_count": len(errors),
            "first_path": path,
            "first_message": first.message,
            "messages": [e.message for e in errors[:5]],
        },
        repair_hint="fix the LLM/Dify output to match schemas/extraction.schema.json",
    )


def evidence_in_source(evidence: str, source_text: str) -> bool:
    """True when evidence is a non-empty substring of the source text."""
    if not evidence or not evidence.strip():
        return False
    return evidence in source_text


def annotate_evidence_unverified(
    payload: dict[str, Any],
    source_text: str,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    Copy payload and set evidence_unverified on items whose evidence
    is not a substring of source_text. Empty evidence is also unverified.
    """
    annotated = copy.deepcopy(payload)
    mismatches: list[dict[str, Any]] = []

    for kind in ITEM_KINDS:
        items = annotated.get(kind)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            ev = item.get("evidence", "")
            ok = isinstance(ev, str) and evidence_in_source(ev, source_text)
            if ok:
                item.pop("evidence_unverified", None)
            else:
                item["evidence_unverified"] = True
                mismatches.append(
                    {
                        "kind": kind,
                        "id": item.get("id"),
                        "evidence": ev if isinstance(ev, str) else None,
                        "evidence_type": type(ev).__name__,
                    }
                )
    return annotated, mismatches


def validate_evidence(
    payload: dict[str, Any],
    source_text: str,
) -> dict[str, Any]:
    """
    Check every item evidence against source_text (partial match).

    PASS: all non-empty items verified (or no items)
    WARN: some mismatches (caller should persist evidence_unverified flags)
    FAIL: no source text while items have evidence strings
    """
    total = 0
    for kind in ITEM_KINDS:
        items = payload.get(kind) or []
        if isinstance(items, list):
            total += sum(1 for it in items if isinstance(it, dict))

    if total == 0:
        return structured_result(
            "PASS",
            "no items to check for evidence",
            {"total_items": 0, "mismatches": 0, "verified_rate": 1.0},
        )

    if not source_text or not source_text.strip():
        return structured_result(
            "FAIL",
            "source text is empty; cannot verify evidence",
            {"total_items": total},
            repair_hint="run preprocess and ensure minutes/material text exists",
        )

    _, mismatches = annotate_evidence_unverified(payload, source_text)
    mismatch_count = len(mismatches)
    verified = total - mismatch_count
    rate = verified / total if total else 1.0

    evidence = {
        "total_items": total,
        "mismatches": mismatch_count,
        "verified": verified,
        "verified_rate": round(rate, 4),
        "mismatch_ids": [m.get("id") for m in mismatches],
    }

    if mismatch_count == 0:
        return structured_result(
            "PASS",
            "all evidence strings found in source text",
            evidence,
        )

    return structured_result(
        "WARN",
        "some evidence strings were not found in source text",
        evidence,
        repair_hint=(
            "items were marked evidence_unverified=true; "
            "revise the prompt or check chunking/OCR noise"
        ),
    )


def evaluate_extraction(
    payload: dict[str, Any],
    source_text: str,
    *,
    schema_path: Path = DEFAULT_SCHEMA_PATH,
) -> dict[str, Any]:
    """
    Run schema then evidence checks. Generation must not live here.

    Returns:
      {
        "overall": structured_result,
        "schema": structured_result,
        "evidence": structured_result,
        "payload": annotated_payload (only when schema PASS)
      }
    """
    schema_result = validate_schema(payload, schema_path=schema_path)
    if schema_result["status"] == "FAIL":
        return {
            "overall": schema_result,
            "schema": schema_result,
            "evidence": structured_result(
                "FAIL",
                "skipped evidence check because schema failed",
                {},
                repair_hint="fix schema errors first",
            ),
            "payload": None,
        }

    annotated, _ = annotate_evidence_unverified(payload, source_text)
    # Re-validate after optional evidence_unverified flags
    schema_after = validate_schema(annotated, schema_path=schema_path)
    if schema_after["status"] == "FAIL":
        return {
            "overall": schema_after,
            "schema": schema_after,
            "evidence": structured_result(
                "FAIL",
                "annotated payload failed schema",
                schema_after["evidence"],
                repair_hint="ensure evidence_unverified is allowed in the schema",
            ),
            "payload": None,
        }

    evidence_result = validate_evidence(annotated, source_text)
    if evidence_result["status"] == "FAIL":
        overall = evidence_result
    elif evidence_result["status"] == "WARN":
        overall = evidence_result
    else:
        overall = structured_result(
            "PASS",
            "schema and evidence checks passed",
            {
                "schema": schema_after["reason"],
                "evidence": evidence_result["evidence"],
            },
        )

    return {
        "overall": overall,
        "schema": schema_after,
        "evidence": evidence_result,
        "payload": annotated,
    }
