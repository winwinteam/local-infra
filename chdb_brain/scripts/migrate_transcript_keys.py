#!/usr/bin/env python3
"""Migrate legacy ``line-*`` transcript keys to compaction-safe ``step-*`` keys.

Zero third-party dependencies (Python 3 stdlib only). Defaults to ``--dry-run``.

Usage:
    python3 chdb_brain/scripts/migrate_transcript_keys.py --dry-run
    python3 chdb_brain/scripts/migrate_transcript_keys.py --apply --source host
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import sync_gemini


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """Perform a JSON HTTP request with an explicit timeout."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read().decode("utf-8")
        return json.loads(body) if body.strip() else {}


def _query_sql(base_url: str, sql: str, timeout: int = 60) -> list[dict[str, Any]]:
    """Run a read-only SQL query via the chDB Brain HTTP API."""
    body = _http_json(
        f"{base_url.rstrip('/')}/api/query",
        method="POST",
        payload={"sql": sql},
        timeout=timeout,
    )
    rows = body.get("rows")
    if isinstance(rows, list):
        return rows
    raw = body.get("data", "")
    if isinstance(raw, str):
        return [json.loads(line) for line in raw.splitlines() if line.strip()]
    return []


def _role_counts(base_url: str, agent: str) -> dict[str, int]:
    """Return current transcript row counts grouped by role."""
    sql = (
        "SELECT role, count() AS cnt "
        "FROM brain.transcripts FINAL "
        f"WHERE agent = '{agent}' "
        "GROUP BY role ORDER BY role"
    )
    rows = _query_sql(base_url, sql)
    return {str(r.get("role", "")): int(r.get("cnt", 0)) for r in rows}


def _on_disk_conversations(gemini_dir: Path) -> dict[str, Path]:
    """Map conversation_id -> preferred transcript file path for conversations on disk."""
    brain_dir = gemini_dir / "brain"
    if not brain_dir.is_dir():
        return {}
    return {path.parents[2].name: path for path in sync_gemini._iter_transcript_paths(brain_dir)}


def _expected_step_keys(gemini_dir: Path, source: str, agent: str, conv_id: str) -> set[str]:
    """Compute distinct expected ``step-*`` entry IDs for one conversation after hygiene."""
    rows = sync_gemini._collect_brain_transcripts(
        gemini_dir,
        source,
        agent,
        conversation_ids={conv_id},
    )
    return {str(r["entry_id"]) for r in rows if str(r["entry_id"]).startswith("step-")}


def _legacy_step_counts(base_url: str, agent: str, conv_ids: list[str]) -> dict[str, int]:
    """Query count of ``step-*`` rows per conversation in ``brain.transcripts FINAL``."""
    if not conv_ids:
        return {}
    quoted = ", ".join("'" + cid.replace("'", "\\'") + "'" for cid in conv_ids)
    sql = (
        "SELECT conversation_id, count() AS cnt "
        "FROM brain.transcripts FINAL "
        f"WHERE agent = '{agent}' AND entry_id LIKE 'step-%' "
        f"AND conversation_id IN ({quoted}) "
        "GROUP BY conversation_id"
    )
    rows = _query_sql(base_url, sql)
    return {str(r.get("conversation_id", "")): int(r.get("cnt", 0)) for r in rows}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Migrate legacy line-* transcript keys to composite step-* keys."
    )
    parser.add_argument("--url", default="http://127.0.0.1:8765", help="chDB Brain base URL")
    parser.add_argument("--source", default="host", help="Origin tag (default: host)")
    parser.add_argument("--agent", default="agy-cli", help="Agent tag (default: agy-cli)")
    parser.add_argument(
        "--gemini-dir",
        default=str(Path.home() / ".gemini" / "antigravity-cli"),
        help="Path to ~/.gemini/antigravity-cli",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=20,
        help="Max conversation IDs per batch (default: 20)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Report plan only (default)")
    mode.add_argument("--apply", action="store_true", help="Execute backup and re-sync")
    args = parser.parse_args()

    gemini_dir = Path(args.gemini_dir).expanduser()
    if not gemini_dir.is_dir():
        print(f"ERROR: directory not found: {gemini_dir}", file=sys.stderr)
        sys.exit(1)

    on_disk = _on_disk_conversations(gemini_dir)
    before = _role_counts(args.url, args.agent)
    print(f"Before role counts: {json.dumps(before, sort_keys=True)}")
    print(f"On-disk conversations eligible for re-sync: {len(on_disk)}")

    if not args.apply:
        print("DRY RUN: no backup triggered, no rows ingested or deleted.")
        return

    print("Triggering backup via POST /api/backup ...")
    try:
        backup = _http_json(f"{args.url.rstrip('/')}/api/backup", method="POST", timeout=120)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"ERROR: backup failed, aborting migration: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"Backup complete: {json.dumps(backup)}")

    conv_ids = sorted(on_disk)
    verified: list[str] = []
    mismatched: list[str] = []

    for i in range(0, len(conv_ids), args.batch_size):
        batch_ids = conv_ids[i : i + args.batch_size]
        rows = sync_gemini._collect_brain_transcripts(
            gemini_dir,
            args.source,
            args.agent,
            conversation_ids=set(batch_ids),
        )
        for j in range(0, len(rows), 100):
            sync_gemini._post_batch(args.url, rows[j : j + 100])

        actual_counts = _legacy_step_counts(args.url, args.agent, batch_ids)
        for conv_id in batch_ids:
            expected = len(_expected_step_keys(gemini_dir, args.source, args.agent, conv_id))
            actual = actual_counts.get(conv_id, 0)
            if actual == expected:
                verified.append(conv_id)
            else:
                mismatched.append(f"{conv_id} (expected={expected}, actual={actual})")

    after = _role_counts(args.url, args.agent)
    print(f"Verified re-synced conversations: {len(verified)}")
    if mismatched:
        print(f"WARN: mismatched conversations (skipped delete): {mismatched}", file=sys.stderr)
    print(f"After role counts: {json.dumps(after, sort_keys=True)}")
    print(
        "NOTE: Old line-* deletion requires an admin endpoint or offline ALTER TABLE "
        "on the verified conversation IDs only (leaving gone-source history intact)."
    )


if __name__ == "__main__":
    main()
