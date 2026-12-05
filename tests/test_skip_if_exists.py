"""Unit tests for skip-if-exists behavior in fetch and preprocess."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import meeting_demo.fetch as fetch_mod
from meeting_demo.fetch import download_one, should_skip_existing
from meeting_demo.preprocess import process_file
from meeting_demo.preprocess import should_skip_existing as preprocess_should_skip


def test_should_skip_existing_true_for_nonempty(tmp_path: Path) -> None:
    path = tmp_path / "minutes.html"
    path.write_text("<html>ok</html>", encoding="utf-8")
    assert should_skip_existing(path) is True
    assert preprocess_should_skip(path) is True


def test_should_skip_existing_false_for_missing(tmp_path: Path) -> None:
    path = tmp_path / "missing.html"
    assert should_skip_existing(path) is False
    assert preprocess_should_skip(path) is False


def test_should_skip_existing_false_for_empty(tmp_path: Path) -> None:
    path = tmp_path / "empty.html"
    path.write_text("", encoding="utf-8")
    assert should_skip_existing(path) is False
    assert preprocess_should_skip(path) is False


class _FakeResponse:
    def __init__(
        self,
        status_code: int = 200,
        content: bytes = b"hello",
        headers: dict | None = None,
    ):
        self.status_code = status_code
        self._content = content
        self.headers = headers or {"Content-Type": "text/html"}
        self.text = content.decode("utf-8", errors="replace")

    def iter_content(self, chunk_size: int = 65536):  # noqa: ARG002
        yield self._content

    def close(self) -> None:
        return None


class _FakeSession:
    def __init__(self, response: _FakeResponse) -> None:
        self._response = response
        self.calls: list[str] = []

    def get(self, url: str, timeout: float = 60.0, stream: bool = False) -> _FakeResponse:  # noqa: ARG002
        self.calls.append(url)
        return self._response


def test_download_one_skips_existing(tmp_path: Path) -> None:
    dest = tmp_path / "wg01" / "minutes.html"
    dest.parent.mkdir(parents=True)
    dest.write_text("already here", encoding="utf-8")
    session = _FakeSession(_FakeResponse())
    result = download_one(
        "https://example.invalid/minutes.html",
        dest,
        session=session,  # type: ignore[arg-type]
        skip_existing=True,
    )
    assert result["status"] == "SKIP"
    assert session.calls == []


def test_download_one_fetches_when_forced(tmp_path: Path) -> None:
    dest = tmp_path / "wg01" / "minutes.html"
    dest.parent.mkdir(parents=True)
    dest.write_text("old", encoding="utf-8")
    session = _FakeSession(_FakeResponse(content=b"<html>new</html>"))
    result = download_one(
        "https://example.invalid/minutes.html",
        dest,
        session=session,  # type: ignore[arg-type]
        skip_existing=False,
    )
    assert result["status"] == "PASS"
    assert session.calls == ["https://example.invalid/minutes.html"]
    assert dest.read_bytes() == b"<html>new</html>"


def test_process_file_skips_existing(tmp_path: Path) -> None:
    src = tmp_path / "raw" / "wg01" / "minutes.html"
    src.parent.mkdir(parents=True)
    src.write_text("<html><body>本文</body></html>", encoding="utf-8")
    dest = tmp_path / "processed" / "wg01_minutes.txt"
    dest.parent.mkdir(parents=True)
    dest.write_text("cached", encoding="utf-8")

    result = process_file(src, dest, normalize_roles=True, skip_existing=True)
    assert result["status"] == "SKIP"
    assert dest.read_text(encoding="utf-8") == "cached"


def test_process_file_writes_when_forced(tmp_path: Path) -> None:
    src = tmp_path / "raw" / "wg01" / "minutes.html"
    src.parent.mkdir(parents=True)
    src.write_text(
        "<html><body>山田委員：確認します。</body></html>",
        encoding="utf-8",
    )
    dest = tmp_path / "processed" / "wg01_minutes.txt"
    dest.parent.mkdir(parents=True)
    dest.write_text("cached", encoding="utf-8")

    result = process_file(src, dest, normalize_roles=True, skip_existing=False)
    assert result["status"] == "PASS"
    text = dest.read_text(encoding="utf-8")
    assert "[委員]" in text
    assert "山田" not in text


def test_interval_guard(monkeypatch: Any, tmp_path: Path) -> None:
    """fetch_all rejects intervals below 1.0s."""
    sources = tmp_path / "sources.yaml"
    sources.write_text(
        "meetings:\n  - id: wg01\n    title: t\n    date: 2026-01-01\n    docs: []\n",
        encoding="utf-8",
    )
    try:
        fetch_mod.fetch_all(sources_path=sources, raw_dir=tmp_path / "raw", interval_sec=0.5)
        raised = False
    except fetch_mod.FetchError as exc:
        raised = True
        assert exc.status == "FAIL"
        assert "interval" in exc.reason
    assert raised
