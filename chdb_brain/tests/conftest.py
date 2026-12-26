"""Shared pytest fixtures for chdb_brain tests."""

from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
CHDB_BRAIN_ROOT = REPO_ROOT / "chdb_brain"
SCRIPTS_DIR = CHDB_BRAIN_ROOT / "scripts"
APP_DIR = CHDB_BRAIN_ROOT / "app"

for _path in (str(REPO_ROOT), str(CHDB_BRAIN_ROOT), str(SCRIPTS_DIR), str(APP_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def _write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    """Write a list of JSON objects as newline-delimited JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


@pytest.fixture
def fake_gemini_dir(tmp_path: Path) -> Path:
    """Create a synthetic ~/.gemini/antigravity-cli tree for testing.

    Includes:
    - brain/<id>/.system_generated/logs/transcript.jsonl (with truncated_fields)
    - brain/<id>/.system_generated/logs/transcript_full.jsonl (full content)
    - A restarted/duplicate step_index ("64") at two different timestamps
    - history.jsonl with fallback workspace mapping
    - conversation_summaries.db with conversation_id, workspace_uris, project_id,
      and last_modified_time
    """
    gemini_dir = tmp_path / ".gemini" / "antigravity-cli"
    brain_dir = gemini_dir / "brain"
    conv_id = "9e61c18a-0000-0000-0000-000000000001"
    logs_dir = brain_dir / conv_id / ".system_generated" / "logs"

    compact_records = [
        {
            "step_index": "64",
            "created_at": "2026-12-05T16:49:00Z",
            "type": "USER_INPUT",
            "content": "<USER_REQUEST>\nFirst question\n</USER_REQUEST>",
        },
        {
            "step_index": "65",
            "created_at": "2026-12-05T16:49:30Z",
            "type": "PLANNER_RESPONSE",
            "content": "Truncated response preview...",
            "truncated_fields": ["content"],
        },
        {
            "step_index": "64",
            "created_at": "2026-12-06T00:06:00Z",
            "type": "USER_INPUT",
            "content": "<USER_REQUEST>\nSecond question after restart\n</USER_REQUEST>",
        },
    ]
    full_records = [
        compact_records[0],
        {
            "step_index": "65",
            "created_at": "2026-12-05T16:49:30Z",
            "type": "PLANNER_RESPONSE",
            "content": "Full response content without truncation.",
        },
        compact_records[2],
    ]

    _write_jsonl(logs_dir / "transcript.jsonl", compact_records)
    _write_jsonl(logs_dir / "transcript_full.jsonl", full_records)

    _write_jsonl(
        gemini_dir / "history.jsonl",
        [
            {
                "conversationId": conv_id,
                "workspace": "/workspace/fallback-proj",
                "display": "First question",
                "timestamp": 1796489340000,
            }
        ],
    )

    db_path = gemini_dir / "conversation_summaries.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                workspace_uris TEXT,
                project_id TEXT,
                last_modified_time TEXT
            )
            """
        )
        conn.execute(
            """
            INSERT INTO conversation_summaries
                (conversation_id, workspace_uris, project_id, last_modified_time)
            VALUES (?, ?, ?, ?)
            """,
            (
                conv_id,
                json.dumps(["file:///workspace/my-repo/"]),
                "default-cli-project",
                "2026-12-06T00:06:00Z",
            ),
        )
        conn.commit()
    finally:
        conn.close()

    return gemini_dir
