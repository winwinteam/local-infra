"""Application service facade shared by both REST and MCP transport adapters."""

from __future__ import annotations

from typing import Any

import chdb

from .config import BrainConfig
from .repository import BrainRepository
from .session import ChDBSessionManager


def _clamp_limit(limit: int) -> int:
    return max(1, min(int(limit), 200))


class BrainService:
    """Business-logic facade over :class:`BrainRepository` and session lifecycle.

    Both the REST API (:mod:`app.src.rest_api`) and the FastMCP tools
    (:mod:`app.src.mcp_tools`) delegate here so validation, clamping, and
    response shaping stay defined in a single place.

    Args:
        repository: Data-access :class:`BrainRepository`.
        session_manager: Single-writer :class:`ChDBSessionManager`.
        config: Immutable :class:`BrainConfig`.
    """

    def __init__(
        self,
        repository: BrainRepository,
        session_manager: ChDBSessionManager,
        config: BrainConfig,
    ) -> None:
        self._repo = repository
        self._sessions = session_manager
        self._config = config

    async def health(self, *, deep: bool = False) -> dict[str, Any]:
        """Return server health and chDB session state (optionally probing SQL)."""
        if deep:
            await self._repo.ping()
        return {
            "status": "ok",
            "database": self._config.db_name,
            "chdb_version": getattr(chdb, "__version__", "unknown"),
            "session_open": self._sessions.is_open,
            "idle_close_sec": self._config.idle_close_sec,
        }

    async def remember(
        self,
        *,
        content: str,
        title: str = "",
        source: str = "host",
        agent: str = "unknown",
        workspace: str = "",
        category: str = "note",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        dedup_key: str = "",
        origin: str = "manual",
    ) -> dict[str, Any]:
        """Persist a durable memory in ``brain.memories``."""
        return await self._repo.insert_memory(
            content=content,
            title=title,
            source=source,
            agent=agent,
            workspace=workspace,
            category=category,
            tags=tags,
            metadata=metadata,
            dedup_key=dedup_key,
            origin=origin,
        )

    async def search(
        self,
        *,
        query: str,
        source: str = "",
        agent: str = "",
        workspace: str = "",
        category: str = "",
        include_transcripts: bool = False,
        include_superseded: bool = False,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Search memories and optionally mirrored transcripts."""
        safe_limit = _clamp_limit(limit)
        memories = await self._repo.search_memories(
            query=query,
            source=source,
            agent=agent,
            workspace=workspace,
            category=category,
            include_superseded=include_superseded,
            limit=safe_limit,
        )
        result: dict[str, Any] = {"memories": memories}
        if include_transcripts:
            result["transcripts"] = await self._repo.search_transcripts(
                query=query,
                source=source,
                agent=agent,
                workspace=workspace,
                limit=safe_limit,
            )
        return result

    async def recent(
        self,
        *,
        limit: int = 20,
        source: str = "",
        agent: str = "",
        workspace: str = "",
        include_superseded: bool = False,
    ) -> list[dict[str, Any]]:
        """List the most recent memories matching optional filters."""
        return await self._repo.recent_memories(
            limit=_clamp_limit(limit),
            source=source,
            agent=agent,
            workspace=workspace,
            include_superseded=include_superseded,
        )

    async def supersede(
        self,
        memory_id: str,
        *,
        superseded_by: str,
        workspace: str = "",
    ) -> dict[str, Any]:
        """Mark a consolidator-originated memory as superseded."""
        return await self._repo.supersede_memory(
            memory_id,
            superseded_by=superseded_by,
            require_origin="consolidator",
            workspace=workspace,
        )

    async def get_consolidation_state(
        self,
        *,
        source: str = "",
        agent: str = "",
        conversation_id: str = "",
    ) -> list[dict[str, Any]]:
        """Return consolidation watermark rows matching optional filters."""
        return await self._repo.get_consolidation_state(
            source=source,
            agent=agent,
            conversation_id=conversation_id,
        )

    async def upsert_consolidation_state(self, state: dict[str, Any]) -> dict[str, Any]:
        """Upsert a per-conversation consolidation watermark row."""
        return await self._repo.upsert_consolidation_state(state)

    async def query(self, *, sql: str, output_format: str = "JSONEachRow") -> str:
        """Execute a read-only ClickHouse SQL query against chDB."""
        return await self._repo.run_readonly_query(sql, output_format)

    async def stats(self) -> dict[str, Any]:
        """Return memory and transcript counts grouped by ``(source, agent)``."""
        memories, transcripts = await self._repo.get_counts()
        return {
            "chdb_version": getattr(chdb, "__version__", "unknown"),
            "database": self._config.db_name,
            "s3_configured": bool(self._config.s3.endpoint and self._config.s3.bucket),
            "memories": memories,
            "transcripts": transcripts,
        }

    async def ingest_transcripts(self, rows: list[dict[str, Any]]) -> int:
        """Batch-ingest mirrored transcript rows idempotently."""
        return await self._repo.ingest_transcript_rows(rows)

    async def backup(self) -> dict[str, Any]:
        """Export ``memories`` and ``transcripts`` to S3/RustFS as Parquet."""
        return await self._repo.backup_to_s3()

    async def restore(self, *, replace: bool = False) -> dict[str, Any]:
        """Restore ``memories`` and ``transcripts`` from S3/RustFS Parquet snapshots."""
        return await self._repo.restore_from_s3(replace=replace)
