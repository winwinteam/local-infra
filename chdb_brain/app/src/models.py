"""Typed Pydantic v2 request/response DTO schemas for OpenAPI documentation."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    """Service health and embedded chDB session status."""

    status: str = Field(description="Health status string (`ok`).")
    database: str = Field(description="Configured chDB database name.")
    chdb_version: str = Field(description="Installed chDB engine version.")
    session_open: bool = Field(description="Whether a chDB session is currently open in memory.")
    idle_close_sec: int = Field(description="Idle timeout in seconds before auto-closing chDB.")


class MemoryCreateRequest(BaseModel):
    """Payload for persisting a new durable memory."""

    content: str = Field(description="Fact, decision, fix, preference, or note to remember.")
    title: str = Field(default="", description="Optional short title for quick scanning.")
    source: str = Field(default="host", description="Environment origin, e.g. 'host' or 'vm'.")
    agent: str = Field(
        default="unknown",
        description="Agent/provider name, e.g. 'agy-cli', 'claude', or 'codex'.",
    )
    workspace: str = Field(default="", description="Repository or project path/name.")
    category: str = Field(
        default="note",
        description="Memory category, e.g. 'fact', 'decision', 'preference', 'fix', 'note'.",
    )
    tags: list[str] = Field(default_factory=list, description="Optional list of keyword tags.")
    metadata: dict[str, Any] = Field(
        default_factory=dict, description="Optional structured JSON metadata."
    )
    dedup_key: str = Field(
        default="", description="Optional idempotency key for atomic deduplication."
    )
    origin: str = Field(default="manual", description="Provenance tag: 'manual' or 'consolidator'.")


class MemoryCreateResponse(BaseModel):
    """Summary metadata of a newly created memory record."""

    id: str = Field(description="Generated UUID for the stored memory.")
    source: str = Field(description="Environment origin tag.")
    agent: str = Field(description="Agent/provider tag.")
    workspace: str = Field(description="Repository or project path/name.")
    category: str = Field(description="Memory category.")
    tags: list[str] = Field(description="Keyword tags attached to the memory.")
    title: str = Field(description="Short title of the memory.")
    created_at: str = Field(description="UTC creation timestamp (`YYYY-MM-DD HH:MM:SS.mmm`).")
    origin: str = Field(default="manual", description="Provenance tag.")
    deduplicated: bool = Field(
        default=False, description="True if an existing row matched dedup_key."
    )


class MemoryItem(BaseModel):
    """Stored memory record returned by search and recent queries."""

    id: str = Field(description="Unique memory UUID.")
    source: str = Field(description="Environment origin tag.")
    agent: str = Field(description="Agent/provider tag.")
    workspace: str = Field(description="Repository or project path/name.")
    category: str = Field(description="Memory category.")
    tags: list[str] = Field(description="Keyword tags.")
    title: str = Field(description="Short title.")
    content: str = Field(description="Full stored memory text.")
    created_at: str = Field(description="UTC creation timestamp.")
    origin: str = Field(default="manual", description="Provenance tag ('manual' | 'consolidator').")
    status: str = Field(default="active", description="Lifecycle status ('active' | 'superseded').")
    superseded_by: str = Field(default="", description="ID of superseding memory, if any.")
    score: float | None = Field(default=None, description="Weighted relevance score.")
    event_ts: str | None = Field(default=None, description="Normalized UTC event timestamp.")


class MemorySupersedeRequest(BaseModel):
    """Payload for marking a consolidator memory as superseded."""

    superseded_by: str = Field(description="ID of the replacement memory.")
    workspace: str = Field(default="", description="Optional workspace guard.")


class MemorySupersedeResponse(BaseModel):
    """Confirmation of a memory supersede mutation."""

    id: str = Field(description="ID of the superseded memory.")
    status: str = Field(description="New lifecycle status (`superseded`).")
    superseded_by: str = Field(description="ID of the replacement memory.")


class ConsolidationStateItem(BaseModel):
    """Per-conversation consolidation watermark and status row."""

    source: str = Field(default="host")
    agent: str = Field(default="agy-cli")
    conversation_id: str
    last_event_at: str = Field(default="1970-01-01 00:00:00.000")
    last_step_index: int = Field(default=0)
    status: str = Field(default="ok")
    attempts: int = Field(default=0)
    memories_created: int = Field(default=0)
    model: str = Field(default="")
    prompt_version: str = Field(default="")
    last_error: str = Field(default="")
    updated_at: str = Field(default="")


class ConsolidationStateListResponse(BaseModel):
    """List wrapper for consolidation watermark rows."""

    states: list[ConsolidationStateItem]


class TranscriptItem(BaseModel):
    """Mirrored transcript excerpt returned when `include_transcripts=true`."""

    source: str = Field(description="Environment origin tag.")
    agent: str = Field(description="Agent/provider tag.")
    conversation_id: str = Field(description="Conversation or session identifier.")
    entry_id: str = Field(description="Deduplication entry identifier within the conversation.")
    role: str = Field(description="Entry role or step type.")
    workspace: str = Field(description="Repository or workspace path.")
    content: str = Field(description="Truncated transcript entry content (up to 1000 chars).")
    timestamp: str = Field(description="Original event timestamp string.")
    score: float | None = Field(default=None, description="Weighted relevance score.")
    event_ts: str | None = Field(default=None, description="Normalized UTC event timestamp.")


class MemorySearchResponse(BaseModel):
    """Search or recent-list result container."""

    memories: list[MemoryItem] = Field(description="Matching or most recent memories.")
    transcripts: list[TranscriptItem] | None = Field(
        default=None,
        description="Matching mirrored transcripts when `include_transcripts=true`.",
    )


class TranscriptRowInput(BaseModel):
    """Schema describing a single transcript row accepted during ingestion."""

    source: str = Field(default="host", description="Environment origin tag.")
    agent: str = Field(default="agy-cli", description="Agent/provider tag.")
    conversation_id: str = Field(default="", description="Conversation identifier.")
    entry_id: str = Field(default="", description="Unique entry key inside the conversation.")
    role: str = Field(default="", description="Entry role or event type.")
    workspace: str = Field(default="", description="Workspace path associated with the entry.")
    content: str = Field(default="", description="Entry text content.")
    timestamp: str = Field(default="", description="Original timestamp string.")
    source_mtime: str = Field(default="", description="Optional source file mtime fallback.")


class TranscriptIngestRequest(BaseModel):
    """Batch payload for idempotent transcript ingestion."""

    rows: list[TranscriptRowInput] = Field(
        description=(
            "List of transcript row objects (keys: source, agent, conversation_id, "
            "entry_id, role, workspace, content, timestamp)."
        )
    )


class TranscriptIngestResponse(BaseModel):
    """Confirmation of batch transcript ingestion."""

    ingested: int = Field(description="Number of rows inserted into `transcripts`.")


class BackupResponse(BaseModel):
    """Result returned after exporting Parquet snapshots to S3/RustFS."""

    status: str = Field(description="Operation status (`backed_up`).")
    memories_url: str = Field(description="S3 URL of the `memories.parquet` snapshot.")
    transcripts_url: str = Field(description="S3 URL of the `transcripts.parquet` snapshot.")
    consolidation_state_url: str = Field(
        default="", description="S3 URL of the `consolidation_state.parquet` snapshot."
    )


class RestoreResponse(BaseModel):
    """Result returned after restoring Parquet snapshots from S3/RustFS."""

    status: str = Field(description="Operation status (`restored`).")
    replace: bool = Field(description="Whether existing tables were truncated before restoring.")
    memories_url: str = Field(description="S3 URL of the `memories.parquet` snapshot.")
    transcripts_url: str = Field(description="S3 URL of the `transcripts.parquet` snapshot.")
    consolidation_state_url: str = Field(
        default="", description="S3 URL of the `consolidation_state.parquet` snapshot."
    )


class StatsCountRow(BaseModel):
    """Row count bucket grouped by `(source, agent)`."""

    source: str = Field(description="Environment origin tag.")
    agent: str = Field(description="Agent/provider tag.")
    count: int = Field(description="Number of rows for this `(source, agent)` pair.")


class StatsResponse(BaseModel):
    """Database counts and configuration overview."""

    chdb_version: str = Field(description="Installed chDB engine version.")
    database: str = Field(description="Configured chDB database name.")
    s3_configured: bool = Field(description="Whether S3/RustFS backup settings are configured.")
    memories: list[StatsCountRow] = Field(description="Memory counts grouped by `(source, agent)`.")
    transcripts: list[StatsCountRow] = Field(
        description="Deduplicated transcript counts grouped by `(source, agent)`."
    )


class ErrorResponse(BaseModel):
    """Standard JSON error payload."""

    error: str = Field(description="Human-readable error description.")
