"""Tests for Track B event_at normalization and weighted search ranking."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("chdb")
pytest.importorskip("pydantic")

from app.src.config import BrainConfig  # noqa: E402
from app.src.repository import (  # noqa: E402
    BrainRepository,
    _required_token_matches,
    _tokenize_query,
    resolve_event_at,
)
from app.src.session import ChDBSessionManager  # noqa: E402


def _make_repo(tmp_path: Path) -> BrainRepository:
    config = BrainConfig(data_dir=tmp_path / "chdb_data", db_name="brain_test")
    mgr = ChDBSessionManager(config)
    repo = BrainRepository(mgr, config)
    mgr.set_initializer(repo.init_schema_sync)
    return repo


def test_resolve_event_at_formats_and_fallbacks() -> None:
    """ISO-8601, epoch-ms, source_mtime, and ingested_at fallback order."""
    fallback = "2026-12-27 00:00:00.000"
    assert resolve_event_at("2026-12-06T12:34:56.789Z", "", fallback) == "2026-12-06 12:34:56.789"
    assert resolve_event_at("1700000000123", "", fallback) == "2023-11-14 22:13:20.123"
    assert resolve_event_at("not-a-date", "2026-12-01T00:00:00Z", fallback) == (
        "2026-12-01 00:00:00.000"
    )
    assert resolve_event_at("", "", fallback) == fallback


def test_tokenize_query_and_required_matches() -> None:
    """Drops 1-char tokens and applies ceil(0.7 * N) threshold for N > 3."""
    assert _tokenize_query("a  clickhouse  b  search  ") == ["clickhouse", "search"]
    assert _tokenize_query("x") == ["x"]
    assert _required_token_matches(1) == 1
    assert _required_token_matches(3) == 3
    assert _required_token_matches(4) == 3
    assert _required_token_matches(5) == 4


def test_search_transcripts_weighted_ranking(tmp_path: Path) -> None:
    """PLANNER_RESPONSE and newer events outrank older/USER_INPUT matches."""
    repo = _make_repo(tmp_path)
    now = datetime.now(UTC)
    old_ts = (now - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    new_ts = (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

    async def _run() -> None:
        await repo.ingest_transcript_rows(
            [
                {
                    "source": "host",
                    "agent": "agy-cli",
                    "conversation_id": "c1",
                    "entry_id": "step-1-aaaa",
                    "role": "USER_INPUT",
                    "workspace": "/repo",
                    "content": "clickhouse weighted search ranking query",
                    "timestamp": new_ts,
                },
                {
                    "source": "host",
                    "agent": "agy-cli",
                    "conversation_id": "c1",
                    "entry_id": "step-2-bbbb",
                    "role": "PLANNER_RESPONSE",
                    "workspace": "/repo",
                    "content": "clickhouse weighted search ranking query",
                    "timestamp": new_ts,
                },
                {
                    "source": "host",
                    "agent": "agy-cli",
                    "conversation_id": "c1",
                    "entry_id": "step-3-cccc",
                    "role": "PLANNER_RESPONSE",
                    "workspace": "/repo",
                    "content": "clickhouse weighted search ranking query",
                    "timestamp": old_ts,
                },
            ]
        )
        results = await repo.search_transcripts(query="clickhouse ranking", limit=10)
        assert len(results) == 3
        assert results[0]["entry_id"] == "step-2-bbbb"
        assert results[0]["score"] > results[1]["score"]
        assert results[0]["event_ts"] is not None

    asyncio.run(_run())


def test_search_memories_weighted_ranking(tmp_path: Path) -> None:
    """Title and case-insensitive tag hits outrank content-only hits."""
    repo = _make_repo(tmp_path)

    async def _run() -> None:
        await repo.insert_memory(
            title="General notes",
            content="Mentioned clickhouse once in passing.",
            tags=["misc"],
        )
        await repo.insert_memory(
            title="ClickHouse ranking decision",
            content="Use recency decay with floor.",
            tags=["ClickHouse", "Search"],
        )
        results = await repo.search_memories(query="clickhouse", limit=10)
        assert len(results) == 2
        assert results[0]["title"] == "ClickHouse ranking decision"
        assert results[0]["score"] > results[1]["score"]
        assert results[0]["event_ts"] is not None

    asyncio.run(_run())
