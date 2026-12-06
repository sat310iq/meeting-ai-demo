"""Dify Workflow API client (HTTP).

IMPORTANT: Real Dify end-to-end runs are NOT verified in this environment.
Unit tests mock HTTP only. See tests/test_dify_client.py.
"""

from __future__ import annotations

import logging
import time
from typing import Any
from urllib.parse import urljoin

import requests

from meeting_demo.envutil import redact_secrets

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_SEC = 120.0
DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_SEC = 1.5
USER_HEADER = "meeting-ai-demo"


class DifyClientError(Exception):
    """Structured failure for Dify HTTP calls (secrets already redacted)."""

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
        return {
            "status": self.status,
            "reason": self.reason,
            "evidence": self.evidence,
            "repair_hint": self.repair_hint,
        }


def _workflow_url(base_url: str) -> str:
    base = base_url.rstrip("/") + "/"
    return urljoin(base, "v1/workflows/run")


def _safe_error_text(text: str, api_key: str) -> str:
    return redact_secrets(text, [api_key])


def run_workflow(
    *,
    base_url: str,
    api_key: str,
    inputs: dict[str, Any],
    user: str = USER_HEADER,
    response_mode: str = "blocking",
    timeout_sec: float = DEFAULT_TIMEOUT_SEC,
    retries: int = DEFAULT_RETRIES,
    backoff_sec: float = DEFAULT_BACKOFF_SEC,
    session: requests.Session | None = None,
) -> dict[str, Any]:
    """
    POST {base_url}/v1/workflows/run with Bearer auth and blocking mode.

    Returns the parsed JSON body on HTTP 200.
    Raises DifyClientError on exhaustion of retries or non-retryable errors.
    Never includes the API key in raised messages or logs.
    """
    if not base_url or not str(base_url).strip():
        raise DifyClientError(
            "FAIL",
            "DIFY_BASE_URL is empty",
            {"base_url_set": False},
            repair_hint="set DIFY_BASE_URL in .env",
        )
    if not api_key or not str(api_key).strip():
        raise DifyClientError(
            "FAIL",
            "Dify API key is empty",
            {"api_key_set": False},
            repair_hint="set DIFY_API_KEY_EXTRACT (or _LOCAL) in .env; never commit .env",
        )

    url = _workflow_url(base_url)
    payload = {
        "inputs": inputs,
        "response_mode": response_mode,
        "user": user,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    own_session = session is None
    sess = session or requests.Session()
    last_error: DifyClientError | None = None

    try:
        for attempt in range(1, max(1, retries) + 1):
            try:
                resp = sess.post(url, json=payload, headers=headers, timeout=timeout_sec)
            except requests.Timeout as exc:
                last_error = DifyClientError(
                    "FAIL",
                    "Dify request timed out",
                    {
                        "attempt": attempt,
                        "timeout_sec": timeout_sec,
                        "error_type": type(exc).__name__,
                    },
                    repair_hint="increase timeout or check Dify availability",
                )
                logger.warning(
                    "dify timeout attempt=%s timeout_sec=%s",
                    attempt,
                    timeout_sec,
                )
            except requests.RequestException as exc:
                msg = _safe_error_text(str(exc), api_key)
                last_error = DifyClientError(
                    "FAIL",
                    "Dify network request failed",
                    {
                        "attempt": attempt,
                        "error_type": type(exc).__name__,
                        "error": msg,
                    },
                    repair_hint="check DIFY_BASE_URL and network egress to Dify",
                )
                logger.warning(
                    "dify network error attempt=%s error_type=%s",
                    attempt,
                    type(exc).__name__,
                )
            else:
                if resp.status_code == 200:
                    try:
                        body = resp.json()
                    except ValueError as exc:
                        snippet = _safe_error_text((resp.text or "")[:200], api_key)
                        raise DifyClientError(
                            "FAIL",
                            "Dify response is not JSON",
                            {
                                "status_code": resp.status_code,
                                "body_snip": snippet,
                                "error_type": type(exc).__name__,
                            },
                            repair_hint="inspect Dify workflow output configuration",
                        ) from exc
                    if not isinstance(body, dict):
                        raise DifyClientError(
                            "FAIL",
                            "Dify JSON root must be an object",
                            {"type": type(body).__name__},
                            repair_hint="inspect Dify /v1/workflows/run response",
                        )
                    return body

                body_snip = _safe_error_text((resp.text or "")[:200], api_key)
                retryable = resp.status_code >= 500 or resp.status_code == 429
                last_error = DifyClientError(
                    "FAIL",
                    f"Dify HTTP {resp.status_code}",
                    {
                        "attempt": attempt,
                        "status_code": resp.status_code,
                        "body_snip": body_snip,
                        "retryable": retryable,
                    },
                    repair_hint=(
                        "check workflow publish status and API key app binding"
                        if not retryable
                        else "retry later; Dify may be overloaded"
                    ),
                )
                logger.warning(
                    "dify http status=%s attempt=%s retryable=%s",
                    resp.status_code,
                    attempt,
                    retryable,
                )
                if not retryable:
                    raise last_error

            if attempt < max(1, retries):
                time.sleep(backoff_sec * attempt)

        assert last_error is not None
        raise last_error
    finally:
        if own_session:
            sess.close()


def extract_output_text(workflow_response: dict[str, Any], *, output_key: str | None = None) -> str:
    """
    Pull the workflow output string from a blocking /v1/workflows/run response.

    Prefers data.outputs[output_key] when given; otherwise tries common keys
    (result, text, json, output) then the first string value in outputs.
    """
    data = workflow_response.get("data")
    if not isinstance(data, dict):
        raise DifyClientError(
            "FAIL",
            "Dify response missing data object",
            {"keys": list(workflow_response.keys())},
            repair_hint="confirm response_mode=blocking and workflow succeeded",
        )

    status = data.get("status")
    if status and status not in {"succeeded", "partial-succeeded"}:
        raise DifyClientError(
            "FAIL",
            f"Dify workflow status is {status!r}",
            {
                "status": status,
                "error": _safe_error_text(str(data.get("error") or ""), ""),
            },
            repair_hint="open the Dify run log and fix the failing node",
        )

    outputs = data.get("outputs")
    if not isinstance(outputs, dict) or not outputs:
        raise DifyClientError(
            "FAIL",
            "Dify response missing outputs",
            {"data_keys": list(data.keys())},
            repair_hint="add an End node output variable that returns the JSON string",
        )

    if output_key is not None:
        if output_key not in outputs:
            raise DifyClientError(
                "FAIL",
                f"output key {output_key!r} not in outputs",
                {"available_keys": sorted(outputs.keys())},
                repair_hint="align output_key with the Dify End node variable name",
            )
        value = outputs[output_key]
        if not isinstance(value, str):
            raise DifyClientError(
                "FAIL",
                "output value must be a string",
                {"output_key": output_key, "type": type(value).__name__},
                repair_hint="configure the End node to emit a JSON string",
            )
        return value

    for key in ("result", "text", "json", "output"):
        value = outputs.get(key)
        if isinstance(value, str) and value.strip():
            return value

    for key, value in outputs.items():
        if isinstance(value, str) and value.strip():
            return value

    raise DifyClientError(
        "FAIL",
        "no string output found in Dify outputs",
        {"available_keys": sorted(outputs.keys())},
        repair_hint="End node must expose a string variable with the extraction JSON",
    )
