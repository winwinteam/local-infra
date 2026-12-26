"""FastMCP Streamable HTTP adapter exposing the 7 ``brain_*`` MCP tools."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated, Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .openapi import describe_mcp_tools

if TYPE_CHECKING:
    from .service import BrainService

__all__ = ["create_mcp_server", "describe_mcp_tools"]


def create_mcp_server(service: BrainService) -> FastMCP:
    """Create and configure the ``chdb-brain`` :class:`FastMCP` server.

    Every tool uses Google-style docstrings and ``Annotated[..., Field(description=...)]``
    so MCP ``tools/list`` auto-generates complete JSON Schema documentation.
    """
    mcp = FastMCP("chdb-brain", stateless_http=True)

    @mcp.tool()
    async def brain_remember(
        content: Annotated[
            str, Field(description="Fact, decision, fix, preference, or note to remember.")
        ],
        title: Annotated[str, Field(description="Optional short title for quick scanning.")] = "",
        source: Annotated[
            str, Field(description="Environment origin, e.g. 'host' or 'vm'.")
        ] = "host",
        agent: Annotated[
            str, Field(description="Agent/provider name, e.g. 'agy-cli', 'claude', or 'codex'.")
        ] = "unknown",
        workspace: Annotated[str, Field(description="Repository or project path/name.")] = "",
        category: Annotated[
            str,
            Field(
                description="Memory category, e.g. 'fact', 'decision', 'preference', 'fix', 'note'."
            ),
        ] = "note",
        tags: Annotated[
            list[str] | None, Field(description="Optional list of keyword tags.")
        ] = None,
        metadata: Annotated[
            dict[str, Any] | None, Field(description="Optional structured JSON metadata.")
        ] = None,
    ) -> dict[str, Any]:
        """Store a durable memory in the shared chDB brain.

        Persists the entry in ``memories`` with UTC creation timestamp and
        returns the generated UUID plus assigned tags.
        """
        return await service.remember(
            content=content,
            title=title,
            source=source,
            agent=agent,
            workspace=workspace,
            category=category,
            tags=tags,
            metadata=metadata,
        )

    @mcp.tool()
    async def brain_search(
        query: Annotated[
            str, Field(description="Search keyword or substring matched case-insensitively.")
        ],
        source: Annotated[
            str, Field(description="Optional environment origin filter ('host' or 'vm').")
        ] = "",
        agent: Annotated[str, Field(description="Optional agent/provider filter.")] = "",
        workspace: Annotated[
            str, Field(description="Optional case-insensitive workspace substring filter.")
        ] = "",
        category: Annotated[str, Field(description="Optional exact category filter.")] = "",
        include_transcripts: Annotated[
            bool,
            Field(description="When true, also search mirrored `transcripts FINAL` entries."),
        ] = False,
        limit: Annotated[
            int, Field(description="Maximum rows returned per table (clamped to 1..200).")
        ] = 20,
    ) -> dict[str, Any]:
        """Search shared memories (and optionally mirrored transcripts) across agents.

        Matches ``content`` and ``title`` case-insensitively or checks exact
        membership in ``tags``.
        """
        return await service.search(
            query=query,
            source=source,
            agent=agent,
            workspace=workspace,
            category=category,
            include_transcripts=include_transcripts,
            limit=limit,
        )

    @mcp.tool()
    async def brain_recent(
        limit: Annotated[
            int, Field(description="Maximum recent memories to return (clamped to 1..200).")
        ] = 20,
        source: Annotated[
            str, Field(description="Optional environment origin filter ('host' or 'vm').")
        ] = "",
        agent: Annotated[str, Field(description="Optional agent/provider filter.")] = "",
        workspace: Annotated[
            str, Field(description="Optional case-insensitive workspace substring filter.")
        ] = "",
    ) -> list[dict[str, Any]]:
        """List the most recent memories, optionally filtered by source, agent, or workspace."""
        return await service.recent(
            limit=limit,
            source=source,
            agent=agent,
            workspace=workspace,
        )

    @mcp.tool()
    async def brain_query(
        sql: Annotated[
            str,
            Field(
                description=(
                    "Read-only ClickHouse SQL query starting with SELECT, WITH, SHOW, "
                    "DESCRIBE, DESC, or EXPLAIN (supports chDB table functions)."
                )
            ),
        ],
        output_format: Annotated[
            str,
            Field(description="ClickHouse output format, e.g. 'JSONEachRow' or 'PrettyCompact'."),
        ] = "JSONEachRow",
    ) -> str:
        """Run read-only ClickHouse SQL against the chDB brain (supports table functions too).

        Rejects mutating statements (use ``brain_remember`` to store memories).
        """
        return await service.query(sql=sql, output_format=output_format)

    @mcp.tool()
    async def brain_stats() -> dict[str, Any]:
        """Return memory and transcript counts grouped by ``(source, agent)``."""
        return await service.stats()

    @mcp.tool()
    async def brain_backup() -> dict[str, Any]:
        """Export memories and transcripts as Parquet snapshots to S3/RustFS."""
        return await service.backup()

    @mcp.tool()
    async def brain_restore(
        replace: Annotated[
            bool,
            Field(
                description=(
                    "When false (default), restores only missing rows idempotently via "
                    "LEFT ANTI JOIN (append-only). When true, verifies both Parquet snapshots "
                    "are readable, then truncates both tables before importing."
                )
            ),
        ] = False,
    ) -> dict[str, Any]:
        """Restore memories and transcripts from the configured S3/RustFS Parquet snapshots.

        Uses idempotent ``LEFT ANTI JOIN`` append-only semantics by default
        (``replace=false``) so existing local rows are preserved without duplicates.
        """
        return await service.restore(replace=replace)

    return mcp
