"""Download public meeting documents listed in config/sources.yaml."""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
import yaml

USER_AGENT = "meeting-ai-demo/0.1 (+https://github.com/example/meeting-ai-demo; educational)"
DEFAULT_INTERVAL_SEC = 1.0
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SOURCES = REPO_ROOT / "config" / "sources.yaml"
DEFAULT_RAW_DIR = REPO_ROOT / "data" / "raw"


class FetchError(Exception):
    """Structured failure for a single document download."""

    def __init__(self, status: str, reason: str, evidence: dict[str, Any]) -> None:
        self.status = status
        self.reason = reason
        self.evidence = evidence
        super().__init__(f"{status}: {reason}")


def load_sources(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FetchError(
            "FAIL",
            "sources.yaml not found",
            {"path": str(path)},
        )
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict) or "meetings" not in data:
        raise FetchError(
            "FAIL",
            "sources.yaml missing meetings list",
            {
                "path": str(path),
                "keys": list(data) if isinstance(data, dict) else type(data).__name__,
            },
        )
    return data


def suffix_for_url(url: str, content_type: str | None = None) -> str:
    path = urlparse(url).path.lower()
    if path.endswith(".pdf"):
        return ".pdf"
    if path.endswith(".html") or path.endswith(".htm"):
        return ".html"
    if content_type:
        ct = content_type.split(";")[0].strip().lower()
        if ct == "application/pdf":
            return ".pdf"
        if ct in {"text/html", "application/xhtml+xml"}:
            return ".html"
    return ".bin"


def destination_path(raw_dir: Path, meeting_id: str, doc_type: str, url: str) -> Path:
    suffix = suffix_for_url(url)
    return raw_dir / meeting_id / f"{doc_type}{suffix}"


def should_skip_existing(path: Path) -> bool:
    """Skip download when a non-empty file already exists."""
    return path.is_file() and path.stat().st_size > 0


def download_one(
    url: str,
    dest: Path,
    *,
    session: requests.Session,
    timeout: float = 60.0,
    skip_existing: bool = True,
) -> dict[str, Any]:
    """Download one URL. Returns a structured result (PASS / SKIP / FAIL)."""
    if skip_existing and should_skip_existing(dest):
        return {
            "status": "SKIP",
            "reason": "file already exists",
            "evidence": {"path": str(dest), "bytes": dest.stat().st_size},
            "repair_hint": "delete the file to re-download",
        }

    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        resp = session.get(url, timeout=timeout, stream=True)
    except requests.RequestException as exc:
        return {
            "status": "FAIL",
            "reason": "network request failed",
            "evidence": {"url": url, "error": str(exc)},
            "repair_hint": "check network / URL and retry",
        }

    if resp.status_code != 200:
        body_snip = (resp.text or "")[:200]
        return {
            "status": "FAIL",
            "reason": f"HTTP {resp.status_code}",
            "evidence": {"url": url, "status_code": resp.status_code, "body_snip": body_snip},
            "repair_hint": "verify the URL in sources.yaml against the index page",
        }

    # Prefer content-type / URL for final suffix if placeholder was .bin
    final = dest
    if dest.suffix == ".bin":
        final = dest.with_suffix(suffix_for_url(url, resp.headers.get("Content-Type")))

    tmp = final.with_suffix(final.suffix + ".part")
    try:
        with tmp.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=65536):
                if chunk:
                    fh.write(chunk)
        tmp.replace(final)
    except OSError as exc:
        if tmp.exists():
            tmp.unlink(missing_ok=True)
        return {
            "status": "FAIL",
            "reason": "failed to write file",
            "evidence": {"path": str(final), "error": str(exc)},
            "repair_hint": "check disk permissions and free space",
        }
    finally:
        resp.close()

    return {
        "status": "PASS",
        "reason": "downloaded",
        "evidence": {"url": url, "path": str(final), "bytes": final.stat().st_size},
        "repair_hint": "",
    }


def fetch_all(
    sources_path: Path = DEFAULT_SOURCES,
    raw_dir: Path = DEFAULT_RAW_DIR,
    *,
    interval_sec: float = DEFAULT_INTERVAL_SEC,
    skip_existing: bool = True,
) -> list[dict[str, Any]]:
    if interval_sec < 1.0:
        raise FetchError(
            "FAIL",
            "request interval must be >= 1.0 seconds",
            {"interval_sec": interval_sec},
        )

    sources = load_sources(sources_path)
    results: list[dict[str, Any]] = []
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "*/*"})

    first = True
    for meeting in sources["meetings"]:
        meeting_id = meeting["id"]
        for doc in meeting.get("docs") or []:
            if not first:
                time.sleep(interval_sec)
            first = False
            url = doc["url"]
            doc_type = doc["type"]
            dest = destination_path(raw_dir, meeting_id, doc_type, url)
            result = download_one(
                url,
                dest,
                session=session,
                skip_existing=skip_existing,
            )
            result["meeting_id"] = meeting_id
            result["doc_type"] = doc_type
            results.append(result)
            print(
                f"[{result['status']}] {meeting_id}/{doc_type}: {result['reason']} "
                f"({result['evidence']})",
                flush=True,
            )
    return results


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch public meeting documents")
    parser.add_argument(
        "--sources",
        type=Path,
        default=DEFAULT_SOURCES,
        help="path to sources.yaml",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=DEFAULT_RAW_DIR,
        help="output directory for raw files",
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_SEC,
        help="seconds between requests (minimum 1.0)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="re-download even if the target file exists",
    )
    args = parser.parse_args(argv)

    try:
        results = fetch_all(
            sources_path=args.sources,
            raw_dir=args.raw_dir,
            interval_sec=args.interval,
            skip_existing=not args.force,
        )
    except FetchError as exc:
        print(f"[{exc.status}] {exc.reason}: {exc.evidence}", file=sys.stderr)
        return 1

    fails = [r for r in results if r["status"] == "FAIL"]
    if fails:
        print(f"{len(fails)} download(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
