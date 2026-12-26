"""Repository layer encapsulating ClickHouse/chDB DDL and SQL queries."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

import chdb.session as chs

from .config import BrainConfig
from .session import ChDBSessionManager

READ_ONLY_PREFIXES = ("SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN")


def sql_quote(value: str) -> str:
    """Escape and single-quote a string literal for ClickHouse SQL."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def sql_str_array(values: list[str] | None) -> str:
    """Format a Python list of strings as a ClickHouse ``Array(String)`` literal."""
    if not values:
        return "[]"
    return "[" + ", ".join(sql_quote(str(v)) for v in values) + "]"


def utc_now_str() -> str:
    """Return the current UTC timestamp formatted for ``DateTime64(3, 'UTC')``."""
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def parse_json_each_row(raw: str) -> list[dict[str, Any]]:
    """Parse ClickHouse ``JSONEachRow`` output into a list of dictionaries."""
    rows: list[dict[str, Any]] = []
    for line in raw.splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


class BrainRepository:
    """Data-access repository for the ``memories`` and ``transcripts`` tables.

    Args:
        session_manager: Single-writer :class:`ChDBSessionManager`.
        config: Immutable :class:`BrainConfig`.
    """

    def __init__(self, session_manager: ChDBSessionManager, config: BrainConfig) -> None:
        self._sessions = session_manager
        self._config = config

    @property
    def db_name(self) -> str:
        """Configured chDB database name."""
        return self._config.db_name

    def init_schema_sync(self, session: chs.Session) -> None:
        """Create the database and core tables if they do not already exist."""
        db = self._config.db_name
        session.query(f"CREATE DATABASE IF NOT EXISTS {db}")
        session.query(
            f"""
            CREATE TABLE IF NOT EXISTS {db}.memories (
                id String,
                source LowCardinality(String),
                agent LowCardinality(String),
                workspace String,
                category LowCardinality(String),
                tags Array(String),
                title String,
                content String,
                metadata String,
                created_at DateTime64(3, 'UTC')
            )
            ENGINE = MergeTree
            ORDER BY (source, agent, workspace, created_at, id)
            """
        )
        session.query(
            f"""
            CREATE TABLE IF NOT EXISTS {db}.transcripts (
                source LowCardinality(String),
                agent LowCardinality(String),
                conversation_id String,
                entry_id String,
                role LowCardinality(String),
                workspace String,
                content String,
                timestamp String,
                ingested_at DateTime64(3, 'UTC')
            )
            ENGINE = ReplacingMergeTree(ingested_at)
            ORDER BY (source, agent, conversation_id, entry_id)
            """
        )

    async def ping(self) -> None:
        """Execute a lightweight ``SELECT 1`` health probe."""
        await self._sessions.query("SELECT 1", "CSV")

    async def insert_memory(
        self,
        *,
        content: str,
        title: str = "",
        source: str = "host",
        agent: str = "unknown",
        workspace: str = "",
        category: str = "note",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Insert a durable memory row and return its summary metadata."""
        mem_id = str(uuid.uuid4())
        now = utc_now_str()
        meta_json = json.dumps(metadata or {}, ensure_ascii=False)
        sql = (
            f"INSERT INTO {self.db_name}.memories "
            f"(id, source, agent, workspace, category, tags, title, content, metadata, created_at) "
            f"VALUES ("
            f"{sql_quote(mem_id)}, "
            f"{sql_quote(source)}, "
            f"{sql_quote(agent)}, "
            f"{sql_quote(workspace)}, "
            f"{sql_quote(category)}, "
            f"{sql_str_array(tags)}, "
            f"{sql_quote(title)}, "
            f"{sql_quote(content)}, "
            f"{sql_quote(meta_json)}, "
            f"{sql_quote(now)}"
            f")"
        )
        await self._sessions.query(sql, "CSV")
        return {
            "id": mem_id,
            "source": source,
            "agent": agent,
            "workspace": workspace,
            "category": category,
            "tags": tags or [],
            "title": title,
            "created_at": now,
        }

    async def search_memories(
        self,
        *,
        query: str,
        source: str = "",
        agent: str = "",
        workspace: str = "",
        category: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search ``memories`` by substring (content/title) or exact tag match."""
        q_lit = sql_quote(query)
        filters = [
            f"(positionCaseInsensitive(content, {q_lit}) > 0 "
            f"OR positionCaseInsensitive(title, {q_lit}) > 0 "
            f"OR has(tags, {q_lit}))"
        ]
        if source:
            filters.append(f"source = {sql_quote(source)}")
        if agent:
            filters.append(f"agent = {sql_quote(agent)}")
        if workspace:
            filters.append(f"positionCaseInsensitive(workspace, {sql_quote(workspace)}) > 0")
        if category:
            filters.append(f"category = {sql_quote(category)}")

        sql = (
            f"SELECT id, source, agent, workspace, category, tags, title, content, created_at "
            f"FROM {self.db_name}.memories "
            f"WHERE {' AND '.join(filters)} "
            f"ORDER BY created_at DESC "
            f"LIMIT {limit}"
        )
        return parse_json_each_row(await self._sessions.query(sql))

    async def search_transcripts(
        self,
        *,
        query: str,
        source: str = "",
        agent: str = "",
        workspace: str = "",
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Search deduplicated ``transcripts FINAL`` by case-insensitive substring."""
        q_lit = sql_quote(query)
        filters = [f"positionCaseInsensitive(content, {q_lit}) > 0"]
        if source:
            filters.append(f"source = {sql_quote(source)}")
        if agent:
            filters.append(f"agent = {sql_quote(agent)}")
        if workspace:
            filters.append(f"positionCaseInsensitive(workspace, {sql_quote(workspace)}) > 0")

        sql = (
            f"SELECT source, agent, conversation_id, entry_id, role, workspace, "
            f"substring(content, 1, 1000) AS content, timestamp "
            f"FROM {self.db_name}.transcripts FINAL "
            f"WHERE {' AND '.join(filters)} "
            f"ORDER BY ingested_at DESC "
            f"LIMIT {limit}"
        )
        return parse_json_each_row(await self._sessions.query(sql))

    async def recent_memories(
        self,
        *,
        limit: int = 20,
        source: str = "",
        agent: str = "",
        workspace: str = "",
    ) -> list[dict[str, Any]]:
        """Return the most recently created memories matching optional filters."""
        filters = ["1 = 1"]
        if source:
            filters.append(f"source = {sql_quote(source)}")
        if agent:
            filters.append(f"agent = {sql_quote(agent)}")
        if workspace:
            filters.append(f"positionCaseInsensitive(workspace, {sql_quote(workspace)}) > 0")

        sql = (
            f"SELECT id, source, agent, workspace, category, tags, title, content, created_at "
            f"FROM {self.db_name}.memories "
            f"WHERE {' AND '.join(filters)} "
            f"ORDER BY created_at DESC "
            f"LIMIT {limit}"
        )
        return parse_json_each_row(await self._sessions.query(sql))

    async def ingest_transcript_rows(self, rows: list[dict[str, Any]]) -> int:
        """Batch-insert transcript rows into ``transcripts``."""
        if not rows:
            return 0
        now = utc_now_str()
        values_sql = [
            "("
            f"{sql_quote(str(row.get('source', 'host')))}, "
            f"{sql_quote(str(row.get('agent', 'agy-cli')))}, "
            f"{sql_quote(str(row.get('conversation_id', '')))}, "
            f"{sql_quote(str(row.get('entry_id', '')))}, "
            f"{sql_quote(str(row.get('role', '')))}, "
            f"{sql_quote(str(row.get('workspace', '')))}, "
            f"{sql_quote(str(row.get('content', '')))}, "
            f"{sql_quote(str(row.get('timestamp', '')))}, "
            f"{sql_quote(now)}"
            ")"
            for row in rows
        ]
        sql = (
            f"INSERT INTO {self.db_name}.transcripts "
            "(source, agent, conversation_id, entry_id, role, workspace, "
            "content, timestamp, ingested_at) "
            f"VALUES {', '.join(values_sql)}"
        )
        await self._sessions.query(sql, "CSV")
        return len(values_sql)

    async def run_readonly_query(self, sql: str, output_format: str = "JSONEachRow") -> str:
        """Execute a read-only ClickHouse SQL query after prefix validation.

        Raises:
            ValueError: If the statement does not start with an allowed read-only keyword.
        """
        stripped = sql.strip().lstrip("(")
        first_word = stripped.split(None, 1)[0].upper() if stripped else ""
        if first_word not in READ_ONLY_PREFIXES:
            raise ValueError(
                f"brain_query only allows read-only statements ({', '.join(READ_ONLY_PREFIXES)}). "
                "Use brain_remember to store memories."
            )
        return await self._sessions.query(sql, output_format)

    async def get_counts(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return ``(memories_counts, transcripts_counts)`` grouped by ``(source, agent)``."""
        mem_sql = (
            f"SELECT source, agent, count() AS count "
            f"FROM {self.db_name}.memories GROUP BY source, agent ORDER BY count DESC"
        )
        tx_sql = (
            f"SELECT source, agent, count() AS count "
            f"FROM {self.db_name}.transcripts FINAL GROUP BY source, agent ORDER BY count DESC"
        )
        memories = parse_json_each_row(await self._sessions.query(mem_sql))
        transcripts = parse_json_each_row(await self._sessions.query(tx_sql))
        return memories, transcripts

    async def backup_to_s3(self) -> dict[str, Any]:
        """Export ``memories`` and ``transcripts`` as Parquet snapshots to S3/RustFS."""
        s3 = self._config.s3
        mem_url = s3.object_url("memories.parquet")
        tx_url = s3.object_url("transcripts.parquet")
        await self._sessions.query(
            f"INSERT INTO FUNCTION s3({sql_quote(mem_url)}, {sql_quote(s3.access_key)}, "
            f"{sql_quote(s3.secret_key)}, 'Parquet') "
            f"SETTINGS s3_truncate_on_insert = 1 "
            f"SELECT * FROM {self.db_name}.memories",
            "CSV",
        )
        await self._sessions.query(
            f"INSERT INTO FUNCTION s3({sql_quote(tx_url)}, {sql_quote(s3.access_key)}, "
            f"{sql_quote(s3.secret_key)}, 'Parquet') "
            f"SETTINGS s3_truncate_on_insert = 1 "
            f"SELECT * FROM {self.db_name}.transcripts FINAL",
            "CSV",
        )
        return {"status": "backed_up", "memories_url": mem_url, "transcripts_url": tx_url}

    async def restore_from_s3(self, *, replace: bool = False) -> dict[str, Any]:
        """Restore ``memories`` and ``transcripts`` from Parquet snapshots in S3/RustFS."""
        s3 = self._config.s3
        mem_url = s3.object_url("memories.parquet")
        tx_url = s3.object_url("transcripts.parquet")
        if replace:
            await self._sessions.query(f"TRUNCATE TABLE {self.db_name}.memories", "CSV")
            await self._sessions.query(f"TRUNCATE TABLE {self.db_name}.transcripts", "CSV")
        await self._sessions.query(
            f"INSERT INTO {self.db_name}.memories "
            f"SELECT * FROM s3({sql_quote(mem_url)}, {sql_quote(s3.access_key)}, "
            f"{sql_quote(s3.secret_key)}, 'Parquet')",
            "CSV",
        )
        await self._sessions.query(
            f"INSERT INTO {self.db_name}.transcripts "
            f"SELECT * FROM s3({sql_quote(tx_url)}, {sql_quote(s3.access_key)}, "
            f"{sql_quote(s3.secret_key)}, 'Parquet')",
            "CSV",
        )
        return {
            "status": "restored",
            "replace": replace,
            "memories_url": mem_url,
            "transcripts_url": tx_url,
        }
