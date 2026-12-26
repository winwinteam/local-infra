#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCK_FILE="${XDG_RUNTIME_DIR:-/tmp}/chdb_consolidate.lock"

exec 9>"$LOCK_FILE"
flock -n 9 || exit 0

python3 "${SCRIPT_DIR}/sync_gemini.py" "$@" || true
python3 "${SCRIPT_DIR}/consolidate_memories.py" "$@"

# Orphan sweep: clean any leftover chdb-consolidate sessions by explicit IDs only
python3 - <<'PY'
import json
import sqlite3
import shutil
import subprocess
from pathlib import Path

gemini_dir = Path.home() / ".gemini"
projects_dir = gemini_dir / "config" / "projects"
project_id = "chdb-consolidate"
if projects_dir.is_dir():
    for path in sorted(projects_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if isinstance(data, dict) and (
            data.get("id") == "chdb-consolidate" or data.get("name") == "chdb-consolidate"
        ):
            project_id = str(data.get("id") or "chdb-consolidate")
            break

db_path = gemini_dir / "antigravity-cli" / "conversation_summaries.db"
if not db_path.exists():
    raise SystemExit(0)

try:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
    ids = [
        str(row[0])
        for row in conn.execute(
            "SELECT conversation_id FROM conversation_summaries WHERE project_id = ?",
            (project_id,),
        ).fetchall()
        if row[0]
    ]
    conn.close()
except sqlite3.Error:
    raise SystemExit(0)

if ids:
    subprocess.run(
        ["agy", "conversations", "clean", "--yes", *ids],
        capture_output=True,
        text=True,
        check=False,
    )
    brain_root = gemini_dir / "antigravity-cli" / "brain"
    for cid in ids:
        target = brain_root / cid
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
PY
