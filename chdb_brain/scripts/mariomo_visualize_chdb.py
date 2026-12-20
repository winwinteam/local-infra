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
app = marimo.App(width="medium", app_title="chDB Brain Explorer")


@app.cell
def _():
    import json
    import urllib.request
    from pathlib import Path
    from typing import Any

    import altair as alt
    import marimo as mo
    import pandas as pd

    return Any, Path, alt, json, mo, pd, urllib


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

    mo.vstack([mode_select, mcp_url_input, data_dir_browser])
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
    data_dir_input  # noqa: B018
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
    mo.md("## 1. Database Overview")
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
        overview_items = [mo.ui.table(table_sizes_df, label="Tables & Sizes in `brain`")]
        if stats_info is not None:
            overview_items.append(mo.json(stats_info, label="brain_stats"))
        overview_view = mo.vstack(overview_items)
    except Exception as exc:
        table_sizes_df = None
        overview_view = mo.callout(mo.md(f"**Connection error:** `{exc}`"), kind="danger")

    overview_view  # noqa: B018
    return overview_view, stats_info, table_sizes_df, tables_df


@app.cell
def _(mo, run_sql):
    mo.md("## 2. Memories Explorer")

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

    memories_status = (
        mo.callout(mo.md(f"**Failed to load `brain.memories`:** `{memories_err}`"), kind="danger")
        if memories_err
        else mo.md("")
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
        memories_controls_view = mo.callout(
            mo.md("No rows found in `brain.memories`."), kind="info"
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
        memories_controls_view = mo.vstack([controls_row, mo.ui.altair_chart(chart)])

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

        filtered_table = mo.ui.table(filtered_df, label=f"Memories ({len(filtered_df)} rows)")
    else:
        filtered_df = None
        filtered_table = mo.md("")

    filtered_table  # noqa: B018


@app.cell
def _(mo, run_sql):
    mo.md("## 3. Transcripts Summary (`brain.transcripts FINAL`)")

    transcripts_summary_sql = """
    SELECT
        source,
        agent,
        role,
        count() AS message_count,
        uniqExact(conversation_id) AS conversations
    FROM brain.transcripts FINAL
    GROUP BY source, agent, role
    ORDER BY message_count DESC
    """
    try:
        transcripts_summary_df = run_sql(transcripts_summary_sql)
        if transcripts_summary_df.empty:
            transcripts_view = mo.callout(
                mo.md("No rows found in `brain.transcripts`."), kind="info"
            )
        else:
            transcripts_view = mo.ui.table(
                transcripts_summary_df, label="Transcript Counts by (source, agent, role)"
            )
    except Exception as exc:
        transcripts_summary_df = None
        transcripts_view = mo.callout(
            mo.md(f"**Failed to load `brain.transcripts`:** `{exc}`"), kind="danger"
        )

    transcripts_view  # noqa: B018


@app.cell
def _(mo):
    mo.md("## 4. `brain_search` Explorer (`brain.memories` & `brain.transcripts FINAL`)")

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

    search_form  # noqa: B018
    return (search_form,)


@app.cell
def _(mo, run_brain_search, search_form):
    mo.stop(search_form.value is None, mo.md("_Enter a query and click **Run brain_search**._"))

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

    search_out  # noqa: B018


@app.cell
def _(mo):
    mo.md("## 5. `brain_query` (Read-Only chDB SQL)")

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
    mo.hstack([query_preset_select, output_format_select])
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
    sql_form  # noqa: B018
    return (sql_form,)


@app.cell
def _(
    json,
    mo,
    output_format_select,
    pd,
    run_brain_query,
    sql_form,
):
    mo.stop(sql_form.value is None, mo.md("_Click **Run brain_query** to execute the SQL above._"))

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

    custom_out  # noqa: B018


if __name__ == "__main__":
    app.run()
