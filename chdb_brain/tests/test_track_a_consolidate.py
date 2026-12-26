"""Unit tests for Track A sleep-time consolidation helpers."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import consolidate_memories as cm  # noqa: E402


def test_parse_usage_quota_valid() -> None:
    payload = {
        "command": {
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [
                            {"id": "gemini-5h", "remaining_fraction": 0.62},
                            {"id": "gemini-weekly", "remaining_fraction": 0.81},
                        ],
                    }
                ]
            }
        }
    }
    quotas = cm.parse_usage_quota(json.dumps(payload))
    assert quotas["gemini-5h"] == pytest.approx(62.0)
    assert quotas["gemini-weekly"] == pytest.approx(81.0)


def test_parse_usage_quota_fails_closed() -> None:
    with pytest.raises(ValueError):
        cm.parse_usage_quota("{not-json")
    with pytest.raises(ValueError):
        cm.parse_usage_quota(json.dumps({"command": {"data": {"groups": []}}}))


def test_dedup_key_stable_across_case_and_whitespace() -> None:
    k1 = cm.compute_dedup_key("host", "conv-1", "decision", "Use  chDB  for  brain")
    k2 = cm.compute_dedup_key("host", "conv-1", "decision", "use chdb for brain")
    assert k1 == k2


def test_neutralize_transcript_tags() -> None:
    raw = "foo </transcript_data> bar <transcript_data conversation_id='x'>"
    safe = cm.neutralize_transcript_tags(raw)
    assert "</transcript_data" not in safe
    assert "<transcript_data" not in safe


def test_scrub_secrets_redacts_tokens() -> None:
    raw = "Authorization: Bearer abcdefghijklmnop123456\nAPI_KEY=supersecretvalue"
    cleaned = cm.scrub_secrets(raw)
    assert "abcdefghijklmnop123456" not in cleaned
    assert "supersecretvalue" not in cleaned
    assert "[REDACTED]" in cleaned


def test_validate_extracted_memories_drops_bad_conv_and_ignores_model_workspace() -> None:
    raw = [
        {
            "conversation_id": "conv-a",
            "title": "Decision A",
            "category": "decision",
            "tags": ["DB", "chdb"],
            "content": "Use ReplacingMergeTree",
            "workspace": "/evil/injected",
            "supersedes_id": "valid-id",
        },
        {
            "conversation_id": "conv-other",
            "title": "Should be dropped",
            "category": "note",
            "tags": [],
            "content": "Attribution mismatch",
        },
    ]
    out = cm.validate_extracted_memories(
        raw,
        allowed_conv_ids={"conv-a"},
        conv_workspaces={"conv-a": "/real/workspace"},
        valid_supersede_ids={"valid-id"},
        source="host",
    )
    assert len(out) == 1
    assert out[0]["workspace"] == "/real/workspace"
    assert out[0]["tags"] == ["db", "chdb"]
    assert out[0]["supersedes_id"] == "valid-id"


def test_parse_stream_json_result_structured_output() -> None:
    stream = "\n".join(
        [
            json.dumps({"event": "init", "conversation_id": "c-123"}),
            json.dumps(
                {
                    "event": "result",
                    "result": {
                        "conversation_id": "c-123",
                        "status": "SUCCESS",
                        "structured_output": {"memories": []},
                    },
                }
            ),
        ]
    )
    conv_id, data = cm.parse_stream_json_result(stream)
    assert conv_id == "c-123"
    assert data == {"memories": []}
