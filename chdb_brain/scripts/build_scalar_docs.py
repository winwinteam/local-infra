#!/usr/bin/env python3
"""Export chDB Brain's OpenAPI 3.1 spec (and optional standalone Scalar site).

Requires only ``pydantic`` and ``starlette`` (no ``chdb`` runtime required).

Examples:
    python3 scripts/build_scalar_docs.py --out ../docs-portal/public/specs --spec-only
    python3 scripts/build_scalar_docs.py --out /tmp/chdb-scalar
    python3 scripts/build_scalar_docs.py --out /tmp/chdb-scalar --server-url https://brain.example.com
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SERVICE_ROOT = Path(__file__).resolve().parent.parent
if str(SERVICE_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVICE_ROOT))

from app.src.openapi import (  # noqa: E402
    API_DESCRIPTION,
    API_TITLE,
    API_VERSION,
    DEFAULT_SERVERS,
    build_openapi_schema,
    describe_mcp_tools,
    render_scalar_html,
)
from app.src.rest_api import create_rest_routes  # noqa: E402

_CLOUDFLARE_HEADERS = """/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: SAMEORIGIN

/openapi.json
  Cache-Control: public, max-age=300
  Access-Control-Allow-Origin: *
"""


def build_schema(*, server_url: str = "") -> dict[str, Any]:
    """Generate the OpenAPI 3.1.0 schema dict without requiring ``chdb``."""
    servers: list[dict[str, Any]] = []
    if server_url.strip():
        servers.append({"url": server_url.strip().rstrip("/"), "description": "Production"})
    servers.extend(DEFAULT_SERVERS)

    # Handlers are never invoked during schema extraction, so None suffices.
    rest_routes = create_rest_routes(None)  # type: ignore[arg-type]
    return build_openapi_schema(
        rest_routes,
        title=API_TITLE,
        version=API_VERSION,
        description=API_DESCRIPTION,
        extra_markdown=describe_mcp_tools(),
        servers=servers,
    )


def build_site(out_dir: Path, *, server_url: str = "", spec_only: bool = False) -> dict[str, Any]:
    """Write ``chdb-brain.openapi.json`` (or a standalone Scalar bundle) to ``out_dir``."""
    schema = build_schema(server_url=server_url)
    out_dir.mkdir(parents=True, exist_ok=True)
    spec_text = json.dumps(schema, indent=2, ensure_ascii=False) + "\n"

    if spec_only:
        (out_dir / "chdb-brain.openapi.json").write_text(spec_text, encoding="utf-8")
        return schema

    html = render_scalar_html(title=API_TITLE, openapi_url="./openapi.json")
    (out_dir / "openapi.json").write_text(spec_text, encoding="utf-8")
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    (out_dir / "404.html").write_text(html, encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    (out_dir / "_headers").write_text(_CLOUDFLARE_HEADERS, encoding="utf-8")
    return schema


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Export chDB Brain OpenAPI 3.1 spec (and optional standalone Scalar site)."
    )
    parser.add_argument(
        "--out",
        default=str(SERVICE_ROOT.parent / "docs-portal" / "public" / "specs"),
        help="Output directory (default: ../docs-portal/public/specs).",
    )
    parser.add_argument(
        "--server-url",
        default="",
        help="Optional production server URL prepended to openapi.json servers.",
    )
    parser.add_argument(
        "--spec-only",
        action="store_true",
        help="Write only chdb-brain.openapi.json (used by unified docs-portal).",
    )
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    schema = build_site(out_dir, server_url=args.server_url, spec_only=args.spec_only)
    mode = "spec" if args.spec_only else "standalone Scalar site"
    print(
        f"Built chDB Brain {mode} at {out_dir} "
        f"(openapi={schema['openapi']}, paths={len(schema['paths'])}, "
        f"schemas={len(schema['components']['schemas'])})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
