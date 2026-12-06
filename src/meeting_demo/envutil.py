"""Load `.env` into process env without logging secret values."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = REPO_ROOT / ".env"


def load_dotenv(path: Path = DEFAULT_ENV_PATH, *, override: bool = False) -> int:
    """
    Load KEY=VALUE lines from a .env file into os.environ.

    Returns the number of keys applied. Never prints values.
    Existing keys are kept unless override=True.
    """
    import os

    if not path.is_file():
        return 0

    applied = 0
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {'"', "'"}:
            value = value[1:-1]
        if not override and key in os.environ:
            continue
        os.environ[key] = value
        applied += 1
    return applied


def redact_secrets(text: str, secrets: list[str]) -> str:
    """Replace known secret substrings so they never appear in logs/errors."""
    out = text
    for secret in secrets:
        if secret and secret in out:
            out = out.replace(secret, "***REDACTED***")
    return out
