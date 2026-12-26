"""Immutable configuration value objects loaded from environment variables."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

_DB_NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class S3UnavailableError(RuntimeError):
    """Raised when the configured S3/RustFS endpoint cannot be reached."""


class S3OperationError(RuntimeError):
    """Raised when a chDB ``s3()`` backup or restore query fails."""


@dataclass(frozen=True)
class S3Config:
    """Configuration for optional S3/RustFS Parquet backup and restore.

    Attributes:
        endpoint: S3-compatible HTTP endpoint URL (trailing slash stripped).
        bucket: Target bucket name (leading/trailing slashes stripped).
        prefix: Optional key prefix inside the bucket.
        access_key: S3 access key identifier.
        secret_key: S3 secret access key.
    """

    endpoint: str = ""
    bucket: str = ""
    prefix: str = ""
    access_key: str = ""
    secret_key: str = ""

    @property
    def is_configured(self) -> bool:
        """Return ``True`` when all required S3 credentials and targets are set."""
        return bool(self.endpoint and self.bucket and self.access_key and self.secret_key)

    def object_url(self, filename: str) -> str:
        """Build the full S3 object URL for a Parquet snapshot filename.

        Args:
            filename: Snapshot object name (e.g. ``memories.parquet``).

        Returns:
            Full HTTP/S3 object URL.

        Raises:
            ValueError: If S3 backup settings are incomplete.
        """
        if not self.is_configured:
            raise ValueError(
                "S3 backup is not configured. Set CHDB_BRAIN_S3_ENDPOINT, CHDB_BRAIN_S3_BUCKET, "
                "CHDB_BRAIN_S3_ACCESS_KEY, and CHDB_BRAIN_S3_SECRET_KEY in .env."
            )
        parts = [self.endpoint, self.bucket]
        if self.prefix:
            parts.append(self.prefix)
        parts.append(filename)
        return "/".join(parts)


@dataclass(frozen=True)
class BrainConfig:
    """Runtime configuration for the chDB Brain server.

    Attributes:
        listen_ip: Interface IP address Uvicorn binds to.
        port: TCP listening port.
        db_name: ClickHouse/chDB database name (validated identifier).
        data_dir: Filesystem directory holding persistent chDB storage.
        idle_close_sec: Seconds of inactivity before closing the chDB session
            to reclaim memory (``<= 0`` disables idle closing).
        max_threads: ClickHouse ``max_threads`` setting per query.
        max_query_mem_bytes: ClickHouse ``max_memory_usage`` cap per query.
        s3: Optional S3/RustFS snapshot configuration.
    """

    listen_ip: str
    port: int
    db_name: str
    data_dir: str
    idle_close_sec: int = 60
    max_threads: int = 2
    max_query_mem_bytes: int = 256 * 1024 * 1024
    s3: S3Config = field(default_factory=S3Config)

    def __post_init__(self) -> None:
        if not _DB_NAME_PATTERN.fullmatch(self.db_name):
            raise ValueError(f"Invalid CHDB_BRAIN_DB_NAME: {self.db_name!r}")

    @property
    def external_spill_bytes(self) -> int:
        """Threshold in bytes before sorting/aggregation spills to disk."""
        return max(16 * 1024 * 1024, self.max_query_mem_bytes // 4)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> BrainConfig:
        """Construct a :class:`BrainConfig` from environment variables.

        Args:
            env: Optional mapping overriding :data:`os.environ` (useful for tests).

        Returns:
            Validated :class:`BrainConfig` instance.

        Raises:
            KeyError: If a required ``CHDB_BRAIN_*`` variable is missing.
            ValueError: If ``port`` or integer limits are invalid, or ``db_name``
                fails identifier validation.
        """
        source = env if env is not None else os.environ
        s3 = S3Config(
            endpoint=source.get("CHDB_BRAIN_S3_ENDPOINT", "").rstrip("/"),
            bucket=source.get("CHDB_BRAIN_S3_BUCKET", "").strip("/"),
            prefix=source.get("CHDB_BRAIN_S3_PREFIX", "").strip("/"),
            access_key=source.get("CHDB_BRAIN_S3_ACCESS_KEY", ""),
            secret_key=source.get("CHDB_BRAIN_S3_SECRET_KEY", ""),
        )
        return cls(
            listen_ip=source["CHDB_BRAIN_LISTEN_IP"],
            port=int(source["CHDB_BRAIN_PORT"]),
            db_name=source["CHDB_BRAIN_DB_NAME"],
            data_dir=source["CHDB_BRAIN_DATA_DIR"],
            idle_close_sec=int(source.get("CHDB_BRAIN_IDLE_CLOSE_SEC", "60")),
            max_threads=int(source.get("CHDB_BRAIN_MAX_THREADS", "2")),
            max_query_mem_bytes=int(
                source.get("CHDB_BRAIN_MAX_QUERY_MEM_BYTES", str(256 * 1024 * 1024))
            ),
            s3=s3,
        )
