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
import re
import sqlite3
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

CONSOLIDATE_PROJECT = "chdb-consolidate"
CONSOLIDATE_SENTINEL = "[chdb-consolidate]"
_USER_REQUEST_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.DOTALL)


def _strip_user_request_wrapper(text: str) -> str:
    """Extract inner prompt text from <USER_REQUEST>...</USER_REQUEST> if present."""
    match = _USER_REQUEST_RE.search(text)
    return (match.group(1) if match else text).strip()


def resolve_consolidate_project_ids(projects_dir: Path | None = None) -> set[str]:
    """Resolve project IDs matching ``CONSOLIDATE_PROJECT`` from ~/.gemini/config/projects."""
    ids = {CONSOLIDATE_PROJECT}
    config_dir = projects_dir or (Path.home() / ".gemini" / "config" / "projects")
    if not config_dir.is_dir():
        return ids
    for path in sorted(config_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        proj_id = str(data.get("id") or "").strip()
        proj_name = str(data.get("name") or "").strip()
        if proj_id and (proj_id == CONSOLIDATE_PROJECT or proj_name == CONSOLIDATE_PROJECT):
            ids.add(proj_id)
    return ids


def _load_summary_metadata(
    gemini_dir: Path,
) -> tuple[dict[str, str], dict[str, str]]:
    """Load (workspace_map, project_map) from conversation_summaries.db and history fallback."""
    workspace_map: dict[str, str] = {}
    project_map: dict[str, str] = {}

    db_path = gemini_dir / "conversation_summaries.db"
    if db_path.is_file():
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
            rows = conn.execute(
                "SELECT conversation_id, workspace_uris, project_id FROM conversation_summaries"
            ).fetchall()
            for conv_id, raw_uris, project_id in rows:
                if not conv_id:
                    continue
                conv_key = str(conv_id)
                if project_id:
                    project_map[conv_key] = str(project_id).strip()
                if not raw_uris:
                    continue
                try:
                    uris = json.loads(raw_uris) if isinstance(raw_uris, str) else raw_uris
                except json.JSONDecodeError:
                    continue
                if isinstance(uris, list) and uris and isinstance(uris[0], str):
                    ws = _normalize_workspace_uri(uris[0])
                    if ws:
                        workspace_map[conv_key] = ws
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

    return workspace_map, project_map


def _normalize_workspace_uri(uri: str) -> str:
    """Normalize a workspace URI or path to a decoded filesystem path."""
    cleaned = uri.strip()
    if cleaned.startswith("file://"):
        cleaned = cleaned[len("file://") :]
    return urllib.parse.unquote(cleaned).rstrip("/")


def _load_workspace_map(gemini_dir: Path) -> dict[str, str]:
    """Load conversation_id -> workspace path from summaries DB and history fallback."""
    workspace_map, _project_map = _load_summary_metadata(gemini_dir)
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


def _build_entry_id(rec: Any, idx: int, ts: str, role: str) -> str:
    """Build a compaction-safe composite entry_id keyed by step_index and created_at|type."""
    if isinstance(rec, dict) and rec.get("step_index") is not None:
        raw_step = str(rec.get("step_index")).strip()
        try:
            step_n = int(raw_step)
        except ValueError:
            pass
        else:
            rec_created = str(rec.get("created_at") or ts or "").strip()
            rec_type = str(rec.get("type") or role or "").strip()
            digest = hashlib.sha1(
                f"{rec_created}|{rec_type}".encode(), usedforsecurity=False
            ).hexdigest()[:8]
            return f"step-{step_n}-{digest}"
    return f"line-{idx}"


def _collect_brain_transcripts(
    gemini_dir: Path,
    source: str,
    agent: str,
    workspace_map: dict[str, str] | None = None,
    project_map: dict[str, str] | None = None,
    consolidate_project_ids: set[str] | None = None,
    conversation_ids: set[str] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    brain_dir = gemini_dir / "brain"
    if not brain_dir.is_dir():
        return rows

    if workspace_map is None or project_map is None:
        loaded_ws, loaded_proj = _load_summary_metadata(gemini_dir)
        ws_map = workspace_map if workspace_map is not None else loaded_ws
        proj_map = project_map if project_map is not None else loaded_proj
    else:
        ws_map = workspace_map
        proj_map = project_map
    excluded_projects = (
        consolidate_project_ids
        if consolidate_project_ids is not None
        else resolve_consolidate_project_ids()
    )

    for transcript_path in _iter_transcript_paths(brain_dir):
        conv_id = transcript_path.parents[2].name
        if conversation_ids is not None and conv_id not in conversation_ids:
            continue
        conv_project_id = proj_map.get(conv_id, "")
        if conv_project_id and conv_project_id in excluded_projects:
            continue
        mapped_workspace = ws_map.get(conv_id, "")
        conv_rows: list[dict[str, Any]] = []
        seen_first_user_input = False
        excluded_by_sentinel = False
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
                    if not conv_project_id and not seen_first_user_input and role == "USER_INPUT":
                        seen_first_user_input = True
                        inner = _strip_user_request_wrapper(content)
                        if inner.startswith(CONSOLIDATE_SENTINEL):
                            excluded_by_sentinel = True
                            break
                    ts = (
                        str(rec.get("timestamp") or rec.get("created_at") or "")
                        if isinstance(rec, dict)
                        else ""
                    )
                    workspace = mapped_workspace or (
                        str(rec.get("workspace") or "") if isinstance(rec, dict) else ""
                    )
                    cap = _content_cap_for_role(role)
                    entry_id = _build_entry_id(rec, idx, ts, role)
                    conv_rows.append(
                        {
                            "source": source,
                            "agent": agent,
                            "conversation_id": conv_id,
                            "entry_id": entry_id,
                            "role": role,
                            "workspace": workspace,
                            "content": content[:cap],
                            "timestamp": ts,
                        }
                    )
        except OSError as exc:
            print(f"WARN: skipped {transcript_path}: {exc}", file=sys.stderr)
            continue
        if not excluded_by_sentinel:
            rows.extend(conv_rows)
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
    parser.add_argument(
        "--full",
        action="store_true",
        help="Force a full sync (default until incremental checkpointing is enabled).",
    )
    parser.add_argument(
        "--conversation-id",
        action="append",
        dest="conversation_ids",
        default=[],
        help="Limit sync to specific conversation ID(s) (repeatable).",
    )
    args = parser.parse_args()

    gemini_dir = Path(args.gemini_dir).expanduser()
    if not gemini_dir.is_dir():
        print(f"ERROR: directory not found: {gemini_dir}", file=sys.stderr)
        sys.exit(1)

    conv_filter = set(args.conversation_ids) if args.conversation_ids else None
    rows = _collect_brain_transcripts(
        gemini_dir,
        args.source,
        args.agent,
        conversation_ids=conv_filter,
    )
    if conv_filter is None:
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
