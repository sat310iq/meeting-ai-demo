"""Convert raw HTML/PDF meeting docs to cleaned text."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_RAW_DIR = REPO_ROOT / "data" / "raw"
DEFAULT_PROCESSED_DIR = REPO_ROOT / "data" / "processed"

# Role labels only — never keep or aggregate by personal names.
ROLE_KEYWORDS = (
    ("座長", "座長"),
    ("事務局", "事務局"),
    ("オブザーバー", "オブザーバー"),
    ("委員", "委員"),
)

# Speaker turns: 「○○委員：…」「事務局：…」or a label-only line 「座長」.
# Require an explicit colon for body text so PDF noise (e.g. 「事務局度関係）」) is not rewritten.
SPEAKER_LINE_RE = re.compile(
    r"^[\s　]*"
    r"(?P<label>"
    r"[^\s　:：]{0,40}?"
    r"(?:委員|座長|事務局|オブザーバー)"
    r"[^\s　:：]{0,20}"
    r")"
    r"(?:"
    r"[\s　]*[:：][\s　]*(?P<body>.*)"  # spoken turn with colon
    r"|"
    r"[\s　]*"  # label-only line
    r")$"
)


class PreprocessError(Exception):
    def __init__(self, status: str, reason: str, evidence: dict[str, Any]) -> None:
        self.status = status
        self.reason = reason
        self.evidence = evidence
        super().__init__(f"{status}: {reason}")


def infer_role(label: str) -> str:
    """Map a speaker label to a role. Never returns a personal name."""
    text = label.strip()
    for needle, role in ROLE_KEYWORDS:
        if needle in text:
            return role
    return "不明"


def normalize_speaker_line(line: str) -> str:
    """
    Optionally rewrite a speaker turn to `[role] body`.

    Personal names are discarded; only the role token is kept.
    Non-speaker lines are returned unchanged.
    """
    stripped = line.rstrip("\n")
    if not stripped.strip():
        return stripped

    match = SPEAKER_LINE_RE.match(stripped)
    if not match:
        return stripped

    label = match.group("label")
    body = match.group("body")  # None when label-only
    if not any(k in label for k, _ in ROLE_KEYWORDS):
        return stripped

    role = infer_role(label)
    if body:
        return f"[{role}] {body}"
    return f"[{role}]"


def normalize_roles_in_text(text: str) -> str:
    lines = text.splitlines()
    return "\n".join(normalize_speaker_line(line) for line in lines)


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html, "lxml")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    text = soup.get_text("\n")
    # Collapse excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def pdf_to_text(path: Path) -> str:
    try:
        reader = PdfReader(str(path))
    except Exception as exc:  # noqa: BLE001 — surface as structured failure
        raise PreprocessError(
            "FAIL",
            "failed to open PDF",
            {"path": str(path), "error": str(exc)},
        ) from exc

    parts: list[str] = []
    for i, page in enumerate(reader.pages):
        try:
            page_text = page.extract_text() or ""
        except Exception as exc:  # noqa: BLE001
            raise PreprocessError(
                "FAIL",
                "failed to extract PDF page text",
                {"path": str(path), "page": i, "error": str(exc)},
            ) from exc
        parts.append(page_text)
    text = "\n".join(parts)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip() + "\n"


def should_skip_existing(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 0


def output_path(processed_dir: Path, meeting_id: str, doc_type: str) -> Path:
    return processed_dir / f"{meeting_id}_{doc_type}.txt"


def process_file(
    src: Path,
    dest: Path,
    *,
    normalize_roles: bool = True,
    skip_existing: bool = True,
) -> dict[str, Any]:
    if skip_existing and should_skip_existing(dest):
        return {
            "status": "SKIP",
            "reason": "processed file already exists",
            "evidence": {"path": str(dest), "bytes": dest.stat().st_size},
            "repair_hint": "delete the file or pass --force to regenerate",
        }

    suffix = src.suffix.lower()
    try:
        if suffix in {".html", ".htm"}:
            raw = src.read_text(encoding="utf-8", errors="replace")
            text = html_to_text(raw)
        elif suffix == ".pdf":
            text = pdf_to_text(src)
        else:
            return {
                "status": "FAIL",
                "reason": "unsupported file type",
                "evidence": {"path": str(src), "suffix": suffix},
                "repair_hint": "expected .html or .pdf under data/raw/{meeting_id}/",
            }
    except PreprocessError as exc:
        return {
            "status": exc.status,
            "reason": exc.reason,
            "evidence": exc.evidence,
            "repair_hint": "inspect the raw file; replace if corrupt",
        }
    except OSError as exc:
        return {
            "status": "FAIL",
            "reason": "failed to read source",
            "evidence": {"path": str(src), "error": str(exc)},
            "repair_hint": "re-run fetch for this document",
        }

    if normalize_roles:
        text = normalize_roles_in_text(text)

    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return {
        "status": "PASS",
        "reason": "processed",
        "evidence": {
            "src": str(src),
            "path": str(dest),
            "bytes": dest.stat().st_size,
            "normalize_roles": normalize_roles,
        },
        "repair_hint": "",
    }


def discover_raw_files(raw_dir: Path) -> list[tuple[str, str, Path]]:
    """Return (meeting_id, doc_type, path) for each raw file."""
    found: list[tuple[str, str, Path]] = []
    if not raw_dir.is_dir():
        return found
    for meeting_dir in sorted(p for p in raw_dir.iterdir() if p.is_dir()):
        meeting_id = meeting_dir.name
        for path in sorted(meeting_dir.iterdir()):
            if not path.is_file() or path.name.startswith("."):
                continue
            if path.suffix.lower() in {".part"}:
                continue
            doc_type = path.stem  # e.g. minutes, secretariat_material
            found.append((meeting_id, doc_type, path))
    return found


def preprocess_all(
    raw_dir: Path = DEFAULT_RAW_DIR,
    processed_dir: Path = DEFAULT_PROCESSED_DIR,
    *,
    normalize_roles: bool = True,
    skip_existing: bool = True,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    files = discover_raw_files(raw_dir)
    if not files:
        print(
            "[WARN] no raw files found under "
            f"{raw_dir}; run python -m meeting_demo.fetch first",
            file=sys.stderr,
        )
    for meeting_id, doc_type, src in files:
        dest = output_path(processed_dir, meeting_id, doc_type)
        result = process_file(
            src,
            dest,
            normalize_roles=normalize_roles,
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
    parser = argparse.ArgumentParser(description="Preprocess raw meeting documents to text")
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW_DIR)
    parser.add_argument("--processed-dir", type=Path, default=DEFAULT_PROCESSED_DIR)
    parser.add_argument(
        "--no-normalize-roles",
        action="store_true",
        help="keep original speaker labels (default: rewrite to [role])",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite existing processed files",
    )
    args = parser.parse_args(argv)

    results = preprocess_all(
        raw_dir=args.raw_dir,
        processed_dir=args.processed_dir,
        normalize_roles=not args.no_normalize_roles,
        skip_existing=not args.force,
    )
    fails = [r for r in results if r["status"] == "FAIL"]
    if fails:
        print(f"{len(fails)} preprocess job(s) failed", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
