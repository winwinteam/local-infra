#!/usr/bin/env python3
"""Build the unified local-infra documentation portal (Scalar + service guides).

Discovers Markdown documentation from ``docs/*.md`` and ``<service>/docs/*.md``,
exports ``chdb_brain``'s OpenAPI 3.1.0 spec (without requiring ``chdb``), and
collects any static ``<service>/docs/openapi.{json,yaml,yml}`` specs into one
multi-spec Scalar API Reference site compatible with both GitHub Pages subpaths
and Cloudflare Workers Static Assets root domains.

Dependencies: ``pydantic``, ``starlette``, ``markdown``.
"""

from __future__ import annotations

import argparse
import html
import importlib.util
import json
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import markdown

PORTAL_ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = PORTAL_ROOT.parent

_EXCLUDED_TOP_DIRS = {"docs-portal", "docs", "scripts", "node_modules"}
_MERMAID_FENCE_RE = re.compile(r"```mermaid[^\n]*\n(.*?)```", re.DOTALL)
_H1_RE = re.compile(r"^#\s+(.+?)\s*$", re.MULTILINE)

_CLOUDFLARE_HEADERS = """/*
  X-Content-Type-Options: nosniff
  Referrer-Policy: strict-origin-when-cross-origin
  X-Frame-Options: SAMEORIGIN

/specs/*
  Cache-Control: public, max-age=300
  Access-Control-Allow-Origin: *
"""

_BASE_CSS = """
:root {
  color-scheme: dark;
  --bg: #0f1117;
  --surface: #171a23;
  --border: #282d3d;
  --text: #e6e8ef;
  --muted: #9aa3b5;
  --accent: #6ea8fe;
  --code-bg: #1e2230;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.65;
}
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 1rem;
  padding: 0.75rem 1.5rem;
  border-bottom: 1px solid var(--border);
  background: var(--surface);
  font-size: 0.92rem;
}
.topbar-brand { font-weight: 600; color: var(--text); }
.topbar-nav { display: flex; gap: 1.25rem; }
.container { max-width: 980px; margin: 0 auto; padding: 2.25rem 1.5rem 4rem; }
h1, h2, h3 { line-height: 1.3; margin-top: 1.8rem; }
h1 { margin-top: 0.25rem; font-size: 2rem; }
.subtitle { color: var(--muted); margin-top: 0.25rem; margin-bottom: 2rem; }
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
  gap: 1rem;
  margin-top: 1rem;
}
.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 1.2rem 1.3rem;
}
.card h3 { margin: 0 0 0.5rem; font-size: 1.08rem; }
.card p { margin: 0 0 0.75rem; color: var(--muted); font-size: 0.92rem; }
.card ul { margin: 0; padding-left: 1.15rem; }
.card li { margin: 0.3rem 0; }
.badge {
  display: inline-block;
  padding: 0.12rem 0.5rem;
  border-radius: 999px;
  font-size: 0.75rem;
  border: 1px solid var(--border);
  color: var(--muted);
  margin-left: 0.35rem;
}
article pre {
  background: var(--code-bg);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 1rem;
  overflow-x: auto;
}
article code {
  background: var(--code-bg);
  padding: 0.12rem 0.35rem;
  border-radius: 4px;
  font-size: 0.9em;
}
article pre code { background: transparent; padding: 0; }
article pre.mermaid {
  background: #ffffff;
  color: #111;
  border-radius: 8px;
  padding: 1rem;
  text-align: center;
}
article table {
  border-collapse: collapse;
  width: 100%;
  margin: 1rem 0;
  font-size: 0.93rem;
}
article th, article td {
  border: 1px solid var(--border);
  padding: 0.5rem 0.75rem;
  text-align: left;
  vertical-align: top;
}
article th { background: var(--surface); }
article blockquote {
  margin: 1rem 0;
  padding: 0.5rem 1rem;
  border-left: 3px solid var(--accent);
  background: var(--surface);
  color: var(--muted);
}
"""

_MERMAID_SCRIPT = """<script type="module">
  import mermaid from "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs";
  mermaid.initialize({ startOnLoad: true, theme: "default" });
</script>
"""


@dataclass(frozen=True)
class GuideEntry:
    group: str
    title: str
    href: str


@dataclass(frozen=True)
class ApiSource:
    title: str
    slug: str
    url: str


def _pretty_title(name: str) -> str:
    return name.replace("_", " ").replace("-", " ").strip().title()


def _extract_title(md_text: str, fallback: str) -> str:
    match = _H1_RE.search(md_text)
    if match:
        return re.sub(r"`([^`]*)`", r"\1", match.group(1)).strip()
    return _pretty_title(fallback)


def _render_markdown(md_text: str) -> tuple[str, bool]:
    mermaid_blocks: list[str] = []

    def _stash_mermaid(match: re.Match[str]) -> str:
        idx = len(mermaid_blocks)
        mermaid_blocks.append(match.group(1).strip())
        return f"\n\nMERMAID_PLACEHOLDER_{idx}\n\n"

    stashed = _MERMAID_FENCE_RE.sub(_stash_mermaid, md_text)
    rendered = markdown.markdown(
        stashed,
        extensions=["fenced_code", "tables", "toc"],
    )
    for idx, block in enumerate(mermaid_blocks):
        placeholder = f"<p>MERMAID_PLACEHOLDER_{idx}</p>"
        rendered = rendered.replace(
            placeholder,
            f'<pre class="mermaid">{html.escape(block)}</pre>',
        )
    return rendered, bool(mermaid_blocks)


def _load_chdb_brain_schema() -> dict[str, Any]:
    exporter_path = REPO_ROOT / "chdb_brain" / "scripts" / "build_scalar_docs.py"
    spec = importlib.util.spec_from_file_location("chdb_brain_scalar_exporter", exporter_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load exporter from {exporter_path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.build_schema()


def _collect_api_specs(specs_dir: Path) -> list[ApiSource]:
    specs_dir.mkdir(parents=True, exist_ok=True)
    sources: list[ApiSource] = []

    chdb_schema = _load_chdb_brain_schema()
    (specs_dir / "chdb-brain.openapi.json").write_text(
        json.dumps(chdb_schema, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    sources.append(
        ApiSource(
            title="chDB Brain",
            slug="chdb-brain",
            url="../specs/chdb-brain.openapi.json",
        )
    )

    for entry in sorted(REPO_ROOT.iterdir()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in _EXCLUDED_TOP_DIRS:
            continue
        docs_dir = entry / "docs"
        if not docs_dir.is_dir():
            continue
        for candidate in ("openapi.json", "openapi.yaml", "openapi.yml"):
            spec_file = docs_dir / candidate
            if spec_file.is_file():
                dest_name = f"{entry.name}.{candidate}"
                shutil.copy2(spec_file, specs_dir / dest_name)
                sources.append(
                    ApiSource(
                        title=_pretty_title(entry.name),
                        slug=entry.name.replace("_", "-").lower(),
                        url=f"../specs/{dest_name}",
                    )
                )
                break
    return sources


def _page_shell(
    *,
    title: str,
    body_html: str,
    home_href: str,
    api_href: str,
    extra_scripts: str = "",
) -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{html.escape(title)} — local-infra docs</title>
  <style>{_BASE_CSS}</style>
</head>
<body>
  <header class="topbar">
    <a class="topbar-brand" href="{home_href}">local-infra docs</a>
    <nav class="topbar-nav">
      <a href="{home_href}">Guides</a>
      <a href="{api_href}">API Reference (Scalar)</a>
    </nav>
  </header>
  <main class="container">
    {body_html}
  </main>
  {extra_scripts}
</body>
</html>
"""


def _render_scalar_portal_page(sources: list[ApiSource]) -> str:
    sources_json = json.dumps(
        [{"title": s.title, "slug": s.slug, "url": s.url} for s in sources],
        indent=6,
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <title>local-infra — API Reference</title>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <style>
    .portal-bar {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding: 0.45rem 1rem;
      background: #171a23;
      border-bottom: 1px solid #282d3d;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      font-size: 0.85rem;
    }}
    .portal-bar a {{ color: #6ea8fe; text-decoration: none; }}
    .portal-bar a:hover {{ text-decoration: underline; }}
    .portal-bar span {{ color: #9aa3b5; }}
  </style>
</head>
<body>
  <div class="portal-bar">
    <a href="../">&larr; Back to local-infra docs</a>
    <span>Multi-spec API Reference powered by Scalar</span>
  </div>
  <div id="app"></div>
  <script src="https://cdn.jsdelivr.net/npm/@scalar/api-reference"></script>
  <script>
    Scalar.createApiReference('#app', {{
      sources: {sources_json},
      theme: 'default',
      darkMode: true,
      layout: 'modern',
      defaultHttpClient: {{
        targetKey: 'shell',
        clientKey: 'curl'
      }}
    }});
  </script>
</body>
</html>
"""


def _collect_and_render_guides(guides_dir: Path) -> dict[str, list[GuideEntry]]:
    grouped: dict[str, list[GuideEntry]] = {}

    sources: list[tuple[str, Path]] = []
    root_docs = REPO_ROOT / "docs"
    if root_docs.is_dir():
        sources.append(("platform", root_docs))

    for entry in sorted(REPO_ROOT.iterdir()):
        if not entry.is_dir() or entry.name.startswith(".") or entry.name in _EXCLUDED_TOP_DIRS:
            continue
        svc_docs = entry / "docs"
        if svc_docs.is_dir():
            sources.append((entry.name, svc_docs))

    for group, src_dir in sources:
        md_files = sorted(src_dir.glob("*.md"))
        if not md_files:
            continue
        target_dir = guides_dir / group
        target_dir.mkdir(parents=True, exist_ok=True)
        for md_path in md_files:
            raw_md = md_path.read_text(encoding="utf-8")
            title = _extract_title(raw_md, md_path.stem)
            article_html, has_mermaid = _render_markdown(raw_md)
            page_html = _page_shell(
                title=title,
                body_html=f"<article>{article_html}</article>",
                home_href="../../",
                api_href="../../api/",
                extra_scripts=_MERMAID_SCRIPT if has_mermaid else "",
            )
            out_name = f"{md_path.stem}.html"
            (target_dir / out_name).write_text(page_html, encoding="utf-8")
            grouped.setdefault(group, []).append(
                GuideEntry(
                    group=group,
                    title=title,
                    href=f"./guides/{group}/{out_name}",
                )
            )
    return grouped


def _render_landing_page(
    sources: list[ApiSource], grouped_guides: dict[str, list[GuideEntry]]
) -> str:
    spec_items = "".join(
        f'<li><a href="./api/#{html.escape(s.slug)}">{html.escape(s.title)}</a>'
        f'<span class="badge">OpenAPI 3.1</span></li>'
        for s in sources
    )
    service_cards: list[str] = [
        f"""<section class="card">
          <h3>API Reference (Scalar)</h3>
          <p>Interactive multi-spec REST &amp; MCP contract documentation.</p>
          <ul>{spec_items}</ul>
        </section>"""
    ]

    ordered_groups = ["platform"] + sorted(g for g in grouped_guides if g != "platform")
    for group in ordered_groups:
        entries = grouped_guides.get(group)
        if not entries:
            continue
        label = "Platform Runbooks" if group == "platform" else _pretty_title(group)
        desc = (
            "Cross-cutting operations, CI, and isolation guides."
            if group == "platform"
            else f"Service documentation from <code>{html.escape(group)}/docs/</code>."
        )
        items_html = "".join(
            f'<li><a href="{html.escape(e.href)}">{html.escape(e.title)}</a></li>' for e in entries
        )
        service_cards.append(
            f"""<section class="card">
              <h3>{html.escape(label)}</h3>
              <p>{desc}</p>
              <ul>{items_html}</ul>
            </section>"""
        )

    body_html = f"""
    <h1>local-infra documentation</h1>
    <p class="subtitle">
      Unified monorepo docs portal aggregating service guides (<code>&lt;service&gt;/docs/</code>)
      and multi-spec OpenAPI references via <strong>Scalar</strong>.
    </p>
    <div class="grid">
      {"".join(service_cards)}
    </div>
    """
    return _page_shell(
        title="Home",
        body_html=body_html,
        home_href="./",
        api_href="./api/",
    )


def build_portal(out_dir: Path) -> tuple[list[ApiSource], dict[str, list[GuideEntry]]]:
    """Assemble the complete static portal inside ``out_dir``."""
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    sources = _collect_api_specs(out_dir / "specs")
    api_dir = out_dir / "api"
    api_dir.mkdir(parents=True, exist_ok=True)
    (api_dir / "index.html").write_text(_render_scalar_portal_page(sources), encoding="utf-8")

    grouped_guides = _collect_and_render_guides(out_dir / "guides")
    (out_dir / "index.html").write_text(
        _render_landing_page(sources, grouped_guides), encoding="utf-8"
    )
    (out_dir / "404.html").write_text(
        """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Not Found — local-infra docs</title>
  <style>body{font-family:system-ui,sans-serif;background:#0f1117;color:#e6e8ef;padding:3rem;line-height:1.6}a{color:#6ea8fe}</style>
</head>
<body>
  <h1>Page not found</h1>
  <p>
    Return to the <a href="javascript:history.back()">previous page</a> or visit the portal root.
  </p>
</body>
</html>
""",
        encoding="utf-8",
    )
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    (out_dir / "_headers").write_text(_CLOUDFLARE_HEADERS, encoding="utf-8")
    return sources, grouped_guides


def main() -> int:
    parser = argparse.ArgumentParser(description="Build unified local-infra docs portal.")
    parser.add_argument(
        "--out",
        default=str(PORTAL_ROOT / "public"),
        help="Output directory (default: docs-portal/public).",
    )
    args = parser.parse_args()

    out_dir = Path(args.out).resolve()
    sources, grouped = build_portal(out_dir)
    total_guides = sum(len(v) for v in grouped.values())
    print(
        f"Built local-infra docs portal at {out_dir} "
        f"(api_specs={len(sources)}, guide_groups={len(grouped)}, guides={total_guides})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
