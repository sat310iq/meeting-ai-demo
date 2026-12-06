"""HTTP-mocked tests for dify_client.

Real Dify end-to-end is NOT verified in this environment.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest
import requests

from meeting_demo.dify_client import (
    DifyClientError,
    extract_output_text,
    run_workflow,
)


def _ok_response(payload: dict[str, Any], status_code: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.text = ""
    return resp


def test_run_workflow_success_blocking(monkeypatch: pytest.MonkeyPatch) -> None:
    """POST /v1/workflows/run with Bearer and response_mode=blocking."""
    captured: dict[str, Any] = {}

    def fake_post(
        url: str,
        json: dict[str, Any] | None = None,
        headers: dict | None = None,
        timeout: float = 0,
    ):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _ok_response(
            {
                "workflow_run_id": "wr-1",
                "data": {
                    "status": "succeeded",
                    "outputs": {"result": '{"ok": true}'},
                    "total_tokens": 12,
                },
            }
        )

    session = MagicMock()
    session.post.side_effect = fake_post

    body = run_workflow(
        base_url="http://dify.example",
        api_key="secret-key-abc",
        inputs={"meeting_id": "wg01"},
        session=session,
        retries=1,
    )

    assert captured["url"] == "http://dify.example/v1/workflows/run"
    assert captured["json"]["response_mode"] == "blocking"
    assert captured["json"]["inputs"]["meeting_id"] == "wg01"
    assert captured["headers"]["Authorization"] == "Bearer secret-key-abc"
    assert body["data"]["outputs"]["result"] == '{"ok": true}'


def test_run_workflow_retries_on_500_then_succeeds() -> None:
    calls = {"n": 0}

    def fake_post(*_a: Any, **_k: Any) -> MagicMock:
        calls["n"] += 1
        if calls["n"] == 1:
            resp = MagicMock()
            resp.status_code = 500
            resp.text = "boom"
            resp.json.side_effect = ValueError("no json")
            return resp
        return _ok_response({"data": {"status": "succeeded", "outputs": {"text": "{}"}}})

    session = MagicMock()
    session.post.side_effect = fake_post

    body = run_workflow(
        base_url="http://dify.example",
        api_key="k",
        inputs={},
        session=session,
        retries=3,
        backoff_sec=0.0,
    )
    assert calls["n"] == 2
    assert body["data"]["status"] == "succeeded"


def test_run_workflow_does_not_retry_401() -> None:
    session = MagicMock()
    resp = MagicMock()
    resp.status_code = 401
    resp.text = "unauthorized secret-should-not-matter"
    session.post.return_value = resp

    with pytest.raises(DifyClientError) as ei:
        run_workflow(
            base_url="http://dify.example",
            api_key="super-secret-key",
            inputs={},
            session=session,
            retries=3,
            backoff_sec=0.0,
        )
    err = ei.value
    assert err.status == "FAIL"
    assert "401" in err.reason
    # API key must not appear in the structured error
    blob = str(err.as_result())
    assert "super-secret-key" not in blob


def test_run_workflow_timeout_retries_then_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    session = MagicMock()
    session.post.side_effect = requests.Timeout("slow")

    with pytest.raises(DifyClientError) as ei:
        run_workflow(
            base_url="http://dify.example",
            api_key="k",
            inputs={},
            session=session,
            retries=2,
            backoff_sec=0.0,
            timeout_sec=0.01,
        )
    assert "timed out" in ei.value.reason
    assert session.post.call_count == 2


def test_run_workflow_rejects_empty_api_key() -> None:
    with pytest.raises(DifyClientError) as ei:
        run_workflow(base_url="http://dify.example", api_key="  ", inputs={})
    assert ei.value.evidence["api_key_set"] is False


def test_extract_output_text_prefers_result() -> None:
    text = extract_output_text(
        {
            "data": {
                "status": "succeeded",
                "outputs": {"result": '{"a":1}', "text": "other"},
            }
        }
    )
    assert text == '{"a":1}'


def test_extract_output_text_fails_on_workflow_error() -> None:
    with pytest.raises(DifyClientError) as ei:
        extract_output_text({"data": {"status": "failed", "error": "node x", "outputs": {}}})
    assert "failed" in ei.value.reason


def test_api_key_not_logged_on_network_error(caplog: pytest.LogCaptureFixture) -> None:
    import logging

    session = MagicMock()
    session.post.side_effect = requests.ConnectionError(
        "failed to connect using Bearer NEVER_LEAK_THIS_KEY"
    )

    with caplog.at_level(logging.WARNING), pytest.raises(DifyClientError) as ei:
        run_workflow(
            base_url="http://dify.example",
            api_key="NEVER_LEAK_THIS_KEY",
            inputs={},
            session=session,
            retries=1,
        )
    assert "NEVER_LEAK_THIS_KEY" not in str(ei.value.as_result())
    assert "NEVER_LEAK_THIS_KEY" not in caplog.text
