"""Docstring-driven OpenAPI 3.1 generator, Scalar UI, and terminal doc routes."""

from __future__ import annotations

import inspect
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.routing import BaseRoute, Route

from .terminal import render_terminal_page, render_terminal_widget

API_TITLE = "chDB Brain API"
API_VERSION = "1.0.0"
API_DESCRIPTION = (
    "Single-writer **chDB** analytical memory server exposed over **REST** "
    "(`/healthz`, `/api/*`) and **Streamable HTTP MCP** (`/mcp`)."
)
DEFAULT_SERVERS: list[dict[str, Any]] = [
    {"url": "http://127.0.0.1:8765", "description": "Local host PC"},
    {
        "url": "http://{host}:{port}",
        "description": "Custom host or VM gateway",
        "variables": {
            "host": {"default": "127.0.0.1", "description": "Server hostname or host PC IP"},
            "port": {"default": "8765", "description": "Listening TCP port"},
        },
    },
]
MCP_TOOLS_MARKDOWN = """## Streamable HTTP MCP Endpoint (`/mcp`)

Stateless Streamable HTTP MCP server (`FastMCP("chdb-brain", stateless_http=True)`).
Use JSON-RPC `POST /mcp` (`initialize`, `tools/list`, `tools/call`) with the tools below:

| Tool | Purpose |
| :--- | :--- |
| `brain_remember` | Store a durable memory (`source`, `agent`, `workspace`, `category`, `tags`). |
| `brain_search` | Search memories (and optionally transcripts via `include_transcripts=true`). |
| `brain_recent` | List the most recent memories matching optional filters. |
| `brain_query` | Run read-only SQL (`SELECT`, `WITH`, `SHOW`, `DESCRIBE`, `DESC`, `EXPLAIN`). |
| `brain_stats` | Return memory and transcript counts grouped by `(source, agent)`. |
| `brain_backup` | Export `memories` and `transcripts` as Parquet snapshots to S3/RustFS. |
| `brain_restore` | Restore `memories` and `transcripts` from Parquet snapshots in S3/RustFS. |
"""


def describe_mcp_tools() -> str:
    """Return a Markdown summary of the ``/mcp`` endpoint and registered tools."""
    return MCP_TOOLS_MARKDOWN


_DOC_ATTR = "__api_doc__"
_SECTION_HEADER_RE = re.compile(r"^(Query Params|Args|Returns|Raises):\s*$")
_PARAM_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$")


@dataclass(frozen=True)
class QueryParamSpec:
    """OpenAPI specification for a URL query parameter.

    Attributes:
        name: Query parameter name.
        param_type: JSON Schema primitive type (e.g. ``string``, ``integer``, ``boolean``).
        required: Whether the parameter is mandatory.
        default: Optional default value advertised in the schema.
        description: Fallback description if omitted from the handler's docstring.
    """

    name: str
    param_type: str = "string"
    required: bool = False
    default: Any = None
    description: str = ""


@dataclass(frozen=True)
class EndpointDocMeta:
    """Metadata attached to a Starlette endpoint via :func:`api_doc`."""

    tags: tuple[str, ...] = ()
    request_model: type[BaseModel] | None = None
    response_model: type[BaseModel] | None = None
    status_code: int = 200
    query_params: tuple[QueryParamSpec, ...] = ()
    error_responses: dict[int, tuple[str, type[BaseModel]]] = field(default_factory=dict)
    operation_id: str | None = None


def api_doc(
    *,
    tags: Sequence[str] = (),
    request_model: type[BaseModel] | None = None,
    response_model: type[BaseModel] | None = None,
    status_code: int = 200,
    query_params: Sequence[QueryParamSpec] = (),
    error_responses: dict[int, tuple[str, type[BaseModel]]] | None = None,
    operation_id: str | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Attach OpenAPI metadata to a Starlette endpoint without wrapping runtime behavior.

    Endpoint ``summary``, ``description``, and query parameter descriptions are
    extracted directly from the decorated function's docstring.
    """
    meta = EndpointDocMeta(
        tags=tuple(tags),
        request_model=request_model,
        response_model=response_model,
        status_code=status_code,
        query_params=tuple(query_params),
        error_responses=dict(error_responses or {}),
        operation_id=operation_id,
    )

    def decorator(func: Callable[..., Any]) -> Callable[..., Any]:
        setattr(func, _DOC_ATTR, meta)
        return func

    return decorator


def parse_docstring(func: Callable[..., Any]) -> tuple[str, str, dict[str, str]]:
    """Parse a Google-style endpoint docstring into summary, description, and param docs.

    Args:
        func: Starlette route handler callable.

    Returns:
        Tuple ``(summary, description, param_docs)`` where ``param_docs`` maps
        query parameter names declared under ``Query Params:`` to descriptions.
    """
    doc = inspect.getdoc(func) or ""
    if not doc:
        return "", "", {}

    lines = doc.splitlines()
    summary = ""
    desc_lines: list[str] = []
    param_docs: dict[str, str] = {}

    section: str | None = None
    current_param: str | None = None

    for raw_line in lines:
        stripped = raw_line.strip()
        if not summary:
            if stripped:
                summary = stripped
            continue

        header_match = _SECTION_HEADER_RE.match(stripped)
        if header_match:
            section = header_match.group(1)
            current_param = None
            continue

        if section is None:
            desc_lines.append(stripped)
        elif section == "Query Params":
            if not stripped:
                current_param = None
                continue
            param_match = _PARAM_LINE_RE.match(stripped)
            if param_match:
                current_param = param_match.group(1)
                param_docs[current_param] = param_match.group(2).strip()
            elif current_param is not None:
                param_docs[current_param] = f"{param_docs[current_param]} {stripped}".strip()

    description = re.sub(r"\n{3,}", "\n\n", "\n".join(desc_lines)).strip()
    return summary, description, param_docs


def _register_model_schema(
    model: type[BaseModel],
    schemas: dict[str, dict[str, Any]],
) -> dict[str, str]:
    """Register a Pydantic model (and nested ``$defs``) in ``components.schemas``."""
    name = model.__name__
    if name not in schemas:
        raw_schema = model.model_json_schema(ref_template="#/components/schemas/{model}")
        defs = raw_schema.pop("$defs", None)
        if isinstance(defs, dict):
            for def_name, def_schema in defs.items():
                schemas.setdefault(def_name, def_schema)
        schemas[name] = raw_schema
    return {"$ref": f"#/components/schemas/{name}"}


def build_openapi_schema(
    routes: Sequence[BaseRoute],
    *,
    title: str,
    version: str,
    description: str,
    extra_markdown: str = "",
    servers: Sequence[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Build an OpenAPI 3.1.0 specification from ``@api_doc``-annotated routes."""
    paths: dict[str, dict[str, Any]] = {}
    schemas: dict[str, dict[str, Any]] = {}

    for route in routes:
        if not isinstance(route, Route):
            continue
        meta: EndpointDocMeta | None = getattr(route.endpoint, _DOC_ATTR, None)
        if meta is None:
            continue

        summary, body_desc, param_docs = parse_docstring(route.endpoint)
        methods = sorted(m.lower() for m in (route.methods or set()) if m.upper() != "HEAD")

        for method in methods:
            op: dict[str, Any] = {
                "operationId": meta.operation_id or f"{method}_{route.endpoint.__name__}",
                "summary": summary or route.endpoint.__name__,
                "description": body_desc or summary,
            }
            if meta.tags:
                op["tags"] = list(meta.tags)

            if meta.query_params:
                params: list[dict[str, Any]] = []
                for spec in meta.query_params:
                    schema_obj: dict[str, Any] = {"type": spec.param_type}
                    if spec.default is not None:
                        schema_obj["default"] = spec.default
                    params.append(
                        {
                            "name": spec.name,
                            "in": "query",
                            "required": spec.required,
                            "description": param_docs.get(spec.name) or spec.description,
                            "schema": schema_obj,
                        }
                    )
                op["parameters"] = params

            if meta.request_model is not None:
                op["requestBody"] = {
                    "required": True,
                    "content": {
                        "application/json": {
                            "schema": _register_model_schema(meta.request_model, schemas)
                        }
                    },
                }

            responses: dict[str, dict[str, Any]] = {}
            success_entry: dict[str, Any] = {"description": "Successful response"}
            if meta.response_model is not None:
                success_entry["content"] = {
                    "application/json": {
                        "schema": _register_model_schema(meta.response_model, schemas)
                    }
                }
            responses[str(meta.status_code)] = success_entry

            for err_code, (err_desc, err_model) in sorted(meta.error_responses.items()):
                responses[str(err_code)] = {
                    "description": err_desc,
                    "content": {
                        "application/json": {"schema": _register_model_schema(err_model, schemas)}
                    },
                }
            op["responses"] = responses
            paths.setdefault(route.path, {})[method] = op

    full_description = description.strip()
    if extra_markdown.strip():
        full_description = f"{full_description}\n\n{extra_markdown.strip()}"

    schema: dict[str, Any] = {
        "openapi": "3.1.0",
        "info": {
            "title": title,
            "version": version,
            "description": full_description,
        },
        "paths": paths,
        "components": {"schemas": schemas},
    }
    if servers is not None:
        schema["servers"] = list(servers)
    return schema


def render_scalar_html(
    *,
    title: str,
    openapi_url: str = "./openapi.json",
    include_terminal: bool = True,
) -> str:
    """Render a standalone HTML page hosting Scalar API Reference."""
    terminal_html = render_terminal_widget(mode="drawer") if include_terminal else ""
    return f"""<!doctype html>
<html lang="en">
<head>
  <title>{title} — API Reference</title>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
</head>
<body>
  <div id="app"></div>
  <script src="https://cdn.jsdelivr.net/npm/@scalar/api-reference"></script>
  <script>
    Scalar.createApiReference('#app', {{
      url: '{openapi_url}',
      theme: 'default',
      darkMode: true,
      layout: 'modern',
      defaultHttpClient: {{
        targetKey: 'shell',
        clientKey: 'curl'
      }}
    }});
  </script>
{terminal_html}
</body>
</html>
"""


def create_doc_routes(
    app_routes: Sequence[BaseRoute],
    *,
    title: str,
    version: str,
    description: str,
    extra_markdown: str = "",
    servers: Sequence[dict[str, Any]] | None = None,
) -> list[Route]:
    """Create ``/openapi.json``, ``/docs`` (Scalar + drawer), ``/terminal``, and ``/redoc``."""
    cached_schema: dict[str, Any] | None = None

    async def openapi_json(_request: Request) -> JSONResponse:
        nonlocal cached_schema
        if cached_schema is None:
            cached_schema = build_openapi_schema(
                app_routes,
                title=title,
                version=version,
                description=description,
                extra_markdown=extra_markdown,
                servers=servers if servers is not None else DEFAULT_SERVERS,
            )
        return JSONResponse(cached_schema)

    async def scalar_docs(_request: Request) -> HTMLResponse:
        return HTMLResponse(render_scalar_html(title=title, openapi_url="/openapi.json"))

    async def terminal_page(_request: Request) -> HTMLResponse:
        return HTMLResponse(render_terminal_page(title=f"{title} — Terminal"))

    async def redoc_redirect(_request: Request) -> RedirectResponse:
        return RedirectResponse(url="/docs", status_code=307)

    return [
        Route("/openapi.json", openapi_json, methods=["GET"]),
        Route("/docs", scalar_docs, methods=["GET"]),
        Route("/terminal", terminal_page, methods=["GET"]),
        Route("/redoc", redoc_redirect, methods=["GET"]),
    ]
