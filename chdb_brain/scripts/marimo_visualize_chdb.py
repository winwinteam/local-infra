# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "altair>=5.0.0",
#     "marimo>=0.10.0",
#     "pandas>=2.0.0",
# ]
# ///
"""Interactive marimo notebook for exploring and visualizing chdb_brain data.

Usage:
    # Live MCP mode (recommended while chdb_brain container is running):
    uv run --with marimo,pandas,altair marimo edit chdb_brain/scripts/mariomo_visualize_chdb.py

    # Or with marimo sandbox mode:
    uvx marimo edit --sandbox chdb_brain/scripts/mariomo_visualize_chdb.py
"""

import marimo

__generated_with = "0.26.1"
app = marimo.App(width="full", app_title="chDB Brain Explorer")


@app.cell
def _():
    import base64
    import json
    import os
    import shlex
    import subprocess
    import time
    import urllib.parse
    import urllib.request
    from pathlib import Path
    from typing import Any

    import altair as alt
    import marimo as mo
    import pandas as pd

    return Any, Path, alt, base64, json, mo, os, pd, shlex, subprocess, time, urllib


@app.cell
def _(mo):
    mo.outline()


@app.cell
def _():
    from datetime import datetime

    datetime.now()
    return (datetime,)


@app.cell
def _(mo):
    mo.md("""
    # chDB Brain Explorer

    Interactive exploration of the `brain` database (`memories` and `transcripts`).

    - **Live MCP mode** (default): Queries the running `chdb_brain` server via
      `brain_query` / `brain_search` (`http://127.0.0.1:8765/mcp`). Safe to use while
      the container is up.
    - **Direct chDB mode**: Opens `chdb_brain/data` directly with `chdb.session.Session`
      (using chDB ClickHouse SQL). **Stop the `chdb_brain` container first** to avoid
      single-writer lock/corruption issues.

    ## Table of Contents
    - **0. Connection & Data Source** (`0.1 Mode & MCP URL`, `0.2 Selected Data Directory`)
    - **1. Database Overview** (`Tables & brain_stats`)
    - **2. Memories Explorer (`brain.memories` — Consolidated Semantic Memory)**
      (`2.1 Filters & Category Chart`, `2.2 Filtered Memories Table`)
    - **3. Transcripts Explorer (`brain.transcripts FINAL` — Append-Only Episodic Log)**
      (`3.1 Role Breakdown & Event Time Range`, `3.2 Recent Conversations`)
    - **4. `brain_search` Explorer** (`4.1 Search Form`, `4.2 Search Results`)
    - **5. `brain_query` (Read-Only chDB SQL)**
      (`5.1 SQL Presets`, `5.2 SQL Editor`, `5.3 Query Results`)
    - **6. KEDA `agy --prompt` A/B Experiment (With vs. Without `chdb_brain`)**
      - `6.1 KEDA Corpus in chDB`
      - `6.2 MCP Status & Toggle (chdb-brain)`
      - `6.3 Shared Configuration`
      - `6.4 Step 1: Arm A (Without chdb_brain)`
      - `6.5 Step 2: Arm B (With chdb_brain)`
      - `6.6 Side-by-Side Comparison (Arm A vs. Arm B)`
    """)


@app.cell
def _(Path, mo):

    mode_select = mo.ui.dropdown(
        options={
            "Live MCP Server (recommended)": "mcp",
            "Direct chDB Data Dir (container stopped)": "direct",
        },
        value="Live MCP Server (recommended)",
        label="Connection Mode",
    )
    mcp_url_input = mo.ui.text(
        value="http://127.0.0.1:8765",
        label="MCP Base URL",
        full_width=False,
    )

    workspace_data_dir = Path("/var/home/vin/workspace/chdb_brain/data")
    default_data_dir = (
        str(workspace_data_dir)
        if workspace_data_dir.is_dir()
        else str(Path(__file__).resolve().parent.parent / "data")
    )

    data_dir_browser = mo.ui.file_browser(
        initial_path=default_data_dir,
        selection_mode="directory",
        multiple=False,
        restrict_navigation=True,
        label="Browse chDB Data Directory",
    )

    mo.vstack(
        [
            mo.md("## 0. Connection & Data Source\n### 0.1 Connection Mode & Data Directory"),
            mode_select,
            mcp_url_input,
            data_dir_browser,
        ]
    )
    return data_dir_browser, default_data_dir, mcp_url_input, mode_select


@app.cell
def _(data_dir_browser, default_data_dir, mo):
    selected_data_dir = (
        str(data_dir_browser.path(index=0)) if data_dir_browser.value else default_data_dir
    )
    data_dir_input = mo.ui.text(
        value=selected_data_dir,
        label="Selected chDB Data Directory (read-only)",
        disabled=True,
        full_width=True,
    )
    mo.vstack([mo.md("### 0.2 Selected chDB Data Directory"), data_dir_input])
    return (data_dir_input,)


@app.cell
def _(Any, Path, data_dir_input, json, mcp_url_input, mode_select, pd, urllib):
    def _call_mcp_tool(
        base_url: str, tool: str, arguments: dict[str, Any], timeout: float = 30.0
    ) -> str:
        body = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": tool, "arguments": arguments},
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            f"{base_url.rstrip('/')}/mcp",
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = resp.read().decode("utf-8")

        messages = [line[6:] for line in payload.splitlines() if line.startswith("data: ")] or [
            payload
        ]
        for raw in messages:
            msg = json.loads(raw)
            if "error" in msg:
                raise RuntimeError(json.dumps(msg["error"]))
            result = msg.get("result", {})
            text = "\n".join(c.get("text", "") for c in result.get("content", []))
            if result.get("isError"):
                raise RuntimeError(text)
            return text
        raise RuntimeError("Empty MCP response")

    def _sql_quote(value: str) -> str:
        escaped = value.replace("\\", "\\\\").replace("'", "\\'")
        return f"'{escaped}'"

    def _get_direct_session():
        import chdb.session as chs  # optional dependency for direct mode

        raw_path = Path(data_dir_input.value).expanduser()
        # Support both parent path (e.g. /var/home/vin/workspace/chdb_brain) and .../data
        if not (raw_path / "metadata").is_dir() and (raw_path / "data" / "metadata").is_dir():
            resolved_path = raw_path / "data"
        else:
            resolved_path = raw_path
        return chs.Session(str(resolved_path))

    def run_brain_query(sql: str, output_format: str = "JSONEachRow") -> str:
        """Execute read-only ClickHouse SQL via brain_query (MCP) or chdb.session (direct)."""
        if mode_select.value == "mcp":
            return _call_mcp_tool(
                mcp_url_input.value,
                "brain_query",
                {"sql": sql, "output_format": output_format},
            )
        session = _get_direct_session()
        return str(session.query(sql, output_format))

    def run_sql(sql: str) -> pd.DataFrame:
        """Execute read-only ClickHouse SQL and return results as a DataFrame."""
        raw = run_brain_query(sql, output_format="JSONEachRow")
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        return pd.DataFrame(rows)

    def run_brain_search(
        query: str,
        source: str = "",
        agent: str = "",
        workspace: str = "",
        category: str = "",
        include_transcripts: bool = True,
        limit: int = 20,
    ) -> dict[str, pd.DataFrame]:
        """Run brain_search via MCP tool or equivalent chDB ClickHouse SQL in direct mode."""
        limit = max(1, min(int(limit), 200))
        if mode_select.value == "mcp":
            raw = _call_mcp_tool(
                mcp_url_input.value,
                "brain_search",
                {
                    "query": query,
                    "source": source,
                    "agent": agent,
                    "workspace": workspace,
                    "category": category,
                    "include_transcripts": include_transcripts,
                    "limit": limit,
                },
            )
            payload = json.loads(raw)
            out: dict[str, pd.DataFrame] = {"memories": pd.DataFrame(payload.get("memories", []))}
            if include_transcripts:
                out["transcripts"] = pd.DataFrame(payload.get("transcripts", []))
            return out

        q_lit = _sql_quote(query)
        mem_filters = [
            f"(positionCaseInsensitive(content, {q_lit}) > 0 "
            f"OR positionCaseInsensitive(title, {q_lit}) > 0 "
            f"OR has(tags, {q_lit}))"
        ]
        if source:
            mem_filters.append(f"source = {_sql_quote(source)}")
        if agent:
            mem_filters.append(f"agent = {_sql_quote(agent)}")
        if workspace:
            mem_filters.append(f"positionCaseInsensitive(workspace, {_sql_quote(workspace)}) > 0")
        if category:
            mem_filters.append(f"category = {_sql_quote(category)}")

        mem_sql = (
            "SELECT id, source, agent, workspace, category, tags, title, content, created_at "
            "FROM brain.memories "
            f"WHERE {' AND '.join(mem_filters)} "
            "ORDER BY created_at DESC "
            f"LIMIT {limit}"
        )
        out = {"memories": run_sql(mem_sql)}

        if include_transcripts:
            tx_filters = [f"positionCaseInsensitive(content, {q_lit}) > 0"]
            if source:
                tx_filters.append(f"source = {_sql_quote(source)}")
            if agent:
                tx_filters.append(f"agent = {_sql_quote(agent)}")
            if workspace:
                tx_filters.append(
                    f"positionCaseInsensitive(workspace, {_sql_quote(workspace)}) > 0"
                )

            tx_sql = (
                "SELECT source, agent, conversation_id, entry_id, role, workspace, "
                "substring(content, 1, 1000) AS content, timestamp "
                "FROM brain.transcripts FINAL "
                f"WHERE {' AND '.join(tx_filters)} "
                "ORDER BY ingested_at DESC "
                f"LIMIT {limit}"
            )
            out["transcripts"] = run_sql(tx_sql)

        return out

    def fetch_stats() -> dict[str, Any] | None:
        if mode_select.value != "mcp":
            return None
        return json.loads(_call_mcp_tool(mcp_url_input.value, "brain_stats", {}))

    return fetch_stats, run_brain_query, run_brain_search, run_sql


@app.cell
def _(fetch_stats, mo, pd, run_sql):
    try:
        tables_df = run_sql("SHOW TABLES FROM brain")
        table_sizes = []
        if not tables_df.empty:
            name_col = tables_df.columns[0]
            for table_name in tables_df[name_col].tolist():
                cols_df = run_sql(f"DESCRIBE TABLE brain.`{table_name}`")
                cnt_df = run_sql(f"SELECT count() AS cnt FROM brain.`{table_name}`")
                num_rows = int(cnt_df["cnt"].iloc[0]) if not cnt_df.empty else 0
                num_cols = len(cols_df)
                table_sizes.append(
                    {
                        "table": f"brain.{table_name}",
                        "rows": num_rows,
                        "columns": num_cols,
                        "size": f"{num_rows} rows x {num_cols} cols",
                    }
                )
        table_sizes_df = pd.DataFrame(table_sizes)
        stats_info = fetch_stats()
        overview_items = [
            mo.md("## 1. Database Overview"),
            mo.ui.table(table_sizes_df, label="Tables & Sizes in `brain`"),
        ]
        if stats_info is not None:
            overview_items.append(mo.json(stats_info, label="brain_stats"))
        overview_view = mo.vstack(overview_items)
    except Exception as exc:
        table_sizes_df = None
        overview_view = mo.vstack(
            [
                mo.md("## 1. Database Overview"),
                mo.callout(mo.md(f"**Connection error:** `{exc}`"), kind="danger"),
            ]
        )

    overview_view  # noqa: B018


@app.cell
def _(mo, run_sql):
    memories_sql = """
    SELECT
        id,
        source,
        agent,
        workspace,
        category,
        tags,
        title,
        content,
        created_at
    FROM brain.memories
    ORDER BY created_at DESC
    LIMIT 500
    """
    try:
        memories_df = run_sql(memories_sql)
    except Exception as exc:
        memories_df = None
        memories_err = str(exc)
    else:
        memories_err = None

    _memories_intro = mo.md(
        """
        ## 2. Memories Explorer (`brain.memories` — Consolidated Semantic Memory)

        Stores compact, curated, high-signal facts, decisions, bug fixes, and conventions.
        `brain_search` searches `brain.memories` **first** (low token cost, high signal)
        before falling back to raw transcripts when `include_transcripts=True`.

        How `brain.memories` is populated (dual-layer pattern):
        1. **Inline during agent turns:** the agent calls MCP `brain_remember` when it
           finalizes a durable decision, fix, or convention (guided by
           `chdb-brain-recall/SKILL.md`).
        2. **Post-session atomic consolidation ("sleep-time" pipeline):** an async LLM
           pass reads newly synced `conversation_id`s from `brain.transcripts FINAL`
           (`USER_INPUT` + `PLANNER_RESPONSE`) and extracts **structured atomic facts**
           (`title`, `category`, `tags`, `workspace`, `content`) via `POST /api/memories`
           — avoiding lossy rolling prose summaries.
        3. **Direct API / manual curation:** `POST /api/memories` REST endpoint.
        """
    )
    memories_status = (
        mo.vstack(
            [
                _memories_intro,
                mo.callout(
                    mo.md(f"**Failed to load `brain.memories`:** `{memories_err}`"), kind="danger"
                ),
            ]
        )
        if memories_err
        else _memories_intro
    )
    memories_status  # noqa: B018
    return (memories_df,)


@app.cell
def _(alt, memories_df, mo):
    if memories_df is None or memories_df.empty:
        source_filter = None
        agent_filter = None
        category_filter = None
        keyword_filter = None
        memories_controls_view = mo.vstack(
            [
                mo.md("### 2.1 Filters & Category Chart"),
                mo.callout(mo.md("No rows found in `brain.memories`."), kind="info"),
            ]
        )
    else:
        sources = ["(all)"] + sorted(memories_df["source"].dropna().unique().tolist())
        agents = ["(all)"] + sorted(memories_df["agent"].dropna().unique().tolist())
        categories = ["(all)"] + sorted(memories_df["category"].dropna().unique().tolist())

        source_filter = mo.ui.dropdown(options=sources, value="(all)", label="Source")
        agent_filter = mo.ui.dropdown(options=agents, value="(all)", label="Agent")
        category_filter = mo.ui.dropdown(options=categories, value="(all)", label="Category")
        keyword_filter = mo.ui.text(value="", label="Search title/content")

        controls_row = mo.hstack([source_filter, agent_filter, category_filter, keyword_filter])
        chart = (
            alt.Chart(memories_df)
            .mark_bar()
            .encode(
                x=alt.X("count():Q", title="Count"),
                y=alt.Y("category:N", sort="-x", title="Category"),
                color="source:N",
                tooltip=["source", "agent", "category", "count()"],
            )
            .properties(title="Memories by Category and Source", height=220)
        )
        memories_controls_view = mo.vstack(
            [
                mo.md("### 2.1 Filters & Category Chart"),
                controls_row,
                mo.ui.altair_chart(chart),
            ]
        )

    memories_controls_view  # noqa: B018
    return agent_filter, category_filter, keyword_filter, source_filter


@app.cell
def _(
    agent_filter,
    category_filter,
    keyword_filter,
    memories_df,
    mo,
    source_filter,
):
    if memories_df is not None and not memories_df.empty:
        filtered_df = memories_df.copy()
        if source_filter.value != "(all)":
            filtered_df = filtered_df[filtered_df["source"] == source_filter.value]
        if agent_filter.value != "(all)":
            filtered_df = filtered_df[filtered_df["agent"] == agent_filter.value]
        if category_filter.value != "(all)":
            filtered_df = filtered_df[filtered_df["category"] == category_filter.value]
        if keyword_filter.value.strip():
            kw = keyword_filter.value.strip().lower()
            mask = filtered_df["title"].fillna("").str.lower().str.contains(
                kw, regex=False
            ) | filtered_df["content"].fillna("").str.lower().str.contains(kw, regex=False)
            filtered_df = filtered_df[mask]

        filtered_table = mo.vstack(
            [
                mo.md("### 2.2 Filtered Memories Table"),
                mo.ui.table(filtered_df, label=f"Memories ({len(filtered_df)} rows)"),
            ]
        )
    else:
        filtered_df = None
        filtered_table = mo.md("### 2.2 Filtered Memories Table")

    filtered_table  # noqa: B018


@app.cell
def _(alt, mo, run_sql):
    _tx_intro = mo.md(
        """
        ## 3. Transcripts Explorer (`brain.transcripts FINAL` — Append-Only Episodic Log)

        Immutable raw session history mirrored from `~/.gemini/antigravity-cli` via
        `scripts/sync_gemini.py` (`POST /api/ingest/transcripts`), deduplicated with
        `ReplacingMergeTree(ingested_at)` (`FINAL`). Queried on demand
        (`include_transcripts=True`) and serves as the raw episodic source for
        consolidating atomic facts into `brain.memories`.

        ### 3.1 Role Breakdown & Event Time Range
        """
    )
    _tx_summary_sql = """
    WITH coalesce(
        parseDateTime64BestEffortOrNull(timestamp),
        if(match(timestamp, '^[0-9]{13}$'), fromUnixTimestamp64Milli(toInt64(timestamp)), NULL),
        ingested_at
    ) AS event_ts
    SELECT
        source,
        agent,
        role,
        count() AS message_count,
        uniqExact(conversation_id) AS conversations,
        min(event_ts) AS first_event_at,
        max(event_ts) AS last_event_at
    FROM brain.transcripts FINAL
    GROUP BY source, agent, role
    ORDER BY message_count DESC
    """
    try:
        _tx_summary_df = run_sql(_tx_summary_sql)
        if _tx_summary_df.empty:
            _tx_summary_view = mo.vstack(
                [
                    _tx_intro,
                    mo.callout(mo.md("No rows found in `brain.transcripts`."), kind="info"),
                ]
            )
        else:
            _role_chart = (
                alt.Chart(_tx_summary_df)
                .mark_bar()
                .encode(
                    x=alt.X("message_count:Q", title="Messages"),
                    y=alt.Y("role:N", sort="-x", title="Role"),
                    color="agent:N",
                    tooltip=["source", "agent", "role", "message_count", "conversations"],
                )
                .properties(title="Transcript Entries by Role", height=220)
            )
            _tx_summary_view = mo.vstack(
                [
                    _tx_intro,
                    mo.ui.altair_chart(_role_chart),
                    mo.ui.table(
                        _tx_summary_df,
                        label="Transcript Counts & Event Time Range by (source, agent, role)",
                    ),
                ]
            )
    except Exception as exc:
        _tx_summary_view = mo.vstack(
            [
                _tx_intro,
                mo.callout(
                    mo.md(f"**Failed to load `brain.transcripts`:** `{exc}`"), kind="danger"
                ),
            ]
        )

    _tx_summary_view  # noqa: B018


@app.cell
def _(mo, run_sql):
    _recent_conv_header = mo.md("### 3.2 Recent Conversations (`brain.transcripts FINAL`)")
    _recent_conv_sql = """
    WITH coalesce(
        parseDateTime64BestEffortOrNull(timestamp),
        if(match(timestamp, '^[0-9]{13}$'), fromUnixTimestamp64Milli(toInt64(timestamp)), NULL),
        ingested_at
    ) AS event_ts
    SELECT
        source,
        agent,
        conversation_id,
        count() AS total_entries,
        countIf(role = 'PLANNER_RESPONSE') AS responses,
        countIf(role IN ('USER_INPUT', 'user')) AS prompts,
        min(event_ts) AS started_at,
        max(event_ts) AS last_event_at,
        substring(
            argMinIf(content, event_ts, role IN ('USER_INPUT', 'user')),
            1,
            160
        ) AS first_prompt_preview
    FROM brain.transcripts FINAL
    WHERE conversation_id != 'history'
    GROUP BY source, agent, conversation_id
    ORDER BY last_event_at DESC
    LIMIT 30
    """
    try:
        _recent_conv_df = run_sql(_recent_conv_sql)
        if _recent_conv_df.empty:
            _recent_conv_view = mo.vstack(
                [
                    _recent_conv_header,
                    mo.callout(
                        mo.md("No conversation rows found in `brain.transcripts`."), kind="info"
                    ),
                ]
            )
        else:
            _recent_conv_view = mo.vstack(
                [
                    _recent_conv_header,
                    mo.ui.table(
                        _recent_conv_df,
                        label=f"Recent Conversations ({len(_recent_conv_df)} shown)",
                    ),
                ]
            )
    except Exception as exc:
        _recent_conv_view = mo.vstack(
            [
                _recent_conv_header,
                mo.callout(
                    mo.md(f"**Failed to load recent conversations:** `{exc}`"), kind="danger"
                ),
            ]
        )

    _recent_conv_view  # noqa: B018


@app.cell
def _(mo):
    search_form = (
        mo.md(
            """
            {query}

            {source} {agent} {workspace} {category} {limit}

            {include_transcripts}
            """
        )
        .batch(
            query=mo.ui.text(
                value="",
                label="Search query (matches content / title / tags)",
                full_width=True,
            ),
            source=mo.ui.text(value="", label="source (optional)"),
            agent=mo.ui.text(value="", label="agent (optional)"),
            workspace=mo.ui.text(value="", label="workspace (optional)"),
            category=mo.ui.text(value="", label="category (memories only, optional)"),
            limit=mo.ui.number(value=20, start=1, stop=200, step=1, label="limit"),
            include_transcripts=mo.ui.checkbox(
                value=True,
                label="include_transcripts (search brain.transcripts FINAL too)",
            ),
        )
        .form(submit_button_label="Run brain_search")
    )

    mo.vstack(
        [
            mo.md(
                "## 4. `brain_search` Explorer (`brain.memories` & `brain.transcripts FINAL`)\n"
                "### 4.1 Search Form"
            ),
            search_form,
        ]
    )
    return (search_form,)


@app.cell
def _(mo, run_brain_search, search_form):
    mo.stop(
        search_form.value is None,
        mo.md("### 4.2 Search Results\n\n_Enter a query and click **Run brain_search**._"),
    )

    _vals = search_form.value
    _q = (_vals.get("query") or "").strip()
    if not _q:
        search_out = mo.callout(mo.md("Please enter a non-empty search query."), kind="warn")
    else:
        try:
            search_results = run_brain_search(
                query=_q,
                source=(_vals.get("source") or "").strip(),
                agent=(_vals.get("agent") or "").strip(),
                workspace=(_vals.get("workspace") or "").strip(),
                category=(_vals.get("category") or "").strip(),
                include_transcripts=bool(_vals.get("include_transcripts", True)),
                limit=int(_vals.get("limit") or 20),
            )
            mem_res = search_results["memories"]
            views = [
                mo.ui.table(mem_res, label=f"brain.memories matches ({len(mem_res)} rows)")
                if not mem_res.empty
                else mo.callout(mo.md("`brain.memories` returned 0 matches."), kind="info")
            ]
            if "transcripts" in search_results:
                tx_res = search_results["transcripts"]
                views.append(
                    mo.ui.table(
                        tx_res, label=f"brain.transcripts FINAL matches ({len(tx_res)} rows)"
                    )
                    if not tx_res.empty
                    else mo.callout(
                        mo.md("`brain.transcripts FINAL` returned 0 matches."), kind="info"
                    )
                )
            search_out = mo.vstack(views)
        except Exception as exc:
            search_out = mo.callout(mo.md(f"**`brain_search` error:** `{exc}`"), kind="danger")

    mo.vstack([mo.md("### 4.2 Search Results"), search_out])


@app.cell
def _(mo):
    query_presets = {
        "Recent transcripts (brain.transcripts FINAL)": (
            "SELECT source, agent, conversation_id, role, workspace, "
            "substring(content, 1, 200) AS content_preview, timestamp\n"
            "FROM brain.transcripts FINAL\n"
            "ORDER BY ingested_at DESC\n"
            "LIMIT 25"
        ),
        "Recent memories (brain.memories)": (
            "SELECT id, source, agent, workspace, category, tags, title, content, created_at\n"
            "FROM brain.memories\n"
            "ORDER BY created_at DESC\n"
            "LIMIT 25"
        ),
        "Tables in brain": "SHOW TABLES FROM brain",
        "Describe brain.memories": "DESCRIBE TABLE brain.memories",
        "Describe brain.transcripts": "DESCRIBE TABLE brain.transcripts",
    }
    query_preset_select = mo.ui.dropdown(
        options=query_presets,
        value="Recent transcripts (brain.transcripts FINAL)",
        label="SQL Preset",
    )
    output_format_select = mo.ui.dropdown(
        options=["JSONEachRow", "TabSeparatedWithNames", "PrettyCompact"],
        value="JSONEachRow",
        label="output_format",
    )
    mo.vstack(
        [
            mo.md("## 5. `brain_query` (Read-Only chDB SQL)\n### 5.1 SQL Preset & Output Format"),
            mo.hstack([query_preset_select, output_format_select]),
        ]
    )
    return output_format_select, query_preset_select


@app.cell
def _(mo, query_preset_select):
    sql_form = (
        mo.md("{sql}")
        .batch(
            sql=mo.ui.text_area(
                value=query_preset_select.value,
                label="ClickHouse SQL (SELECT / WITH / SHOW / DESCRIBE / EXPLAIN)",
                full_width=True,
                rows=5,
            )
        )
        .form(submit_button_label="Run brain_query")
    )
    mo.vstack([mo.md("### 5.2 SQL Editor"), sql_form])
    return (sql_form,)


@app.cell
def _(json, mo, output_format_select, pd, run_brain_query, sql_form):
    mo.stop(
        sql_form.value is None,
        mo.md("### 5.3 Query Results\n\n_Click **Run brain_query** to execute the SQL above._"),
    )

    try:
        fmt = output_format_select.value
        raw_result = run_brain_query(sql_form.value["sql"], output_format=fmt)
        if fmt == "JSONEachRow":
            rows = [json.loads(line) for line in raw_result.splitlines() if line.strip()]
            custom_df = pd.DataFrame(rows)
            custom_out = (
                mo.ui.table(custom_df, label=f"Result ({len(custom_df)} rows)")
                if not custom_df.empty
                else mo.callout(mo.md("Query returned 0 rows."), kind="info")
            )
        else:
            custom_out = (
                mo.md(f"```text\n{raw_result}\n```")
                if raw_result.strip()
                else mo.callout(mo.md("Query returned 0 rows."), kind="info")
            )
    except Exception as exc:
        custom_out = mo.callout(mo.md(f"**`brain_query` SQL error:** `{exc}`"), kind="danger")

    mo.vstack([mo.md("### 5.3 Query Results"), custom_out])


@app.cell
def _(mo, run_sql):
    keda_prompt_default = "what is your session id and current datetime in SGT"
    keda_tx_sql = """
    SELECT
        source,
        agent,
        conversation_id,
        entry_id,
        role,
        workspace,
        substring(content, 1, 500) AS content_preview,
        timestamp,
        ingested_at
    FROM brain.transcripts FINAL
    WHERE positionCaseInsensitive(content, 'KEDA') > 0
    ORDER BY ingested_at DESC
    LIMIT 50
    """
    keda_mem_sql = """
    SELECT
        id,
        source,
        agent,
        workspace,
        category,
        tags,
        title,
        substring(content, 1, 500) AS content_preview,
        created_at
    FROM brain.memories
    WHERE positionCaseInsensitive(content, 'KEDA') > 0
       OR positionCaseInsensitive(title, 'KEDA') > 0
       OR has(tags, 'keda')
    ORDER BY created_at DESC
    LIMIT 50
    """
    keda_header = mo.md(
        "## 6. KEDA `agy --print` A/B Experiment (With vs. Without `chdb_brain` + Langfuse)\n"
        "### 6.1 KEDA Corpus in chDB (`brain.transcripts` & `brain.memories`)"
    )
    try:
        keda_tx_df = run_sql(keda_tx_sql)
        keda_mem_df = run_sql(keda_mem_sql)
        keda_views = [
            keda_header,
            mo.md(
                f"Found **{len(keda_tx_df)}** `brain.transcripts` rows and "
                f"**{len(keda_mem_df)}** `brain.memories` rows mentioning `KEDA`."
            ),
        ]
        if not keda_tx_df.empty:
            keda_views.append(
                mo.ui.table(keda_tx_df, label="KEDA records in brain.transcripts FINAL")
            )
        if not keda_mem_df.empty:
            keda_views.append(mo.ui.table(keda_mem_df, label="KEDA records in brain.memories"))
        keda_corpus_view = mo.vstack(keda_views)
    except Exception as exc:
        keda_tx_df = None
        keda_mem_df = None
        keda_corpus_view = mo.vstack(
            [
                keda_header,
                mo.callout(mo.md(f"**Failed to load KEDA records:** `{exc}`"), kind="danger"),
            ]
        )

    keda_corpus_view  # noqa: B018
    return (keda_prompt_default,)


@app.cell
def _(mo):
    get_ab_history, set_ab_history = mo.state([])
    get_mcp_refresh, set_mcp_refresh = mo.state(0)
    return get_ab_history, get_mcp_refresh, set_ab_history, set_mcp_refresh


@app.cell
def _(Path, base64, json, os, shlex, subprocess, time, urllib):
    MCP_CONFIG_PATH = Path.home() / ".gemini" / "config" / "mcp_config.json"

    def get_chdb_mcp_status(server_name: str = "chdb-brain") -> dict[str, object]:
        """Inspect ``chdb-brain`` MCP status in ``mcp_config.json`` and via ``agy mcp list``."""
        config_status = "unknown"
        config_url = ""
        config_raw = ""
        if not MCP_CONFIG_PATH.is_file():
            config_status = "missing_file"
        else:
            try:
                raw_text = MCP_CONFIG_PATH.read_text(encoding="utf-8")
                data = json.loads(raw_text)
                config_raw = json.dumps(data, indent=2)
                entry = (data.get("mcpServers") or {}).get(server_name)
                if entry is None:
                    config_status = "not_configured"
                elif entry.get("disabled") is True:
                    config_status = "disabled"
                    config_url = str(entry.get("url") or entry.get("serverUrl") or "")
                else:
                    config_status = "enabled"
                    config_url = str(entry.get("url") or entry.get("serverUrl") or "")
            except Exception as exc:
                config_status = "error"
                config_raw = f"Error reading {MCP_CONFIG_PATH}: {exc}"

        cli_status = "error"
        cli_returncode: int | str = -1
        cli_stdout = ""
        cli_stderr = ""
        try:
            proc = subprocess.run(
                ["agy", "mcp", "list"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            cli_returncode = proc.returncode
            cli_stdout = proc.stdout.strip()
            cli_stderr = proc.stderr.strip()
            if proc.returncode == 0:
                cli_status = "not_found"
                for line in cli_stdout.splitlines()[1:]:
                    parts = line.split()
                    if parts and parts[0] == server_name:
                        cli_status = parts[2] if len(parts) >= 3 else "unknown"
                        break
        except Exception as exc:
            cli_stderr = str(exc)

        status_mismatch = (
            cli_status in ("enabled", "disabled")
            and config_status in ("enabled", "disabled")
            and cli_status != config_status
        )
        return {
            "server_name": server_name,
            "config_path": str(MCP_CONFIG_PATH),
            "config_status": config_status,
            "config_url": config_url,
            "config_raw": config_raw,
            "cli_status": cli_status,
            "cli_returncode": cli_returncode,
            "cli_stdout": cli_stdout,
            "cli_stderr": cli_stderr,
            "status_mismatch": status_mismatch,
            "checked_at": time.strftime("%H:%M:%S"),
        }

    def set_chdb_mcp_enabled(enabled: bool, server_name: str = "chdb-brain") -> dict[str, object]:
        """Enable or disable the MCP server via ``agy mcp`` and return refreshed status."""
        action = "enable" if enabled else "disable"
        action_returncode: int | str = -1
        action_output = ""
        try:
            proc = subprocess.run(
                ["agy", "mcp", action, server_name],
                capture_output=True,
                text=True,
                timeout=15,
            )
            action_returncode = proc.returncode
            action_output = "\n".join(
                part for part in (proc.stdout.strip(), proc.stderr.strip()) if part
            )
        except Exception as exc:
            action_output = str(exc)

        status = get_chdb_mcp_status(server_name)
        status["action"] = action
        status["action_returncode"] = action_returncode
        status["action_output"] = action_output
        return status

    def build_agy_cmd(prompt: str, output_format: str, model: str, effort: str = "") -> list[str]:
        """Build the exact ``agy --prompt`` CLI argument list."""
        cmd = [
            "agy",
            "--prompt",
            prompt,
            "--output-format",
            output_format,
            "--dangerously-skip-permissions",
        ]
        if model:
            cmd.extend(["--model", model])
        if effort:
            cmd.extend(["--effort", effort])
        return cmd

    def format_shell_cmd(ws: str, mcp_action: str, cmd: list[str]) -> str:
        """Render the complete copy-pasteable shell sequence including the full prompt."""
        lines = [
            f"cd {shlex.quote(ws)}",
            f"agy mcp {mcp_action} chdb-brain && agy mcp list && {shlex.join(cmd)}",
        ]
        if mcp_action == "disable":
            lines.append("# Re-enable afterwards:\n# agy mcp enable chdb-brain && agy mcp list")
        return "\n".join(lines)

    def _load_langfuse_creds(lf_url: str) -> tuple[str, str, str]:
        pub = os.environ.get("LANGFUSE_PUBLIC_KEY_AGY") or os.environ.get("LANGFUSE_PUBLIC_KEY", "")
        sec = os.environ.get("LANGFUSE_SECRET_KEY_AGY") or os.environ.get("LANGFUSE_SECRET_KEY", "")
        proj = os.environ.get("LANGFUSE_PROJECT_ID", "")
        env_path = Path(__file__).resolve().parents[2] / "langfuse" / ".env"
        if (not pub or not sec) and env_path.is_file():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if k in ("LANGFUSE_PUBLIC_KEY_AGY", "LANGFUSE_PUBLIC_KEY") and not pub:
                    pub = v
                elif k in ("LANGFUSE_SECRET_KEY_AGY", "LANGFUSE_SECRET_KEY") and not sec:
                    sec = v
                elif k == "LANGFUSE_PROJECT_ID" and not proj:
                    proj = v
        if pub and sec and not proj:
            try:
                token = base64.b64encode(f"{pub}:{sec}".encode()).decode()
                req = urllib.request.Request(
                    f"{lf_url}/api/public/projects",
                    headers={"Authorization": f"Basic {token}"},
                )
                with urllib.request.urlopen(req, timeout=5) as resp:
                    data = json.loads(resp.read().decode()).get("data", [])
                    if data:
                        proj = data[0].get("id", "")
            except Exception:
                pass
        return pub, sec, proj

    def _is_chdb_mcp_observation(obs: dict[str, object]) -> bool:
        """Return True only for actual MCP tool invocations targeting ``chdb-brain``."""
        name_s = str(obs.get("name") or "")
        if not name_s.startswith("tool:"):
            return False
        if name_s == "tool:call_mcp_tool":
            raw_in = obs.get("input")
            if isinstance(raw_in, str):
                try:
                    payload = json.loads(raw_in)
                except (ValueError, TypeError):
                    return False
            else:
                payload = raw_in
            if isinstance(payload, dict):
                return str(payload.get("ServerName") or payload.get("server_name") or "") == (
                    "chdb-brain"
                )
            return False
        tool_name = name_s.removeprefix("tool:")
        return tool_name.startswith(("brain_", "mcp__chdb-brain__", "chdb-brain:"))

    def _fetch_trace_summary(
        lf_url: str, session_id: str, pub: str, sec: str
    ) -> tuple[str, dict[str, object]]:
        fallback_trace_id = session_id.replace("-", "").lower() if session_id else ""
        empty_summary: dict[str, object] = {
            "obs_count": None,
            "tool_calls": "",
            "chdb_calls": None,
            "chdb_tokens": None,
            "lf_usage": {},
        }
        if not session_id or not pub or not sec:
            return fallback_trace_id, empty_summary
        token = base64.b64encode(f"{pub}:{sec}".encode()).decode()
        trace_id = fallback_trace_id
        for attempt in range(6):
            try:
                q_sess = urllib.parse.quote(session_id, safe="")
                req = urllib.request.Request(
                    f"{lf_url}/api/public/v2/observations"
                    f"?sessionId={q_sess}&fields=core,basic&limit=5",
                    headers={"Authorization": f"Basic {token}"},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    sess_obs = json.loads(resp.read().decode()).get("data", [])
                    if sess_obs and sess_obs[0].get("traceId"):
                        trace_id = str(sess_obs[0]["traceId"])
                        break
            except Exception:
                pass
            if attempt < 5:
                time.sleep(1.5)

        try:
            req = urllib.request.Request(
                f"{lf_url}/api/public/v2/observations"
                f"?traceId={trace_id}&fields=core,basic,usage,io&limit=100",
                headers={"Authorization": f"Basic {token}"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                obs = json.loads(resp.read().decode()).get("data", [])
            tools = [o.get("name", "") for o in obs if str(o.get("name", "")).startswith("tool:")]
            chdb_calls = 0
            chdb_tokens = 0
            lf_in = 0
            lf_out = 0
            lf_total = 0
            lf_cache = 0
            has_lf_usage = False
            for o in obs:
                in_s = json.dumps(o.get("input") or "")
                out_s = json.dumps(o.get("output") or "")
                usage_d = o.get("usageDetails") if isinstance(o.get("usageDetails"), dict) else {}
                if str(o.get("type") or "") == "GENERATION" and usage_d:
                    has_lf_usage = True
                    lf_in += int(usage_d.get("input") or 0)
                    lf_out += int(usage_d.get("output") or 0)
                    lf_total += int(usage_d.get("total") or 0)
                    lf_cache += int(usage_d.get("input_cached_tokens") or 0)
                if _is_chdb_mcp_observation(o):
                    chdb_calls += 1
                    if usage_d.get("total"):
                        chdb_tokens += int(usage_d["total"])
                    else:
                        chdb_tokens += max(1, round((len(in_s) + len(out_s)) / 4))
            lf_usage = (
                {
                    "input_tokens": lf_in,
                    "output_tokens": lf_out,
                    "total_tokens": lf_total or (lf_in + lf_out),
                    "cache_read_tokens": lf_cache,
                }
                if has_lf_usage
                else {}
            )
            return trace_id, {
                "obs_count": len(obs),
                "tool_calls": ", ".join(tools),
                "chdb_calls": chdb_calls,
                "chdb_tokens": chdb_tokens,
                "lf_usage": lf_usage,
            }
        except Exception:
            return trace_id, empty_summary

    def execute_agy_arm(
        arm_label: str,
        enable_chdb: bool,
        prompt: str,
        ws: str,
        lf_url: str,
        fmt: str,
        model: str,
        timeout_sec: int,
        effort: str = "",
    ) -> dict[str, object]:
        """Run one A/B arm with timeout handling and Langfuse ``sessionId`` lookup."""
        mcp_action = "enable" if enable_chdb else "disable"
        cmd = build_agy_cmd(prompt, fmt, model, effort)
        stdout_txt = ""
        stderr_txt = ""
        exit_code: int | str = -1
        run_ts = time.strftime("%Y-%m-%d %H:%M:%S %Z")
        t0 = time.monotonic()

        mcp_status_str = "unknown"
        try:
            mcp_res = subprocess.run(
                ["agy", "mcp", mcp_action, "chdb-brain"],
                cwd=ws,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if mcp_res.returncode != 0:
                exit_code = "MCP_ERROR"
                stderr_txt = (
                    f"agy mcp {mcp_action} chdb-brain failed (exit {mcp_res.returncode}): "
                    f"{(mcp_res.stderr or mcp_res.stdout).strip()}"
                )
            else:
                pre_status = get_chdb_mcp_status()
                mcp_status_str = (
                    f"cli:{pre_status['cli_status']} / cfg:{pre_status['config_status']}"
                )
                proc = subprocess.run(
                    cmd,
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    timeout=timeout_sec,
                )
                exit_code = proc.returncode
                stdout_txt = proc.stdout.strip()
                stderr_txt = proc.stderr.strip()
        except subprocess.TimeoutExpired as exc:
            exit_code = "TIMEOUT"
            stdout_txt = (
                exc.stdout.decode(errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or "")
            ).strip()
            stderr_txt = f"Timed out after {timeout_sec}s"
        except Exception as exc:
            exit_code = "ERROR"
            stderr_txt = str(exc)
        finally:
            if not enable_chdb:
                subprocess.run(
                    ["agy", "mcp", "enable", "chdb-brain"],
                    cwd=ws,
                    capture_output=True,
                    text=True,
                    timeout=15,
                )

        elapsed = round(time.monotonic() - t0, 2)
        session_id = ""
        usage: dict[str, object] = {}
        response_preview = stdout_txt[:400]
        if fmt == "json" and stdout_txt:
            try:
                parsed = json.loads(stdout_txt)
                session_id = str(
                    parsed.get("session_id")
                    or parsed.get("conversation_id")
                    or parsed.get("conversationId")
                    or ""
                )
                usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else {}
                response_preview = str(
                    parsed.get("result") or parsed.get("response") or stdout_txt
                )[:400]
            except Exception:
                pass

        pub, sec, proj = _load_langfuse_creds(lf_url)
        if session_id:
            time.sleep(1.0)
        trace_id, lf_stats = _fetch_trace_summary(lf_url, session_id, pub, sec)
        lf_usage = lf_stats.get("lf_usage") if isinstance(lf_stats.get("lf_usage"), dict) else {}
        tok_src = usage or lf_usage
        in_tok = tok_src.get("input_tokens")
        out_tok = tok_src.get("output_tokens")
        think_tok = tok_src.get("thinking_tokens")
        cache_tok = tok_src.get("cache_read_tokens")
        total_tok = tok_src.get("total_tokens")
        if total_tok is None and (in_tok is not None or out_tok is not None):
            total_tok = int(in_tok or 0) + int(out_tok or 0)
        if total_tok is not None:
            parts = []
            if in_tok is not None:
                parts.append(f"in:{int(in_tok):,}")
            if out_tok is not None:
                parts.append(f"out:{int(out_tok):,}")
            if think_tok:
                parts.append(f"think:{int(think_tok):,}")
            if cache_tok:
                parts.append(f"cache:{int(cache_tok):,}")
            tokens_str = (
                f"{int(total_tok):,} ({' '.join(parts)})" if parts else f"{int(total_tok):,}"
            )
        else:
            tokens_str = "n/a"
        chdb_calls_val = int(lf_stats.get("chdb_calls") or 0)
        chdb_tokens_val = int(lf_stats.get("chdb_tokens") or 0)
        if chdb_tokens_val > 0:
            tokens_str += f" | ★ chdb:~{chdb_tokens_val:,} tok ({chdb_calls_val} calls)"
        elif chdb_calls_val > 0:
            tokens_str += f" | ★ chdb:{chdb_calls_val} calls"

        lf_trace_url = (
            f"{lf_url}/project/{proj}/traces/{trace_id}?traceId={trace_id}&view=timeline"
            if (proj and trace_id)
            else (f"{lf_url}/traces/{trace_id}" if trace_id else lf_url)
        )
        return {
            "timestamp": run_ts,
            "arm": arm_label,
            "model": model or "(default)",
            "chdb_brain": enable_chdb,
            "mcp_status": mcp_status_str,
            "exit_code": exit_code,
            "duration_s": elapsed,
            "tokens": tokens_str,
            "session_id": session_id,
            "trace_id": trace_id,
            "obs_count": lf_stats["obs_count"],
            "chdb_calls": lf_stats["chdb_calls"],
            "tool_calls": lf_stats["tool_calls"],
            "langfuse_url": lf_trace_url,
            "command": shlex.join(cmd),
            "response_preview": response_preview,
            "stderr_preview": stderr_txt[:200],
        }

    return (
        MCP_CONFIG_PATH,
        build_agy_cmd,
        execute_agy_arm,
        format_shell_cmd,
        get_chdb_mcp_status,
        set_chdb_mcp_enabled,
    )


@app.cell
def _(MCP_CONFIG_PATH, mo, shlex):
    _cfg_path_q = shlex.quote(str(MCP_CONFIG_PATH))
    mcp_check_btn = mo.ui.run_button(label="Check MCP Status", kind="neutral")
    mcp_disable_btn = mo.ui.run_button(label="Disable chdb-brain MCP", kind="warn")
    mcp_enable_btn = mo.ui.run_button(label="Enable chdb-brain MCP", kind="success")

    mo.vstack(
        [
            mo.md(
                f"""
                ### 6.2 MCP Status & Toggle (`chdb-brain`)

                Check or toggle `chdb-brain` via `agy mcp` and inspect `{MCP_CONFIG_PATH}`:

                ```bash
                # Check chdb-brain MCP status (agy CLI + mcp_config.json)
                agy mcp list
                cat {_cfg_path_q}

                # Disable / Enable chdb-brain MCP via agy CLI
                agy mcp disable chdb-brain && agy mcp list
                agy mcp enable chdb-brain && agy mcp list
                ```
                """
            ),
            mo.hstack([mcp_check_btn, mcp_disable_btn, mcp_enable_btn], justify="start", gap=1),
        ]
    )
    return mcp_check_btn, mcp_disable_btn, mcp_enable_btn


@app.cell
def _(
    get_chdb_mcp_status,
    get_mcp_refresh,
    mcp_check_btn,
    mcp_disable_btn,
    mcp_enable_btn,
    mo,
    set_chdb_mcp_enabled,
):
    _ = get_mcp_refresh()
    if mcp_disable_btn.value:
        _status = set_chdb_mcp_enabled(False)
    elif mcp_enable_btn.value:
        _status = set_chdb_mcp_enabled(True)
    else:
        _ = mcp_check_btn.value
        _status = get_chdb_mcp_status()

    _action_failed = "action_returncode" in _status and _status.get("action_returncode", 0) != 0
    if (
        _status["status_mismatch"]
        or _status["cli_status"] == "error"
        or _status["config_status"] in ("error", "missing_file")
        or _action_failed
    ):
        _kind = "danger"
    elif _status["cli_status"] == "enabled" and _status["config_status"] == "enabled":
        _kind = "success"
    else:
        _kind = "warn"

    _summary_parts = [
        f"**`agy mcp list`:** `{_status['cli_status']}`",
        f"**`mcp_config.json`:** `{_status['config_status']}`",
    ]
    if _status["config_url"]:
        _summary_parts.append(f"**URL:** `{_status['config_url']}`")
    _summary_parts.append(f"**Checked:** `{_status['checked_at']}`")
    _summary_line = " · ".join(_summary_parts)

    if _status["status_mismatch"]:
        _summary_line += "\n\n> **Warning:** `agy mcp list` and `mcp_config.json` disagree."
    if "action" in _status:
        _act_out = _status.get("action_output") or f"exit {_status.get('action_returncode')}"
        _summary_line += (
            f"\n\n**Last action:** `agy mcp {_status['action']} {_status['server_name']}` "
            f"(exit `{_status.get('action_returncode')}`): `{_act_out}`"
        )

    _cli_block = _status["cli_stdout"] or _status["cli_stderr"] or "(no output)"
    _cfg_block = _status["config_raw"] or f"({_status['config_status']})"

    mo.vstack(
        [
            mo.callout(mo.md(_summary_line), kind=_kind),
            mo.md(
                f"**`agy mcp list` output:**\n\n```text\n{_cli_block}\n```\n\n"
                f"**`{_status['config_path']}`:**\n\n```json\n{_cfg_block}\n```"
            ),
        ]
    )


@app.cell
def _(Path, keda_prompt_default, mo):
    default_keda_ws = "/var/home/vin/workspace/github/VincentChong123/doc-micro-access-ctr"
    if not Path(default_keda_ws).is_dir():
        default_keda_ws = str(Path(__file__).resolve().parent.parent)

    ab_prompt = mo.ui.text_area(
        value=keda_prompt_default,
        label="Prompt (editable)",
        full_width=True,
        rows=3,
    )
    ab_workspace = mo.ui.text(
        value=default_keda_ws,
        label="Target workspace (cwd)",
        full_width=True,
    )
    ab_langfuse_url = mo.ui.text(
        value="http://127.0.0.1:3100",
        label="Langfuse Base URL",
    )
    ab_output_format = mo.ui.dropdown(
        options=["json", "text"],
        value="json",
        label="agy --output-format",
    )
    ab_model = mo.ui.dropdown(
        options=["", "gemini-4-hydrogen-low", "gemini-4-hydrogen-high"],
        value="gemini-4-hydrogen-low",
        label="--model",
    )
    ab_effort = mo.ui.dropdown(
        options=["", "none", "low", "medium", "high", "xhigh", "max"],
        value="",
        label="--effort",
    )
    ab_timeout = mo.ui.number(
        start=30,
        stop=600,
        step=30,
        value=240,
        label="Timeout per arm (sec)",
    )

    mo.vstack(
        [
            mo.md(
                """
                ### 6.3 Shared Configuration (`agy --prompt`)

                Run **Arm A (without `chdb_brain`) first**, then **Arm B (with `chdb_brain`)
                second** in Sections 6.4 and 6.5 below. Edit the prompt freely to benchmark any
                task. Both runs trace to Langfuse via `~/.gemini/config/hooks.json`.
                """
            ),
            ab_prompt,
            ab_workspace,
            mo.hstack(
                [ab_langfuse_url, ab_output_format, ab_model, ab_effort, ab_timeout],
                justify="start",
                gap=1,
            ),
        ]
    )
    return (
        ab_effort,
        ab_langfuse_url,
        ab_model,
        ab_output_format,
        ab_prompt,
        ab_timeout,
        ab_workspace,
    )


@app.cell
def _(
    ab_effort,
    ab_model,
    ab_output_format,
    ab_prompt,
    ab_workspace,
    build_agy_cmd,
    format_shell_cmd,
    mo,
):
    _prompt = (ab_prompt.value or "").strip()
    _ws = (ab_workspace.value or "").strip() or "."
    _fmt = ab_output_format.value or "json"
    _model = (ab_model.value or "").strip()
    _effort = (ab_effort.value or "").strip()
    _cmd_a = format_shell_cmd(_ws, "disable", build_agy_cmd(_prompt, _fmt, _model, _effort))

    run_arm_a_btn = mo.ui.run_button(
        label="1. Run Arm A (Without chdb_brain)",
        kind="warn",
    )
    mo.vstack(
        [
            mo.md(
                """
                ### 6.4 Step 1: Arm A — Without `chdb_brain` (Run First)

                Temporarily disables `chdb-brain` MCP, executes the exact command below, and
                always re-enables `chdb-brain` in a `finally` block:
                """
            ),
            mo.md(f"```bash\n{_cmd_a}\n```"),
            run_arm_a_btn,
        ]
    )
    return (run_arm_a_btn,)


@app.cell
def _(
    ab_effort,
    ab_langfuse_url,
    ab_model,
    ab_output_format,
    ab_prompt,
    ab_timeout,
    ab_workspace,
    execute_agy_arm,
    mo,
    os,
    run_arm_a_btn,
    set_ab_history,
    set_mcp_refresh,
):
    mo.stop(
        not run_arm_a_btn.value,
        mo.md("_Arm A not started yet. Click **1. Run Arm A (Without chdb_brain)** above._"),
    )
    _prompt = (ab_prompt.value or "").strip()
    _ws = (ab_workspace.value or "").strip() or os.getcwd()
    _lf_url = (ab_langfuse_url.value or "http://127.0.0.1:3100").rstrip("/")
    _fmt = ab_output_format.value or "json"
    _model = (ab_model.value or "").strip()
    _effort = (ab_effort.value or "").strip()
    _timeout = int(ab_timeout.value or 240)

    with mo.status.spinner(title=f"Running Arm A (without chdb_brain, timeout={_timeout}s)..."):
        _res_a = execute_agy_arm(
            "Arm A: without chdb_brain",
            False,
            _prompt,
            _ws,
            _lf_url,
            _fmt,
            _model,
            _timeout,
            _effort,
        )
    set_ab_history(lambda prev: [*prev, _res_a])
    set_mcp_refresh(lambda n: n + 1)
    mo.callout(
        mo.md(
            f"**Arm A finished** — exit=`{_res_a['exit_code']}`, "
            f"duration=`{_res_a['duration_s']}s`, "
            f"session=`{_res_a['session_id'] or 'n/a'}`, "
            f"[Langfuse Trace]({_res_a['langfuse_url']})"
        ),
        kind="success" if _res_a["exit_code"] == 0 else "danger",
    )


@app.cell
def _(
    ab_effort,
    ab_model,
    ab_output_format,
    ab_prompt,
    ab_workspace,
    build_agy_cmd,
    format_shell_cmd,
    mo,
):
    _prompt = (ab_prompt.value or "").strip()
    _ws = (ab_workspace.value or "").strip() or "."
    _fmt = ab_output_format.value or "json"
    _model = (ab_model.value or "").strip()
    _effort = (ab_effort.value or "").strip()
    _cmd_b = format_shell_cmd(_ws, "enable", build_agy_cmd(_prompt, _fmt, _model, _effort))

    run_arm_b_btn = mo.ui.run_button(
        label="2. Run Arm B (With chdb_brain)",
        kind="success",
    )
    mo.vstack(
        [
            mo.md(
                """
                ### 6.5 Step 2: Arm B — With `chdb_brain` (Run Second)

                Ensures `chdb-brain` MCP is enabled and executes the exact command below:
                """
            ),
            mo.md(f"```bash\n{_cmd_b}\n```"),
            run_arm_b_btn,
        ]
    )
    return (run_arm_b_btn,)


@app.cell
def _(
    ab_effort,
    ab_langfuse_url,
    ab_model,
    ab_output_format,
    ab_prompt,
    ab_timeout,
    ab_workspace,
    execute_agy_arm,
    mo,
    os,
    run_arm_b_btn,
    set_ab_history,
    set_mcp_refresh,
):
    mo.stop(
        not run_arm_b_btn.value,
        mo.md("_Arm B not started yet. Click **2. Run Arm B (With chdb_brain)** above._"),
    )
    _prompt = (ab_prompt.value or "").strip()
    _ws = (ab_workspace.value or "").strip() or os.getcwd()
    _lf_url = (ab_langfuse_url.value or "http://127.0.0.1:3100").rstrip("/")
    _fmt = ab_output_format.value or "json"
    _model = (ab_model.value or "").strip()
    _effort = (ab_effort.value or "").strip()
    _timeout = int(ab_timeout.value or 240)

    with mo.status.spinner(title=f"Running Arm B (with chdb_brain, timeout={_timeout}s)..."):
        _res_b = execute_agy_arm(
            "Arm B: with chdb_brain",
            True,
            _prompt,
            _ws,
            _lf_url,
            _fmt,
            _model,
            _timeout,
            _effort,
        )
    set_ab_history(lambda prev: [*prev, _res_b])
    set_mcp_refresh(lambda n: n + 1)
    mo.callout(
        mo.md(
            f"**Arm B finished** — exit=`{_res_b['exit_code']}`, "
            f"duration=`{_res_b['duration_s']}s`, "
            f"session=`{_res_b['session_id'] or 'n/a'}`, "
            f"[Langfuse Trace]({_res_b['langfuse_url']})"
        ),
        kind="success" if _res_b["exit_code"] == 0 else "danger",
    )


@app.cell
def _(mo):
    clear_ab_btn = mo.ui.run_button(label="Clear History", kind="neutral")
    mo.hstack(
        [
            mo.md("### 6.6 Side-by-Side Comparison (Arm A vs. Arm B)"),
            clear_ab_btn,
        ],
        justify="space-between",
        align="center",
    )
    return (clear_ab_btn,)


@app.cell
def _(clear_ab_btn, set_ab_history):
    if clear_ab_btn.value:
        set_ab_history([])


@app.cell
def _(get_ab_history, mo, pd):
    _rows = get_ab_history()
    if not _rows:
        _comp_view = mo.md(
            "_Run Arm A (Section 6.4) and/or Arm B (Section 6.5) to append results here._"
        )
    else:

        def _style_cell(_row_id: str, column_name: str, value: object) -> dict[str, object]:
            if column_name == "tokens" and "chdb:" in str(value):
                return {
                    "backgroundColor": "rgba(255, 193, 7, 0.22)",
                    "fontWeight": "600",
                }
            if column_name == "chdb_calls" and isinstance(value, (int, float)) and value > 0:
                return {
                    "backgroundColor": "rgba(255, 193, 7, 0.22)",
                    "fontWeight": "600",
                }
            return {}

        _table_label = f"KEDA A/B Experiment Results (Arm A vs. Arm B) — {len(_rows)} runs"
        _comp_view = mo.ui.table(
            pd.DataFrame(_rows),
            label=_table_label,
            style_cell=_style_cell,
        )
    _comp_view  # noqa: B018


@app.cell
def _(datetime):
    datetime.now()


@app.cell
def _(datetime):
    datetime.now()


if __name__ == "__main__":
    app.run()
