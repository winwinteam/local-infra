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


def test_collect_brain_transcripts_prefers_transcript_full(fake_gemini_dir: Path) -> None:
    """sync_gemini should prefer transcript_full.jsonl over truncated transcript.jsonl."""
    rows = sync_gemini._collect_brain_transcripts(fake_gemini_dir, source="host", agent="agy-cli")
    assert rows[1]["content"] == "Full response content without truncation."


def test_collect_brain_transcripts_skips_tool_envelopes_and_blank_rows(tmp_path: Path) -> None:
    """Tool-call-only envelopes, blank content, and blank roles should be skipped."""
    logs_dir = tmp_path / "brain" / "conv-hygiene" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    records = [
        {
            "step_index": "1",
            "created_at": "2026-12-06T00:00:00Z",
            "type": "PLANNER_RESPONSE",
            "tool_calls": [{"name": "read_file"}],
        },
        {
            "step_index": "2",
            "created_at": "2026-12-06T00:01:00Z",
            "type": "",
            "content": "No role here",
        },
        {
            "step_index": "3",
            "created_at": "2026-12-06T00:02:00Z",
            "type": "USER_INPUT",
            "content": "   ",
        },
        {
            "step_index": "4",
            "created_at": "2026-12-06T00:03:00Z",
            "type": "PLANNER_RESPONSE",
            "content": "x" * 20000,
        },
        {
            "step_index": "5",
            "created_at": "2026-12-06T00:04:00Z",
            "type": "GENERIC",
            "content": "g" * 20000,
        },
    ]
    (logs_dir / "transcript.jsonl").write_text(
        "\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8"
    )
    rows = sync_gemini._collect_brain_transcripts(
        tmp_path, source="host", agent="agy-cli", workspace_map={}
    )
    assert len(rows) == 2
    assert len(rows[0]["content"]) == 20000
    assert len(rows[1]["content"]) == 16000


def test_collect_excludes_consolidator_by_project_id(tmp_path: Path) -> None:
    """Conversations with the consolidator project_id should be excluded."""
    logs_dir = tmp_path / "brain" / "conv-cons" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "transcript.jsonl").write_text(
        json.dumps(
            {
                "step_index": "1",
                "created_at": "2026-12-06T00:00:00Z",
                "type": "USER_INPUT",
                "content": "<USER_REQUEST>\nhello\n</USER_REQUEST>",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rows = sync_gemini._collect_brain_transcripts(
        tmp_path,
        source="host",
        agent="agy-cli",
        workspace_map={},
        project_map={"conv-cons": "custom-cons-id"},
        consolidate_project_ids={"chdb-consolidate", "custom-cons-id"},
    )
    assert rows == []


def test_collect_sentinel_fallback_only_checks_first_user_input(tmp_path: Path) -> None:
    """First USER_INPUT starting with sentinel is excluded; mid-conversation mention is kept."""
    excluded_dir = tmp_path / "brain" / "conv-sentinel" / ".system_generated" / "logs"
    excluded_dir.mkdir(parents=True)
    (excluded_dir / "transcript.jsonl").write_text(
        json.dumps(
            {
                "step_index": "1",
                "created_at": "2026-12-06T00:00:00Z",
                "type": "USER_INPUT",
                "content": "<USER_REQUEST>\n[chdb-consolidate] extract\n</USER_REQUEST>",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    kept_dir = tmp_path / "brain" / "conv-design" / ".system_generated" / "logs"
    kept_dir.mkdir(parents=True)
    (kept_dir / "transcript.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "step_index": "1",
                        "created_at": "2026-12-06T00:00:00Z",
                        "type": "USER_INPUT",
                        "content": "<USER_REQUEST>\nDesign note\n</USER_REQUEST>",
                    }
                ),
                json.dumps(
                    {
                        "step_index": "2",
                        "created_at": "2026-12-06T00:01:00Z",
                        "type": "USER_INPUT",
                        "content": (
                            "<USER_REQUEST>\n[chdb-consolidate] mentioned later\n</USER_REQUEST>"
                        ),
                    }
                ),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    rows = sync_gemini._collect_brain_transcripts(
        tmp_path, source="host", agent="agy-cli", workspace_map={}, project_map={}
    )
    assert [r["conversation_id"] for r in rows] == ["conv-design", "conv-design"]


def test_build_entry_id_is_distinct_for_restarted_step_index(fake_gemini_dir: Path) -> None:
    """Duplicate step_index at different timestamps must yield distinct composite keys."""
    rows = sync_gemini._collect_brain_transcripts(fake_gemini_dir, source="host", agent="agy-cli")
    ids = [r["entry_id"] for r in rows]
    assert all(eid.startswith("step-") for eid in ids)
    assert len(ids) == len(set(ids))
    assert ids[0].startswith("step-64-")
    assert ids[2].startswith("step-64-")
    assert ids[0] != ids[2]


def test_build_entry_id_falls_back_to_line_index_without_step_index() -> None:
    """Records missing step_index should fall back to line-{idx}."""
    assert sync_gemini._build_entry_id({"type": "USER_INPUT"}, 7, "", "USER_INPUT") == "line-7"


def test_collect_filters_by_conversation_ids(fake_gemini_dir: Path) -> None:
    """conversation_ids filter should return only matching conversations."""
    rows = sync_gemini._collect_brain_transcripts(
        fake_gemini_dir,
        source="host",
        agent="agy-cli",
        conversation_ids={"non-existent"},
    )
    assert rows == []


def test_checkpoint_round_trip_and_default_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Checkpoint save/load should round-trip atomically and respect XDG_STATE_HOME."""
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert (
        sync_gemini.default_checkpoint_path()
        == tmp_path / "state" / "chdb_brain" / "sync_checkpoint.json"
    )
    cp_path = tmp_path / "cp" / "sync_checkpoint.json"
    assert sync_gemini._load_checkpoint(cp_path) == {}
    data = {
        "/tmp/t.jsonl": {
            "mtime_ns": 123,
            "size": 456,
            "max_created_at": "2026-12-06T00:00:00Z",
            "first_line_sha1": "abc",
        }
    }
    sync_gemini._save_checkpoint(cp_path, data)
    assert sync_gemini._load_checkpoint(cp_path) == data


def test_checkpoint_incremental_skip_and_append(fake_gemini_dir: Path) -> None:
    """Unchanged files are skipped; appended files only emit created_at >= max_created_at."""
    checkpoint: dict[str, dict[str, object]] = {}
    first_rows = sync_gemini._collect_brain_transcripts(
        fake_gemini_dir, source="host", agent="agy-cli", checkpoint=checkpoint
    )
    assert len(first_rows) == 3
    assert len(checkpoint) == 1

    # Unchanged file -> 0 rows
    second_rows = sync_gemini._collect_brain_transcripts(
        fake_gemini_dir, source="host", agent="agy-cli", checkpoint=checkpoint
    )
    assert second_rows == []

    # Append a new record at the same timestamp as the last one + one newer record
    transcript_path = next(iter(checkpoint))
    last_ts = first_rows[-1]["timestamp"]
    appended = [
        {
            "step_index": "65",
            "created_at": last_ts,
            "type": "PLANNER_RESPONSE",
            "content": "Same-second boundary record",
        },
        {
            "step_index": "66",
            "created_at": "2026-12-06T01:00:00Z",
            "type": "PLANNER_RESPONSE",
            "content": "Newer record",
        },
    ]
    with Path(transcript_path).open("a", encoding="utf-8") as f:
        for rec in appended:
            f.write(json.dumps(rec) + "\n")

    third_rows = sync_gemini._collect_brain_transcripts(
        fake_gemini_dir, source="host", agent="agy-cli", checkpoint=checkpoint
    )
    # Includes boundary record (same created_at) + both new records
    assert len(third_rows) == 3
    assert third_rows[-1]["content"] == "Newer record"
    assert checkpoint[transcript_path]["max_created_at"] == "2026-12-06T01:00:00Z"


def test_checkpoint_compaction_detection_and_full_flag(tmp_path: Path) -> None:
    """Shrinking file size, changed first line, or --full triggers full re-sync."""
    logs_dir = tmp_path / "brain" / "conv-compact" / ".system_generated" / "logs"
    logs_dir.mkdir(parents=True)
    t_path = logs_dir / "transcript.jsonl"
    rec1 = {
        "step_index": "1",
        "created_at": "2026-12-06T00:00:00Z",
        "type": "USER_INPUT",
        "content": "First line original",
    }
    rec2 = {
        "step_index": "2",
        "created_at": "2026-12-06T00:05:00Z",
        "type": "PLANNER_RESPONSE",
        "content": "Second line",
    }
    t_path.write_text(json.dumps(rec1) + "\n" + json.dumps(rec2) + "\n", encoding="utf-8")

    checkpoint: dict[str, dict[str, object]] = {}
    rows = sync_gemini._collect_brain_transcripts(
        tmp_path,
        source="host",
        agent="agy-cli",
        workspace_map={},
        project_map={},
        checkpoint=checkpoint,
    )
    assert len(rows) == 2

    # Case 1: first_line_sha1 changed (even with larger file size) -> full re-sync
    rec1_mod = {**rec1, "content": "First line modified and slightly longer"}
    t_path.write_text(json.dumps(rec1_mod) + "\n" + json.dumps(rec2) + "\n", encoding="utf-8")
    rows_changed = sync_gemini._collect_brain_transcripts(
        tmp_path,
        source="host",
        agent="agy-cli",
        workspace_map={},
        project_map={},
        checkpoint=checkpoint,
    )
    assert len(rows_changed) == 2

    # Case 2: size shrank -> full re-sync
    t_path.write_text(json.dumps(rec1) + "\n", encoding="utf-8")
    rows_shrunk = sync_gemini._collect_brain_transcripts(
        tmp_path,
        source="host",
        agent="agy-cli",
        workspace_map={},
        project_map={},
        checkpoint=checkpoint,
    )
    assert len(rows_shrunk) == 1

    # Case 3: full=True ignores unchanged checkpoint
    rows_full = sync_gemini._collect_brain_transcripts(
        tmp_path,
        source="host",
        agent="agy-cli",
        workspace_map={},
        project_map={},
        checkpoint=checkpoint,
        full=True,
    )
    assert len(rows_full) == 1
