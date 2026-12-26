"""Single-writer chDB Brain MCP + REST API server composition root.

Serves a shared ClickHouse/chDB analytical memory store to multiple agents
(``agy-cli``, ``claude``, ``codex``) across both the host PC and guest VMs:

- **Streamable HTTP MCP:** ``/mcp`` (7 stateless ``brain_*`` tools via FastMCP)
- **REST API:** ``/healthz``, ``/api/memories``, ``/api/ingest/transcripts``,
  ``/api/backup``, ``/api/restore``
- **Auto-generated API Documentation:** ``/openapi.json`` (OpenAPI 3.1.0),
  ``/docs`` (Scalar API Reference), ``/redoc`` (307 redirect to ``/docs``)

Modular architecture lives under ``app/src/``:

- ``config.py``: immutable :class:`BrainConfig` / :class:`S3Config` value objects
- ``models.py``: typed Pydantic v2 request/response DTO schemas
- ``session.py``: single-writer :class:`ChDBSessionManager` with idle reaper
- ``repository.py``: :class:`BrainRepository` encapsulating ClickHouse DDL & SQL
- ``service.py``: :class:`BrainService` facade shared by REST and MCP adapters
- ``openapi.py``: docstring-driven OpenAPI 3.1 builder and Scalar UI renderer
- ``rest_api.py``: Starlette REST route adapter
- ``mcp_tools.py``: FastMCP tool registrations with rich field descriptions
"""

from __future__ import annotations

import contextlib
import logging
import sys
import time
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.routing import Mount
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.src import (
    API_DESCRIPTION,
    API_TITLE,
    API_VERSION,
    DEFAULT_SERVERS,
    BrainConfig,
    BrainRepository,
    BrainService,
    ChDBSessionManager,
    create_doc_routes,
    create_mcp_server,
    create_rest_routes,
    describe_mcp_tools,
)

http_logger = logging.getLogger("app.http")


class _HttpTimingMiddleware:
    """Pure-ASGI middleware emitting timing headers and structured access logs.

    Avoids Starlette's ``BaseHTTPMiddleware`` so Streamable HTTP / SSE responses
    on ``/mcp`` are never buffered.

    Args:
        app: Wrapped ASGI application.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Measure request duration and response byte size for HTTP requests."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        start = time.perf_counter()
        status_code = 500
        size_bytes = 0
        method = str(scope.get("method", ""))
        path = str(scope.get("path", ""))
        qs = scope.get("query_string", b"").decode("latin-1")
        target = f"{path}?{qs}" if qs else path

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, size_bytes
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                elapsed_ms = (time.perf_counter() - start) * 1000.0
                headers = list(message.get("headers", ()))
                headers.append((b"x-process-time-ms", f"{elapsed_ms:.2f}".encode("ascii")))
                headers.append((b"server-timing", f"app;dur={elapsed_ms:.2f}".encode("ascii")))
                message = {**message, "headers": headers}
            elif message["type"] == "http.response.body":
                size_bytes += len(message.get("body", b""))
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            total_ms = (time.perf_counter() - start) * 1000.0
            http_logger.info(
                "%s %s status=%d duration_ms=%.2f size_bytes=%d",
                method,
                target,
                status_code,
                total_ms,
                size_bytes,
            )


def _configure_logging() -> None:
    """Ensure ``app.*`` INFO logs stream directly to stdout under Uvicorn/Podman."""
    app_logger = logging.getLogger("app")
    if not app_logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s"))
        app_logger.addHandler(handler)
    app_logger.setLevel(logging.INFO)
    app_logger.propagate = False


def create_app(config: BrainConfig | None = None) -> Starlette:
    """Assemble and return the configured Starlette ASGI application.

    Args:
        config: Optional explicit :class:`BrainConfig`; defaults to loading
            settings from environment variables via :meth:`BrainConfig.from_env`.

    Returns:
        Configured :class:`Starlette` application mounting REST routes,
        auto-generated OpenAPI/Swagger/ReDoc documentation routes, and the
        FastMCP Streamable HTTP server at ``/mcp``.
    """
    _configure_logging()
    cfg = config or BrainConfig.from_env()

    repo_ref: list[BrainRepository] = []

    def _on_init(session: Any) -> None:
        if repo_ref:
            repo_ref[0].init_schema_sync(session)

    session_manager = ChDBSessionManager(cfg, on_init=_on_init)
    repository = BrainRepository(session_manager, cfg)
    repo_ref.append(repository)
    service = BrainService(repository, session_manager, cfg)

    mcp = create_mcp_server(service)
    rest_routes = create_rest_routes(service)
    doc_routes = create_doc_routes(
        rest_routes,
        title=API_TITLE,
        version=API_VERSION,
        description=API_DESCRIPTION,
        extra_markdown=describe_mcp_tools(),
        servers=DEFAULT_SERVERS,
    )

    @contextlib.asynccontextmanager
    async def lifespan(_app: Starlette):
        await session_manager.startup()
        try:
            async with mcp.session_manager.run():
                yield
        finally:
            await session_manager.shutdown()

    # Keep Mount("/", ...) LAST so REST and doc routes always match first.
    app = Starlette(
        routes=[
            *rest_routes,
            *doc_routes,
            Mount("/", app=mcp.streamable_http_app()),
        ],
        middleware=[Middleware(_HttpTimingMiddleware)],
        lifespan=lifespan,
    )
    app.state.brain_service = service
    app.state.config = cfg
    return app


def __getattr__(name: str) -> Any:
    """Lazily build module-level ``app`` for ASGI runners like ``uvicorn app.server:app``."""
    if name == "app":
        return create_app()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> None:
    """Run the chDB Brain server using Uvicorn and environment configuration."""
    cfg = BrainConfig.from_env()
    uvicorn.run(create_app(cfg), host=cfg.listen_ip, port=cfg.port, log_level="info")


if __name__ == "__main__":
    main()
