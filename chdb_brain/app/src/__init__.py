"""Modular building blocks for the chDB Brain MCP + REST server.

Heavy runtime imports (``chdb``, ``mcp``) are loaded lazily via PEP 562
``__getattr__`` so static OpenAPI / Scalar documentation builds only need
``pydantic`` and ``starlette``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .config import BrainConfig, S3Config
from .openapi import (
    API_DESCRIPTION,
    API_TITLE,
    API_VERSION,
    DEFAULT_SERVERS,
    QueryParamSpec,
    api_doc,
    build_openapi_schema,
    create_doc_routes,
    describe_mcp_tools,
    render_scalar_html,
)
from .rest_api import create_rest_routes
from .terminal import render_terminal_page, render_terminal_widget

if TYPE_CHECKING:
    from .mcp_tools import create_mcp_server
    from .repository import BrainRepository
    from .service import BrainService
    from .session import ChDBSessionManager

__all__ = [
    "API_DESCRIPTION",
    "API_TITLE",
    "API_VERSION",
    "DEFAULT_SERVERS",
    "BrainConfig",
    "BrainRepository",
    "BrainService",
    "ChDBSessionManager",
    "QueryParamSpec",
    "S3Config",
    "api_doc",
    "build_openapi_schema",
    "create_doc_routes",
    "create_mcp_server",
    "create_rest_routes",
    "describe_mcp_tools",
    "render_scalar_html",
    "render_terminal_page",
    "render_terminal_widget",
]


def __getattr__(name: str) -> Any:
    if name == "ChDBSessionManager":
        from .session import ChDBSessionManager

        return ChDBSessionManager
    if name == "BrainRepository":
        from .repository import BrainRepository

        return BrainRepository
    if name == "BrainService":
        from .service import BrainService

        return BrainService
    if name == "create_mcp_server":
        from .mcp_tools import create_mcp_server

        return create_mcp_server
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
