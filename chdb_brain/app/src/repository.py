"""Repository layer encapsulating ClickHouse/chDB DDL and SQL queries."""

from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import socket
import time
import urllib.parse
import uuid
from datetime import UTC, datetime
from typing import Any

import chdb.session as chs

from .config import BrainConfig, S3Config, S3OperationError, S3UnavailableError
from .session import ChDBSessionManager

logger = logging.getLogger(__name__)

READ_ONLY_PREFIXES = ("SELECT", "WITH", "SHOW", "DESCRIBE", "DESC", "EXPLAIN")
_S3_READ_SETTINGS = (
    "s3_retry_attempts = 2, "
    "s3_connect_timeout_ms = 2000, "
    "s3_request_timeout_ms = 15000, "
    "s3_max_single_read_retries = 1"
)
_S3_WRITE_SETTINGS = (
    "s3_truncate_on_insert = 1, "
    "s3_retry_attempts = 2, "
    "s3_connect_timeout_ms = 2000, "
    "s3_request_timeout_ms = 15000, "
    "s3_max_unexpected_write_error_retries = 1"
)


def _redact_s3_secrets(message: str, s3: S3Config) -> str:
    """Replace configured S3 access/secret keys with ``***`` in error text."""
    redacted = message
    for secret in (s3.secret_key, s3.access_key):
        if secret:
            redacted = redacted.replace(secret, "***")
    return redacted


def _check_s3_endpoint_sync(endpoint: str, timeout: float = 2.0) -> None:
    """Fast TCP reachability check before acquiring the chDB session lock."""
    parsed = urllib.parse.urlparse(endpoint)
    host = parsed.hostname
    if not host:
        raise S3UnavailableError(f"Invalid S3 endpoint URL: {endpoint}")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        with socket.create_connection((host, port), timeout=timeout):
            pass
    except OSError as exc:
        raise S3UnavailableError(
            f"S3/RustFS endpoint {endpoint} is unreachable ({exc}). "
            "Start RustFS (bash rustfs/scripts/run_rustfs.sh or "
            "bash chdb_brain/scripts/backup_to_rustfs.sh) and retry."
        ) from exc


def sql_quote(value: str) -> str:
    """Escape and single-quote a string literal for ClickHouse SQL."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


def sql_str_array(values: list[str] | None) -> str:
    """Format a Python list of strings as a ClickHouse ``Array(String)`` literal."""
    if not values:
        return "[]"
    return "[" + ", ".join(sql_quote(str(v)) for v in values) + "]"


_EPOCH_MS_RE = re.compile(r"^[0-9]{13}$")


def _tokenize_query(query: str) -> list[str]:
    """Split a search query into terms, dropping empty and 1-char tokens."""
    raw = query.strip()
    if not raw:
        return []
    tokens = [tok for tok in raw.split() if len(tok) > 1]
    return tokens if tokens else [raw]


def _required_token_matches(num_tokens: int) -> int:
    """Require all tokens for N <= 3, or ceil(0.7 * N) when N > 3."""
    if num_tokens <= 3:
        return num_tokens
    return math.ceil(0.7 * num_tokens)


def _format_utc_ms(dt: datetime) -> str:
    """Format a datetime as UTC ``YYYY-MM-DD HH:MM:SS.mmm``."""
    return dt.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _parse_event_ts(value: str) -> str | None:
    """Parse an ISO-8601 string or 13-digit epoch-ms string into UTC ``DateTime64(3)`` text."""
    cleaned = value.strip()
    if not cleaned:
        return None
    if _EPOCH_MS_RE.match(cleaned):
        return _format_utc_ms(datetime.fromtimestamp(int(cleaned) / 1000.0, tz=UTC))
    iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    try:
        dt = datetime.fromisoformat(iso_candidate)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return _format_utc_ms(dt)


def resolve_event_at(timestamp: str, source_mtime: str, ingested_at: str) -> str:
    """Resolve ``event_at``: parsed ``timestamp`` -> ``source_mtime`` -> ``ingested_at``."""
    return _parse_event_ts(timestamp) or _parse_event_ts(source_mtime) or ingested_at


def utc_now_str() -> str:
    """Return the current UTC timestamp formatted for ``DateTime64(3, 'UTC')``."""
    return _format_utc_ms(datetime.now(UTC))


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
                ingested_at DateTime64(3, 'UTC'),
                event_at DateTime64(3, 'UTC') DEFAULT coalesce(
                    multiIf(
                        match(timestamp, '^[0-9]{13}$'),
                        fromUnixTimestamp64Milli(toInt64(timestamp), 'UTC'),
                        parseDateTime64BestEffortOrNull(timestamp, 3, 'UTC')
                    ),
                    ingested_at
                )
            )
            ENGINE = ReplacingMergeTree(ingested_at)
            ORDER BY (source, agent, conversation_id, entry_id)
            """
        )
        session.query(
            f"""
            ALTER TABLE {db}.transcripts
            ADD COLUMN IF NOT EXISTS event_at DateTime64(3, 'UTC') DEFAULT coalesce(
                multiIf(
                    match(timestamp, '^[0-9]{13}$'),
                    fromUnixTimestamp64Milli(toInt64(timestamp), 'UTC'),
                    parseDateTime64BestEffortOrNull(timestamp, 3, 'UTC')
                ),
                ingested_at
            )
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
        """Search ``memories`` with multi-term weighted relevance and slow recency decay."""
        tokens = _tokenize_query(query)
        q_lit = sql_quote(query)
        if tokens:
            token_lits = [sql_quote(tok) for tok in tokens]
            required = _required_token_matches(len(tokens))
            match_exprs = [
                f"if(positionCaseInsensitive(content, {lit}) > 0 "
                f"OR positionCaseInsensitive(title, {lit}) > 0 "
                f"OR arrayExists(t -> lowerUTF8(t) = lowerUTF8({lit}), tags), 1, 0)"
                for lit in token_lits
            ]
            filters = [f"({' + '.join(match_exprs)}) >= {required}"]
            title_hit = (
                "greatest("
                + ", ".join(
                    f"if(positionCaseInsensitive(title, {lit}) > 0, 1.0, 0.0)" for lit in token_lits
                )
                + ")"
            )
            tag_hit = (
                "greatest("
                + ", ".join(
                    f"if(arrayExists(t -> lowerUTF8(t) = lowerUTF8({lit}), tags), 1.0, 0.0)"
                    for lit in token_lits
                )
                + ")"
            )
            tf_sum = " + ".join(
                f"countSubstringsCaseInsensitive(content, {lit})" for lit in token_lits
            )
        else:
            filters = [
                f"(positionCaseInsensitive(content, {q_lit}) > 0 "
                f"OR positionCaseInsensitive(title, {q_lit}) > 0 "
                f"OR arrayExists(t -> lowerUTF8(t) = lowerUTF8({q_lit}), tags))"
            ]
            title_hit = f"if(positionCaseInsensitive(title, {q_lit}) > 0, 1.0, 0.0)"
            tag_hit = f"if(arrayExists(t -> lowerUTF8(t) = lowerUTF8({q_lit}), tags), 1.0, 0.0)"
            tf_sum = f"countSubstringsCaseInsensitive(content, {q_lit})"

        if source:
            filters.append(f"source = {sql_quote(source)}")
        if agent:
            filters.append(f"agent = {sql_quote(agent)}")
        if workspace:
            filters.append(f"positionCaseInsensitive(workspace, {sql_quote(workspace)}) > 0")
        if category:
            filters.append(f"category = {sql_quote(category)}")

        tf_norm = f"log2(1 + ({tf_sum})) / (1 + 0.25 * log2(1 + length(content) / 500.0))"
        decay = (
            "(0.5 + 0.5 * exp(-greatest(0, dateDiff('hour', created_at, now64(3, 'UTC'))) "
            "/ (24.0 * 120.0) * ln(2)))"
        )
        score_expr = f"round((3.0 * {title_hit} + 2.5 * {tag_hit} + 1.0 * {tf_norm}) * {decay}, 4)"

        sql = (
            f"SELECT id, source, agent, workspace, category, tags, title, content, created_at, "
            f"created_at AS event_ts, {score_expr} AS score "
            f"FROM {self.db_name}.memories "
            f"WHERE {' AND '.join(filters)} "
            f"ORDER BY score DESC, created_at DESC "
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
        """Search deduplicated ``transcripts FINAL`` with weighted role/TF/recency ranking."""
        tokens = _tokenize_query(query)
        q_lit = sql_quote(query)
        if tokens:
            token_lits = [sql_quote(tok) for tok in tokens]
            required = _required_token_matches(len(tokens))
            match_exprs = [
                f"if(positionCaseInsensitive(content, {lit}) > 0, 1, 0)" for lit in token_lits
            ]
            filters = [f"({' + '.join(match_exprs)}) >= {required}"]
            tf_sum = " + ".join(
                f"countSubstringsCaseInsensitive(content, {lit})" for lit in token_lits
            )
        else:
            filters = [f"positionCaseInsensitive(content, {q_lit}) > 0"]
            tf_sum = f"countSubstringsCaseInsensitive(content, {q_lit})"

        if source:
            filters.append(f"source = {sql_quote(source)}")
        if agent:
            filters.append(f"agent = {sql_quote(agent)}")
        if workspace:
            filters.append(f"positionCaseInsensitive(workspace, {sql_quote(workspace)}) > 0")

        role_weight = (
            "multiIf(role = 'PLANNER_RESPONSE', 3.0, role = 'GENERIC', 1.5, "
            "role IN ('USER_INPUT', 'user'), 1.0, 0.5)"
        )
        tf_weight = f"log2(1 + ({tf_sum})) / (1 + 0.25 * log2(1 + length(content) / 500.0))"
        recency_weight = (
            "exp(-greatest(0, dateDiff('hour', event_at, now64(3, 'UTC'))) / (24.0 * 14.0) * ln(2))"
        )

        sql = (
            f"SELECT source, agent, conversation_id, entry_id, role, workspace, "
            f"substring(content, 1, 1000) AS content, timestamp, event_at AS event_ts, "
            f"{role_weight} AS role_weight, "
            f"{tf_weight} AS tf_weight, "
            f"{recency_weight} AS recency_weight, "
            f"round(role_weight * tf_weight * recency_weight, 4) AS score "
            f"FROM {self.db_name}.transcripts FINAL "
            f"WHERE {' AND '.join(filters)} "
            f"ORDER BY score DESC, event_at DESC "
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
        valid_rows = [
            row
            for row in rows
            if str(row.get("content", "")).strip()
            and str(row.get("conversation_id", "")).strip()
            and str(row.get("entry_id", "")).strip()
        ]
        if not valid_rows:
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
            f"{sql_quote(now)}, "
            f"{
                sql_quote(
                    resolve_event_at(
                        str(row.get('timestamp', '')),
                        str(row.get('source_mtime', '')),
                        now,
                    )
                )
            }"
            ")"
            for row in valid_rows
        ]
        sql = (
            f"INSERT INTO {self.db_name}.transcripts "
            "(source, agent, conversation_id, entry_id, role, workspace, "
            "content, timestamp, ingested_at, event_at) "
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
        total_start = time.monotonic()

        logger.info("S3 backup: checking endpoint %s", s3.endpoint)
        await asyncio.to_thread(_check_s3_endpoint_sync, s3.endpoint)

        try:
            logger.info("S3 backup: exporting %s.memories -> %s", self.db_name, mem_url)
            step_start = time.monotonic()
            await self._sessions.query(
                f"INSERT INTO FUNCTION s3({sql_quote(mem_url)}, {sql_quote(s3.access_key)}, "
                f"{sql_quote(s3.secret_key)}, 'Parquet') "
                f"SETTINGS {_S3_WRITE_SETTINGS} "
                f"SELECT * FROM {self.db_name}.memories",
                "CSV",
            )
            logger.info(
                "S3 backup: exported %s.memories in %.2fs",
                self.db_name,
                time.monotonic() - step_start,
            )

            logger.info("S3 backup: exporting %s.transcripts FINAL -> %s", self.db_name, tx_url)
            step_start = time.monotonic()
            await self._sessions.query(
                f"INSERT INTO FUNCTION s3({sql_quote(tx_url)}, {sql_quote(s3.access_key)}, "
                f"{sql_quote(s3.secret_key)}, 'Parquet') "
                f"SETTINGS {_S3_WRITE_SETTINGS} "
                f"SELECT * FROM {self.db_name}.transcripts FINAL",
                "CSV",
            )
            logger.info(
                "S3 backup: exported %s.transcripts FINAL in %.2fs (total %.2fs)",
                self.db_name,
                time.monotonic() - step_start,
                time.monotonic() - total_start,
            )
        except Exception as exc:
            safe_err = _redact_s3_secrets(str(exc), s3)
            logger.error("S3 backup failed: %s", safe_err)
            raise S3OperationError(f"S3 backup failed: {safe_err}") from exc

        return {"status": "backed_up", "memories_url": mem_url, "transcripts_url": tx_url}

    async def _common_s3_columns(self, table: str, url: str, s3: S3Config) -> list[str]:
        """Return ordered columns present in both the live table and the S3 Parquet snapshot."""
        table_desc = parse_json_each_row(
            await self._sessions.query(f"DESCRIBE TABLE {self.db_name}.{table}")
        )
        table_cols = [str(r["name"]) for r in table_desc if r.get("name")]

        s3_desc = parse_json_each_row(
            await self._sessions.query(
                f"DESCRIBE TABLE s3({sql_quote(url)}, {sql_quote(s3.access_key)}, "
                f"{sql_quote(s3.secret_key)}, 'Parquet') "
                f"SETTINGS {_S3_READ_SETTINGS}"
            )
        )
        s3_cols = {str(r["name"]) for r in s3_desc if r.get("name")}
        common = [col for col in table_cols if col in s3_cols]
        if not common:
            raise S3OperationError(
                f"No overlapping columns between {self.db_name}.{table} and snapshot {url}"
            )
        return common

    async def restore_from_s3(self, *, replace: bool = False) -> dict[str, Any]:
        """Restore ``memories`` and ``transcripts`` from Parquet snapshots in S3/RustFS."""
        s3 = self._config.s3
        mem_url = s3.object_url("memories.parquet")
        tx_url = s3.object_url("transcripts.parquet")
        total_start = time.monotonic()

        logger.info("S3 restore (replace=%s): checking endpoint %s", replace, s3.endpoint)
        await asyncio.to_thread(_check_s3_endpoint_sync, s3.endpoint)

        if replace:
            logger.info(
                "S3 restore (replace=True): verifying Parquet snapshots exist before TRUNCATE"
            )
            try:
                mem_count_raw = await self._sessions.query(
                    f"SELECT count() FROM s3({sql_quote(mem_url)}, {sql_quote(s3.access_key)}, "
                    f"{sql_quote(s3.secret_key)}, 'Parquet') "
                    f"SETTINGS {_S3_READ_SETTINGS}",
                    "CSV",
                )
                tx_count_raw = await self._sessions.query(
                    f"SELECT count() FROM s3({sql_quote(tx_url)}, {sql_quote(s3.access_key)}, "
                    f"{sql_quote(s3.secret_key)}, 'Parquet') "
                    f"SETTINGS {_S3_READ_SETTINGS}",
                    "CSV",
                )
                mem_rows = int(mem_count_raw.strip() or "0")
                tx_rows = int(tx_count_raw.strip() or "0")
                logger.info(
                    "S3 restore (replace=True): verified snapshots "
                    "(memories_rows=%d, transcripts_rows=%d)",
                    mem_rows,
                    tx_rows,
                )
            except Exception as exc:
                safe_err = _redact_s3_secrets(str(exc), s3)
                logger.error(
                    "S3 restore aborted before TRUNCATE (snapshot unreadable): %s", safe_err
                )
                raise S3OperationError(
                    f"S3 restore aborted before TRUNCATE (snapshot unreadable): {safe_err}"
                ) from exc

            logger.info(
                "S3 restore (replace=True): truncating %s.memories and %s.transcripts",
                self.db_name,
                self.db_name,
            )
            await self._sessions.query(f"TRUNCATE TABLE {self.db_name}.memories", "CSV")
            await self._sessions.query(f"TRUNCATE TABLE {self.db_name}.transcripts", "CSV")

            try:
                mem_cols = await self._common_s3_columns("memories", mem_url, s3)
                mem_col_list = ", ".join(mem_cols)
                logger.info(
                    "S3 restore (replace): importing %s.memories <- %s", self.db_name, mem_url
                )
                step_start = time.monotonic()
                await self._sessions.query(
                    f"INSERT INTO {self.db_name}.memories ({mem_col_list}) "
                    f"SELECT {mem_col_list} FROM s3({sql_quote(mem_url)}, "
                    f"{sql_quote(s3.access_key)}, {sql_quote(s3.secret_key)}, 'Parquet') "
                    f"SETTINGS {_S3_READ_SETTINGS}",
                    "CSV",
                )
                logger.info(
                    "S3 restore (replace): imported %s.memories in %.2fs",
                    self.db_name,
                    time.monotonic() - step_start,
                )

                tx_cols = await self._common_s3_columns("transcripts", tx_url, s3)
                tx_col_list = ", ".join(tx_cols)
                logger.info(
                    "S3 restore (replace): importing %s.transcripts <- %s", self.db_name, tx_url
                )
                step_start = time.monotonic()
                await self._sessions.query(
                    f"INSERT INTO {self.db_name}.transcripts ({tx_col_list}) "
                    f"SELECT {tx_col_list} FROM s3({sql_quote(tx_url)}, "
                    f"{sql_quote(s3.access_key)}, {sql_quote(s3.secret_key)}, 'Parquet') "
                    f"SETTINGS {_S3_READ_SETTINGS}",
                    "CSV",
                )
                logger.info(
                    "S3 restore (replace): imported %s.transcripts in %.2fs (total %.2fs)",
                    self.db_name,
                    time.monotonic() - step_start,
                    time.monotonic() - total_start,
                )
            except Exception as exc:
                safe_err = _redact_s3_secrets(str(exc), s3)
                logger.error("S3 restore failed: %s", safe_err)
                raise S3OperationError(f"S3 restore failed: {safe_err}") from exc
        else:
            mem_count_sql = f"SELECT count() FROM {self.db_name}.memories"
            tx_count_sql = f"SELECT count() FROM {self.db_name}.transcripts FINAL"
            try:
                mem_before = int((await self._sessions.query(mem_count_sql, "CSV")).strip() or "0")
                tx_before = int((await self._sessions.query(tx_count_sql, "CSV")).strip() or "0")

                mem_cols = await self._common_s3_columns("memories", mem_url, s3)
                mem_col_list = ", ".join(mem_cols)
                mem_select_list = ", ".join(f"s.{col}" for col in mem_cols)
                logger.info(
                    "S3 restore (append/anti-join): importing %s.memories <- %s (local=%d)",
                    self.db_name,
                    mem_url,
                    mem_before,
                )
                step_start = time.monotonic()
                await self._sessions.query(
                    f"INSERT INTO {self.db_name}.memories ({mem_col_list}) "
                    f"SELECT {mem_select_list} "
                    f"FROM s3({sql_quote(mem_url)}, {sql_quote(s3.access_key)}, "
                    f"{sql_quote(s3.secret_key)}, 'Parquet') AS s "
                    f"LEFT ANTI JOIN (SELECT id FROM {self.db_name}.memories) AS m "
                    f"ON s.id = m.id "
                    f"LIMIT 1 BY s.id "
                    f"SETTINGS {_S3_READ_SETTINGS}",
                    "CSV",
                )
                mem_after = int((await self._sessions.query(mem_count_sql, "CSV")).strip() or "0")
                logger.info(
                    "S3 restore (append/anti-join): %s.memories +%d new (total=%d) in %.2fs",
                    self.db_name,
                    mem_after - mem_before,
                    mem_after,
                    time.monotonic() - step_start,
                )

                tx_cols = await self._common_s3_columns("transcripts", tx_url, s3)
                tx_col_list = ", ".join(tx_cols)
                tx_select_list = ", ".join(f"s.{col}" for col in tx_cols)
                logger.info(
                    "S3 restore (append/anti-join): importing %s.transcripts <- %s (local=%d)",
                    self.db_name,
                    tx_url,
                    tx_before,
                )
                step_start = time.monotonic()
                await self._sessions.query(
                    f"INSERT INTO {self.db_name}.transcripts ({tx_col_list}) "
                    f"SELECT {tx_select_list} "
                    f"FROM s3({sql_quote(tx_url)}, {sql_quote(s3.access_key)}, "
                    f"{sql_quote(s3.secret_key)}, 'Parquet') AS s "
                    f"LEFT ANTI JOIN ("
                    f"SELECT source, agent, conversation_id, entry_id "
                    f"FROM {self.db_name}.transcripts FINAL"
                    f") AS t "
                    f"ON s.source = t.source "
                    f"AND s.agent = t.agent "
                    f"AND s.conversation_id = t.conversation_id "
                    f"AND s.entry_id = t.entry_id "
                    f"LIMIT 1 BY s.source, s.agent, s.conversation_id, s.entry_id "
                    f"SETTINGS {_S3_READ_SETTINGS}",
                    "CSV",
                )
                tx_after = int((await self._sessions.query(tx_count_sql, "CSV")).strip() or "0")
                logger.info(
                    "S3 restore (append/anti-join): %s.transcripts +%d new "
                    "(total=%d) in %.2fs (total %.2fs)",
                    self.db_name,
                    tx_after - tx_before,
                    tx_after,
                    time.monotonic() - step_start,
                    time.monotonic() - total_start,
                )
            except Exception as exc:
                safe_err = _redact_s3_secrets(str(exc), s3)
                logger.error("S3 restore failed: %s", safe_err)
                raise S3OperationError(f"S3 restore failed: {safe_err}") from exc

        return {
            "status": "restored",
            "replace": replace,
            "memories_url": mem_url,
            "transcripts_url": tx_url,
        }
