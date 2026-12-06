"""SQLite persistence for extraction runs and items."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "processed" / "demo.db"

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meetings (
    meeting_id TEXT PRIMARY KEY,
    title TEXT,
    meeting_date TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting_id TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    elapsed_sec REAL,
    total_tokens INTEGER,
    status TEXT NOT NULL,
    output_path TEXT,
    UNIQUE (meeting_id, model, prompt_version, started_at)
);

CREATE TABLE IF NOT EXISTS items (
    id TEXT NOT NULL,
    meeting_id TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    evidence TEXT NOT NULL,
    role TEXT,
    severity TEXT,
    due TEXT,
    evidence_unverified INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (id, meeting_id, model, prompt_version)
);

CREATE TABLE IF NOT EXISTS item_topics (
    item_id TEXT NOT NULL,
    meeting_id TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    topic_id TEXT NOT NULL,
    PRIMARY KEY (item_id, meeting_id, model, prompt_version, topic_id)
);
"""


def connect(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA_SQL)
    return conn


def upsert_meeting(
    conn: sqlite3.Connection,
    *,
    meeting_id: str,
    title: str | None,
    meeting_date: str | None,
) -> None:
    conn.execute(
        """
        INSERT INTO meetings (meeting_id, title, meeting_date)
        VALUES (?, ?, ?)
        ON CONFLICT(meeting_id) DO UPDATE SET
            title = COALESCE(excluded.title, meetings.title),
            meeting_date = COALESCE(excluded.meeting_date, meetings.meeting_date)
        """,
        (meeting_id, title, meeting_date),
    )


def replace_extraction(
    conn: sqlite3.Connection,
    payload: dict[str, Any],
    *,
    started_at: str | None = None,
    finished_at: str | None = None,
    elapsed_sec: float | None = None,
    total_tokens: int | None = None,
    status: str = "PASS",
    output_path: str | None = None,
) -> int:
    """
    Replace items for (meeting_id, model, prompt_version) and insert a run row.

    Returns the run id.
    """
    meeting_id = payload["meeting_id"]
    model = payload["model"]
    prompt_version = payload["prompt_version"]
    now = datetime.now(UTC).replace(microsecond=0).isoformat()
    started = started_at or now
    finished = finished_at or now

    conn.execute(
        """
        DELETE FROM item_topics
        WHERE meeting_id = ? AND model = ? AND prompt_version = ?
        """,
        (meeting_id, model, prompt_version),
    )
    conn.execute(
        """
        DELETE FROM items
        WHERE meeting_id = ? AND model = ? AND prompt_version = ?
        """,
        (meeting_id, model, prompt_version),
    )

    kind_map = {
        "decisions": "decision",
        "actions": "action",
        "issues": "issue",
        "risks": "risk",
    }
    for array_key, kind in kind_map.items():
        for item in payload.get(array_key) or []:
            if not isinstance(item, dict):
                continue
            role = item.get("speaker_role") or item.get("owner_role")
            conn.execute(
                """
                INSERT INTO items (
                    id, meeting_id, model, prompt_version, kind,
                    summary, evidence, role, severity, due, evidence_unverified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["id"],
                    meeting_id,
                    model,
                    prompt_version,
                    kind,
                    item.get("summary") or "",
                    item.get("evidence") or "",
                    role,
                    item.get("severity"),
                    item.get("due"),
                    1 if item.get("evidence_unverified") else 0,
                ),
            )
            for topic_id in item.get("topic_ids") or []:
                conn.execute(
                    """
                    INSERT INTO item_topics (
                        item_id, meeting_id, model, prompt_version, topic_id
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (item["id"], meeting_id, model, prompt_version, topic_id),
                )

    cur = conn.execute(
        """
        INSERT INTO runs (
            meeting_id, model, prompt_version, started_at, finished_at,
            elapsed_sec, total_tokens, status, output_path
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            meeting_id,
            model,
            prompt_version,
            started,
            finished,
            elapsed_sec,
            total_tokens,
            status,
            output_path,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def dump_payload_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
