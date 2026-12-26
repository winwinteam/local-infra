"""Single-writer chDB Brain MCP + REST API server composition root.

Serves a shared ClickHouse/chDB analytical memory store to multiple agents
(``agy-cli``, ``claude``, ``codex``) across both the host PC and guest VMs:

- **Streamable HTTP MCP:** ``/mcp`` (7 stateless ``brain_*`` tools via FastMCP)
- **REST API:** ``/healthz``, ``/api/memories``, ``/api/ingest/transcripts``,
  ``/api/backup``, ``/api/restore``
- **Auto-generated API Documentation:** ``/openapi.json`` (OpenAPI 3.1.0),
  ``/docs`` (Scalar API Reference + allowlisted terminal drawer),
  ``/terminal`` (standalone allowlisted interactive terminal),
  ``/redoc`` (307 redirect to ``/docs``)

Modular architecture lives under ``app/src/``:

- ``config.py``: immutable :class:`BrainConfig` / :class:`S3Config` value objects
- ``models.py``: typed Pydantic v2 request/response DTO schemas
- ``session.py``: single-writer :class:`ChDBSessionManager` with idle reaper
- ``repository.py``: :class:`BrainRepository` encapsulating ClickHouse DDL & SQL
- ``service.py``: :class:`BrainService` facade shared by REST and MCP adapters
- ``openapi.py``: docstring-driven OpenAPI 3.1 builder and Scalar UI renderer
- ``terminal.py``: read-only allowlisted interactive browser terminal (Option 1)
- ``rest_api.py``: Starlette REST route adapter
- ``mcp_tools.py``: FastMCP tool registrations with rich field descriptions
"""

from __future__ import annotations

import contextlib
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.routing import Mount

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
