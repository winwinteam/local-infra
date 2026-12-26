# chDB Brain Operations Runbook

Day-to-day operational guide for syncing `~/.gemini` prompt history/transcripts into `chdb_brain`, inspecting row counts and records, and running RustFS S3 backup/restore snapshots.

## 1. Prerequisites, Health & Host Data Mount

> **Single-writer rule:** While the `chdb_brain` container is running, always ingest and query through its HTTP/MCP endpoints (`http://127.0.0.1:8765`). Do **not** open the chDB data directory directly from a second process, or you risk lock contention and corruption.

Check server health (with a live `SELECT 1` probe against chDB):

```bash
curl -s 'http://127.0.0.1:8765/healthz?deep=true' | jq .
```

Verify the active host data directory bind-mounted into the container (`CHDB_BRAIN_HOST_DATA_DIR`, e.g., `~/workspace/chdb_brain/data`):

```bash
podman inspect chdb_brain --format '{{range .Mounts}}{{.Source}} -> {{.Destination}} {{end}}'
```

To move the host data directory elsewhere under `~/`, update `CHDB_BRAIN_HOST_DATA_DIR` in `chdb_brain/.env` (see `.env.example`) and recreate the container with `bash chdb_brain/scripts/run_chdb_brain.sh`.

## 2. Sync `~/.gemini` Prompt History & Transcripts (`sync_gemini.py`)

`chdb_brain/scripts/sync_gemini.py` uses Python 3 stdlib only (no third-party dependencies) and batches entries to `POST /api/ingest/transcripts`.

### Host PC

```bash
python3 chdb_brain/scripts/sync_gemini.py \
  --source host \
  --agent agy-cli \
  --gemini-dir ~/.gemini/antigravity-cli \
  --url http://127.0.0.1:8765
```

### Guest VM

```bash
python3 chdb_brain/scripts/sync_gemini.py \
  --source vm \
  --agent agy-cli \
  --gemini-dir ~/.gemini/antigravity-cli \
  --url http://<HOST_IP>:8765
```

### What Gets Ingested & Idempotency

| Source File | `conversation_id` | `role` | `entry_id` |
| :--- | :--- | :--- | :--- |
| `~/.gemini/antigravity-cli/history.jsonl` | `history` | `user` | `hist-<idx>-<sha1>` |
| `~/.gemini/antigravity-cli/brain/*/.system_generated/logs/transcript.jsonl` | `<conversation-uuid>` | Entry `role` / `type` | `line-<idx>` |

`brain.transcripts` uses `ReplacingMergeTree(ingested_at)` keyed by `(source, agent, conversation_id, entry_id)`. Re-running `sync_gemini.py` is safe and idempotent—always query with **`FINAL`** to read deduplicated rows.

## 3. Check chDB Rows & Counts

> **Note:** `/api/stats` is **not** a REST endpoint in `chdb_brain` (calling it returns `404 Not Found`). Use the MCP `brain_stats` tool or `brain_query` SQL instead.

### Option A — `brain_query.py --tool brain_stats` (Recommended)

```bash
python3 chdb_brain/scripts/brain_query.py --tool brain_stats
```

### Option B — Direct MCP `curl` (`brain_stats`)

```bash
curl -s http://127.0.0.1:8765/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"brain_stats","arguments":{}}}' \
  | sed -n 's/^data: //p' | jq -r '.result.content[0].text' | jq .
```

### Option C — Read-Only ClickHouse SQL via `brain_query.py`

Exact deduplicated row counts for both tables:

```bash
python3 chdb_brain/scripts/brain_query.py \
  "SELECT 'brain.memories' AS table_name, count() AS rows FROM brain.memories UNION ALL SELECT 'brain.transcripts FINAL', count() FROM brain.transcripts FINAL"
```

Transcript breakdown by `(source, agent, role)` and distinct conversations:

```bash
python3 chdb_brain/scripts/brain_query.py \
  "SELECT source, agent, role, count() AS rows, uniqExact(conversation_id) AS conversations FROM brain.transcripts FINAL GROUP BY source, agent, role ORDER BY rows DESC"
```

Latest synced prompt history entries (`history.jsonl`):

```bash
python3 chdb_brain/scripts/brain_query.py \
  "SELECT entry_id, workspace, substring(content, 1, 120) AS prompt_preview, timestamp, ingested_at FROM brain.transcripts FINAL WHERE conversation_id = 'history' ORDER BY ingested_at DESC LIMIT 10"
```

Case-insensitive keyword search across transcripts:

```bash
python3 chdb_brain/scripts/brain_query.py \
  "SELECT conversation_id, entry_id, role, substring(content, 1, 120) AS preview, timestamp FROM brain.transcripts FINAL WHERE positionCaseInsensitive(content, 'KEDA') > 0 ORDER BY ingested_at DESC LIMIT 10"
```

### Option D — Interactive Marimo Explorer

Launch the explorer in **Live MCP mode** (safe while the container is running):

```bash
uv run --with marimo,pandas,altair marimo run --watch chdb_brain/scripts/marimo_visualize_chdb.py
```

## 4. Backup & Restore Snapshot (RustFS)

Run on-demand S3 Parquet backup or restore (starts RustFS only for the operation and stops it afterwards):

```bash
bash chdb_brain/scripts/backup_to_rustfs.sh                   # backup snapshots to RustFS
bash chdb_brain/scripts/backup_to_rustfs.sh --restore         # idempotent append-only restore (default)
bash chdb_brain/scripts/backup_to_rustfs.sh --restore-replace # truncate & restore (disaster recovery)
```

For details on the `LEFT ANTI JOIN` append-only restore design and fail-fast S3 safeguards, see [architecture.md](architecture.md).
