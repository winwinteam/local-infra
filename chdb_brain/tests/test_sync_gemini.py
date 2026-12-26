"""Unit tests for chdb_brain/scripts/sync_gemini.py."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
import sync_gemini


def test_load_workspace_map_prefers_sqlite_and_normalizes_uri(fake_gemini_dir: Path) -> None:
    """SQLite workspace_uris should win over history.jsonl and strip file:// and trailing /."""
    ws_map = sync_gemini._load_workspace_map(fake_gemini_dir)
    assert ws_map["9e61c18a-0000-0000-0000-000000000001"] == "/workspace/my-repo"


def test_load_workspace_map_decodes_percent_encoding(tmp_path: Path) -> None:
    """Percent-encoded spaces in file:// URIs should be decoded."""
    db_path = tmp_path / "conversation_summaries.db"
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            """
            CREATE TABLE conversation_summaries (
                conversation_id TEXT PRIMARY KEY,
                workspace_uris TEXT,
                project_id TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO conversation_summaries VALUES (?, ?, ?)",
            ("conv-space", json.dumps(["file:///workspace/my%20project/"]), "default-cli-project"),
        )
        conn.commit()
    finally:
        conn.close()

    ws_map = sync_gemini._load_workspace_map(tmp_path)
    assert ws_map["conv-space"] == "/workspace/my project"


def test_load_workspace_map_falls_back_to_history_on_missing_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Missing summaries DB should warn and fall back to history.jsonl."""
    (tmp_path / "history.jsonl").write_text(
        json.dumps({"conversationId": "conv-1", "workspace": "/workspace/from-history/"}) + "\n",
        encoding="utf-8",
    )
    ws_map = sync_gemini._load_workspace_map(tmp_path)
    assert ws_map["conv-1"] == "/workspace/from-history"
    assert "WARN:" in capsys.readouterr().err


def test_load_workspace_map_degrades_on_corrupt_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Corrupt summaries DB should warn once and not crash."""
    (tmp_path / "conversation_summaries.db").write_text("not a sqlite db", encoding="utf-8")
    (tmp_path / "history.jsonl").write_text(
        json.dumps({"conversationId": "conv-2", "workspace": "/workspace/fallback"}) + "\n",
        encoding="utf-8",
    )
    ws_map = sync_gemini._load_workspace_map(tmp_path)
    assert ws_map["conv-2"] == "/workspace/fallback"
    assert "WARN:" in capsys.readouterr().err


def test_collect_brain_transcripts_applies_workspace_map(fake_gemini_dir: Path) -> None:
    """Collected transcript rows should carry the resolved workspace path."""
    rows = sync_gemini._collect_brain_transcripts(fake_gemini_dir, source="host", agent="agy-cli")
    assert len(rows) == 3
    assert all(row["workspace"] == "/workspace/my-repo" for row in rows)
