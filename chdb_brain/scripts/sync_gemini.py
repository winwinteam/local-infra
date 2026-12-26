#!/usr/bin/env python3
"""Mirror ~/.gemini/antigravity-cli transcripts & history into chDB Brain.

Zero third-party dependencies (Python 3 stdlib only), so it can run directly on
both the host PC and guest VMs.

Examples:
    # On host PC:
    python3 scripts/sync_gemini.py --source host --url http://127.0.0.1:8765

    # Inside VM (pointing to host PC gateway IP):
    python3 scripts/sync_gemini.py --source vm --url http://<HOST_IP>:8765
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def _normalize_workspace_uri(uri: str) -> str:
    """Normalize a workspace URI or path to a decoded filesystem path."""
    cleaned = uri.strip()
    if cleaned.startswith("file://"):
        cleaned = cleaned[len("file://") :]
    return urllib.parse.unquote(cleaned).rstrip("/")


def _load_workspace_map(gemini_dir: Path) -> dict[str, str]:
    """Load conversation_id -> workspace path from summaries DB and history fallback."""
    workspace_map: dict[str, str] = {}

    db_path = gemini_dir / "conversation_summaries.db"
    if db_path.is_file():
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
            rows = conn.execute(
                "SELECT conversation_id, workspace_uris, project_id FROM conversation_summaries"
            ).fetchall()
            for conv_id, raw_uris, _project_id in rows:
                if not conv_id or not raw_uris:
                    continue
                try:
                    uris = json.loads(raw_uris) if isinstance(raw_uris, str) else raw_uris
                except json.JSONDecodeError:
                    continue
                if isinstance(uris, list) and uris and isinstance(uris[0], str):
                    ws = _normalize_workspace_uri(uris[0])
                    if ws:
                        workspace_map[str(conv_id)] = ws
        except sqlite3.Error as exc:
            print(f"WARN: failed to read {db_path}: {exc}", file=sys.stderr)
        finally:
            if conn is not None:
                conn.close()
    else:
        print(f"WARN: summaries DB not found: {db_path}", file=sys.stderr)

    history_path = gemini_dir / "history.jsonl"
    if history_path.is_file():
        try:
            with history_path.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(rec, dict):
                        continue
                    conv_id = str(rec.get("conversationId") or "").strip()
                    raw_ws = str(rec.get("workspace") or rec.get("cwd") or "").strip()
                    if conv_id and raw_ws and conv_id not in workspace_map:
                        ws = _normalize_workspace_uri(raw_ws)
                        if ws:
                            workspace_map[conv_id] = ws
        except OSError as exc:
            print(f"WARN: failed to read {history_path}: {exc}", file=sys.stderr)

    return workspace_map


def _extract_text(obj: Any, *, allow_json_fallback: bool = True) -> str:
    if isinstance(obj, str):
        return obj
    if isinstance(obj, dict):
        for key in ("text", "content", "message", "prompt", "output"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return val
        return json.dumps(obj, ensure_ascii=False) if allow_json_fallback else ""
    if isinstance(obj, list):
        parts = [_extract_text(item, allow_json_fallback=allow_json_fallback) for item in obj]
        return "\n".join(p for p in parts if p)
    return str(obj)


def _iter_transcript_paths(brain_dir: Path) -> list[Path]:
    """Return one transcript path per conversation, preferring transcript_full.jsonl."""
    selected: list[Path] = []
    for conv_dir in sorted(brain_dir.iterdir()):
        if not conv_dir.is_dir():
            continue
        logs_dir = conv_dir / ".system_generated" / "logs"
        full_path = logs_dir / "transcript_full.jsonl"
        compact_path = logs_dir / "transcript.jsonl"
        if full_path.is_file():
            selected.append(full_path)
        elif compact_path.is_file():
            selected.append(compact_path)
    return selected


def _content_cap_for_role(role: str) -> int:
    """Return max character length stored per transcript row."""
    if role in ("USER_INPUT", "PLANNER_RESPONSE"):
        return 65536
    return 16000


def _collect_brain_transcripts(
    gemini_dir: Path,
    source: str,
    agent: str,
    workspace_map: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    brain_dir = gemini_dir / "brain"
    if not brain_dir.is_dir():
        return rows

    ws_map = workspace_map if workspace_map is not None else _load_workspace_map(gemini_dir)
    for transcript_path in _iter_transcript_paths(brain_dir):
        conv_id = transcript_path.parents[2].name
        mapped_workspace = ws_map.get(conv_id, "")
        try:
            with transcript_path.open("r", encoding="utf-8", errors="replace") as f:
                for idx, line in enumerate(f):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    content = _extract_text(rec, allow_json_fallback=False).strip()
                    if not content:
                        continue
                    role = (
                        str(rec.get("role") or rec.get("type") or "").strip()
                        if isinstance(rec, dict)
                        else "entry"
                    )
                    if not role:
                        continue
                    ts = (
                        str(rec.get("timestamp") or rec.get("created_at") or "")
                        if isinstance(rec, dict)
                        else ""
                    )
                    workspace = mapped_workspace or (
                        str(rec.get("workspace") or "") if isinstance(rec, dict) else ""
                    )
                    cap = _content_cap_for_role(role)
                    rows.append(
                        {
                            "source": source,
                            "agent": agent,
                            "conversation_id": conv_id,
                            "entry_id": f"line-{idx}",
                            "role": role,
                            "workspace": workspace,
                            "content": content[:cap],
                            "timestamp": ts,
                        }
                    )
        except OSError as exc:
            print(f"WARN: skipped {transcript_path}: {exc}", file=sys.stderr)
    return rows


def _collect_history(gemini_dir: Path, source: str, agent: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    history_path = gemini_dir / "history.jsonl"
    if not history_path.is_file():
        return rows

    with history_path.open("r", encoding="utf-8", errors="replace") as f:
        for idx, line in enumerate(f):
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                rec = {"text": line}
            content = _extract_text(rec).strip()
            if not content:
                continue
            digest = hashlib.sha1(f"{idx}:{content}".encode(), usedforsecurity=False).hexdigest()[
                :16
            ]
            ts = str(rec.get("timestamp") or "") if isinstance(rec, dict) else ""
            rows.append(
                {
                    "source": source,
                    "agent": agent,
                    "conversation_id": "history",
                    "entry_id": f"hist-{idx}-{digest}",
                    "role": "user",
                    "workspace": str(rec.get("cwd") or rec.get("workspace") or "")
                    if isinstance(rec, dict)
                    else "",
                    "content": content[:16000],
                    "timestamp": ts,
                }
            )
    return rows


def _post_batch(url: str, rows: list[dict[str, Any]]) -> int:
    payload = json.dumps({"rows": rows}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{url.rstrip('/')}/api/ingest/transcripts",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = json.loads(resp.read().decode("utf-8"))
        return int(body.get("ingested", 0))


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Mirror ~/.gemini/antigravity-cli into chDB Brain."
    )
    parser.add_argument("--source", required=True, help="Origin tag, e.g. 'host' or 'vm'")
    parser.add_argument("--agent", default="agy-cli", help="Agent tag (default: agy-cli)")
    parser.add_argument(
        "--gemini-dir",
        default=str(Path.home() / ".gemini" / "antigravity-cli"),
        help="Path to ~/.gemini/antigravity-cli",
    )
    parser.add_argument("--url", default="http://127.0.0.1:8765", help="chDB Brain base URL")
    parser.add_argument("--batch-size", type=int, default=100, help="Rows per POST batch")
    args = parser.parse_args()

    gemini_dir = Path(args.gemini_dir).expanduser()
    if not gemini_dir.is_dir():
        print(f"ERROR: directory not found: {gemini_dir}", file=sys.stderr)
        sys.exit(1)

    rows = _collect_brain_transcripts(gemini_dir, args.source, args.agent)
    rows.extend(_collect_history(gemini_dir, args.source, args.agent))
    print(
        f"Collected {len(rows)} entries from {gemini_dir} "
        f"(source={args.source}, agent={args.agent})"
    )

    total = 0
    for i in range(0, len(rows), args.batch_size):
        batch = rows[i : i + args.batch_size]
        total += _post_batch(args.url, batch)
    print(f"Ingested {total} rows into {args.url}")


if __name__ == "__main__":
    main()
