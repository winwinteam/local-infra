"""Single-writer lifecycle manager for the embedded chDB session."""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import gc
import time
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

import chdb.session as chs

from .config import BrainConfig

_T = TypeVar("_T")


class ChDBSessionManager:
    """Serialize access to a single embedded ``chdb.session.Session``.

    Implements the single-writer gate and optional idle-reaping lifecycle so
    the server keeps idle RAM minimal while remaining thread-safe across
    concurrent async REST and MCP requests.

    Args:
        config: Immutable :class:`BrainConfig` controlling paths, limits, and
            idle auto-close behavior.
        on_init: Optional callback invoked once when the session first opens
            (used to initialize database schema).
    """

    def __init__(
        self,
        config: BrainConfig,
        on_init: Callable[[chs.Session], None] | None = None,
    ) -> None:
        self._config = config
        self._on_init = on_init
        self._session: chs.Session | None = None
        self._last_used: float = 0.0
        self._schema_initialized: bool = False
        self._lock = asyncio.Lock()
        self._reaper_task: asyncio.Task[None] | None = None
        try:
            self._libc: ctypes.CDLL | None = ctypes.CDLL("libc.so.6")
        except OSError:
            self._libc = None

    @property
    def is_open(self) -> bool:
        """Return ``True`` if a chDB session is currently open."""
        return self._session is not None

    def _trim_memory(self) -> None:
        gc.collect()
        if self._libc is not None:
            with contextlib.suppress(Exception):
                self._libc.malloc_trim(0)

    def _apply_low_mem_settings(self, session: chs.Session) -> None:
        cfg = self._config
        spill = cfg.external_spill_bytes
        for stmt in (
            f"SET max_threads = {cfg.max_threads}",
            f"SET max_memory_usage = {cfg.max_query_mem_bytes}",
            "SET max_block_size = 8192",
            f"SET max_bytes_before_external_sort = {spill}",
            f"SET max_bytes_before_external_group_by = {spill}",
            "SET use_uncompressed_cache = 0",
            "SET s3_retry_attempts = 2",
            "SET s3_connect_timeout_ms = 2000",
            "SET s3_request_timeout_ms = 15000",
            "SET s3_max_single_read_retries = 1",
            "SET s3_max_unexpected_write_error_retries = 1",
        ):
            with contextlib.suppress(Exception):
                session.query(stmt, "CSV")

    def _ensure_session_sync(self) -> chs.Session:
        if self._session is None:
            session = chs.Session(self._config.data_dir)
            self._apply_low_mem_settings(session)
            if not self._schema_initialized:
                if self._on_init is not None:
                    self._on_init(session)
                self._schema_initialized = True
            self._session = session
        self._last_used = time.monotonic()
        return self._session

    def _close_session_sync(self) -> None:
        if self._session is not None:
            with contextlib.suppress(Exception):
                self._session.close()
            self._session = None
            self._trim_memory()

    def _query_sync(self, sql: str, fmt: str) -> str:
        session = self._ensure_session_sync()
        return str(session.query(sql, fmt))

    async def query(self, sql: str, fmt: str = "JSONEachRow") -> str:
        """Execute a SQL statement under the single-writer lock.

        Args:
            sql: ClickHouse SQL statement to execute.
            fmt: ClickHouse output format (e.g. ``JSONEachRow``, ``CSV``).

        Returns:
            Raw formatted query output as a string.
        """
        async with self._lock:
            return await asyncio.to_thread(self._query_sync, sql, fmt)

    async def run_locked(self, fn: Callable[[chs.Session], _T]) -> _T:
        """Execute a synchronous callable with direct session access under one lock hold.

        Use this for multi-statement atomic operations (e.g. ``dedup_key`` lookup
        followed by ``INSERT``) because ``self._lock`` is non-reentrant and
        calling :meth:`query` inside a locked section would deadlock.

        Args:
            fn: Synchronous callback receiving the open :class:`chdb.session.Session`.

        Returns:
            The value returned by ``fn``.
        """
        async with self._lock:

            def _invoke() -> _T:
                session = self._ensure_session_sync()
                return fn(session)

            return await asyncio.to_thread(_invoke)

    async def _idle_reaper(self) -> None:
        idle_sec = self._config.idle_close_sec
        if idle_sec <= 0:
            return
        check_interval = max(5, min(15, idle_sec // 2))
        while True:
            await asyncio.sleep(check_interval)
            if self._session is not None and (time.monotonic() - self._last_used) >= idle_sec:
                async with self._lock:
                    if (
                        self._session is not None
                        and (time.monotonic() - self._last_used) >= idle_sec
                    ):
                        await asyncio.to_thread(self._close_session_sync)

    async def startup(self) -> None:
        """Ensure the data directory exists, initialize schema, and start reaper."""
        Path(self._config.data_dir).mkdir(parents=True, exist_ok=True)
        async with self._lock:
            await asyncio.to_thread(self._ensure_session_sync)
            if self._config.idle_close_sec > 0:
                await asyncio.to_thread(self._close_session_sync)
        self._reaper_task = asyncio.create_task(self._idle_reaper())

    async def shutdown(self) -> None:
        """Cancel the idle reaper and close any open chDB session cleanly."""
        if self._reaper_task is not None:
            self._reaper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._reaper_task
            self._reaper_task = None
        async with self._lock:
            await asyncio.to_thread(self._close_session_sync)
