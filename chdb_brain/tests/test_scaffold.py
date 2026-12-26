"""Smoke test verifying the chdb_brain pytest scaffolding."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path


def test_fake_gemini_dir_fixture(fake_gemini_dir: Path) -> None:
    """Ensure the synthetic Gemini fixture contains expected logs and SQLite rows."""
    conv_id = "9e61c18a-0000-0000-0000-000000000001"
    logs_dir = fake_gemini_dir / "brain" / conv_id / ".system_generated" / "logs"

    compact_lines = (logs_dir / "transcript.jsonl").read_text(encoding="utf-8").splitlines()
    full_lines = (logs_dir / "transcript_full.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(compact_lines) == 3
    assert len(full_lines) == 3

    compact_recs = [json.loads(line) for line in compact_lines]
    assert [r["step_index"] for r in compact_recs] == ["64", "65", "64"]
    assert compact_recs[1]["truncated_fields"] == ["content"]

    db_path = fake_gemini_dir / "conversation_summaries.db"
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT conversation_id, workspace_uris, project_id FROM conversation_summaries"
        ).fetchone()
    finally:
        conn.close()

    assert row == (conv_id, '["file:///workspace/my-repo/"]', "default-cli-project")
