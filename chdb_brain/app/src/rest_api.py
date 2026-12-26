"""Starlette REST API adapter delegating to :class:`BrainService`."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .config import S3OperationError, S3UnavailableError
from .models import (
    BackupResponse,
    ErrorResponse,
    HealthResponse,
    MemoryCreateRequest,
    MemoryCreateResponse,
    MemorySearchResponse,
    RestoreResponse,
    TranscriptIngestRequest,
    TranscriptIngestResponse,
)
from .openapi import QueryParamSpec, api_doc

if TYPE_CHECKING:
    from .service import BrainService

logger = logging.getLogger(__name__)


def create_rest_routes(service: BrainService) -> list[Route]:
    """Build all REST API routes backed by the shared :class:`BrainService`."""

    @api_doc(
        tags=["System"],
        response_model=HealthResponse,
        query_params=[QueryParamSpec("deep", param_type="boolean", default=False)],
    )
    async def healthz(request: Request) -> JSONResponse:
        """Check server health and embedded chDB session status.

        Returns engine metadata and whether the single-writer chDB session is
        currently open in memory.

        Query Params:
            deep: When ``true``, runs a live ``SELECT 1`` probe against chDB.
        """
        deep = request.query_params.get("deep", "false").lower() == "true"
        return JSONResponse(await service.health(deep=deep))

    @api_doc(
        tags=["Memories"],
        request_model=MemoryCreateRequest,
        response_model=MemoryCreateResponse,
        status_code=201,
        error_responses={400: ("Missing or blank content", ErrorResponse)},
    )
    async def api_create_memory(request: Request) -> JSONResponse:
        """Store a durable memory in ``brain.memories``.

        Validates that ``content`` is non-empty, inserts the record under the
        single-writer chDB lock, and returns the generated memory metadata.
        """
        body = await request.json()
        content = str(body.get("content", "")).strip()
        if not content:
            return JSONResponse({"error": "content is required"}, status_code=400)
        saved = await service.remember(
            content=content,
            title=str(body.get("title", "")),
            source=str(body.get("source", "host")),
            agent=str(body.get("agent", "unknown")),
            workspace=str(body.get("workspace", "")),
            category=str(body.get("category", "note")),
            tags=body.get("tags") or [],
            metadata=body.get("metadata") or {},
        )
        return JSONResponse(saved, status_code=201)

    @api_doc(
        tags=["Memories"],
        response_model=MemorySearchResponse,
        query_params=[
            QueryParamSpec("q", param_type="string", default=""),
            QueryParamSpec("source", param_type="string", default=""),
            QueryParamSpec("agent", param_type="string", default=""),
            QueryParamSpec("workspace", param_type="string", default=""),
            QueryParamSpec("category", param_type="string", default=""),
            QueryParamSpec("include_transcripts", param_type="boolean", default=False),
            QueryParamSpec("limit", param_type="integer", default=20),
        ],
    )
    async def api_search_memories(request: Request) -> JSONResponse:
        """Search or list recent memories (and optionally mirrored transcripts).

        When ``q`` is supplied, performs case-insensitive substring matching on
        ``content`` and ``title`` plus case-insensitive exact tag matching. Otherwise
        returns the most recently created memories.

        Query Params:
            q: Optional search term; omit to list recent memories.
            source: Filter by environment origin tag (e.g. ``host`` or ``vm``).
            agent: Filter by agent/provider tag (e.g. ``agy-cli``, ``claude``).
            workspace: Case-insensitive substring filter on workspace path.
            category: Filter by memory category (e.g. ``fact``, ``decision``, ``fix``).
            include_transcripts: When ``true`` and ``q`` is set, also searches
                deduplicated ``transcripts FINAL``.
            limit: Maximum rows returned (clamped between 1 and 200).
        """
        q = request.query_params.get("q", "")
        source = request.query_params.get("source", "")
        agent = request.query_params.get("agent", "")
        workspace = request.query_params.get("workspace", "")
        category = request.query_params.get("category", "")
        include_transcripts = (
            request.query_params.get("include_transcripts", "false").lower() == "true"
        )
        limit = int(request.query_params.get("limit", "20"))
        if q:
            res = await service.search(
                query=q,
                source=source,
                agent=agent,
                workspace=workspace,
                category=category,
                include_transcripts=include_transcripts,
                limit=limit,
            )
            return JSONResponse(res)
        recent = await service.recent(
            limit=limit,
            source=source,
            agent=agent,
            workspace=workspace,
        )
        return JSONResponse({"memories": recent})

    @api_doc(
        tags=["Transcripts"],
        request_model=TranscriptIngestRequest,
        response_model=TranscriptIngestResponse,
        error_responses={400: ("Invalid rows payload", ErrorResponse)},
    )
    async def api_ingest_transcripts(request: Request) -> JSONResponse:
        """Batch-ingest mirrored conversation transcripts idempotently.

        Inserts rows into ``ReplacingMergeTree(ingested_at)`` keyed by
        ``(source, agent, conversation_id, entry_id)``.
        """
        body = await request.json()
        rows = body.get("rows", [])
        if not isinstance(rows, list):
            return JSONResponse({"error": "rows must be a list"}, status_code=400)
        inserted = await service.ingest_transcripts(rows)
        return JSONResponse({"ingested": inserted}, status_code=200)

    @api_doc(
        tags=["Backup"],
        response_model=BackupResponse,
        error_responses={
            400: ("S3 backup is not configured", ErrorResponse),
            502: ("S3/RustFS snapshot operation failed", ErrorResponse),
            503: ("S3/RustFS endpoint is unreachable", ErrorResponse),
        },
    )
    async def api_backup(_request: Request) -> JSONResponse:
        """Export memories and transcripts as Parquet snapshots to S3/RustFS.

        Writes ``memories.parquet`` and ``transcripts.parquet`` via ClickHouse's
        ``s3()`` table function with ``s3_truncate_on_insert = 1``.
        """
        logger.info("POST /api/backup requested")
        try:
            return JSONResponse(await service.backup(), status_code=200)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except S3UnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except S3OperationError as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    @api_doc(
        tags=["Backup"],
        response_model=RestoreResponse,
        query_params=[QueryParamSpec("replace", param_type="boolean", default=False)],
        error_responses={
            400: ("S3 backup is not configured", ErrorResponse),
            502: ("S3/RustFS snapshot operation failed", ErrorResponse),
            503: ("S3/RustFS endpoint is unreachable", ErrorResponse),
        },
    )
    async def api_restore(request: Request) -> JSONResponse:
        """Restore memories and transcripts from S3/RustFS Parquet snapshots.

        By default (``replace=false``), restores only missing rows idempotently
        via ``LEFT ANTI JOIN`` (append-only: preserves existing local rows and
        avoids duplicates). When ``replace=true``, verifies both Parquet
        snapshots are readable, then truncates both tables before importing
        (for disaster-recovery resets).

        Query Params:
            replace: When ``true``, verifies snapshots and truncates
                ``memories`` and ``transcripts`` before importing. Leave
                ``false`` (default) for idempotent append-only restore.
        """
        replace = request.query_params.get("replace", "false").lower() == "true"
        logger.info("POST /api/restore?replace=%s requested", replace)
        try:
            return JSONResponse(await service.restore(replace=replace), status_code=200)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except S3UnavailableError as exc:
            return JSONResponse({"error": str(exc)}, status_code=503)
        except S3OperationError as exc:
            return JSONResponse({"error": str(exc)}, status_code=502)

    return [
        Route("/healthz", healthz, methods=["GET"]),
        Route("/api/memories", api_create_memory, methods=["POST"]),
        Route("/api/memories", api_search_memories, methods=["GET"]),
        Route("/api/ingest/transcripts", api_ingest_transcripts, methods=["POST"]),
        Route("/api/backup", api_backup, methods=["POST"]),
        Route("/api/restore", api_restore, methods=["POST"]),
    ]
