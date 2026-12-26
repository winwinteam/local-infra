# chDB Brain Architecture

Single-writer **chDB** analytical memory server exposed over **Streamable HTTP MCP** (`/mcp`) and **REST** (`/healthz`, `/api/*`), with live **Scalar** API documentation at `http://127.0.0.1:8765/docs`.

## Modular Package Layout (`app/src/`)

| Module | Pattern / Responsibility |
| :--- | :--- |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/server.py` | Composition root & Starlette app factory (`create_app`) |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/config.py` | Frozen `BrainConfig` and `S3Config` value objects (`from_env`) |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/models.py` | Typed Pydantic v2 request/response DTO schemas |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/session.py` | Single-writer `ChDBSessionManager` with `asyncio.Lock` + idle reaper |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/repository.py` | `BrainRepository` encapsulating ClickHouse DDL & SQL queries |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/service.py` | `BrainService` facade shared by REST and MCP adapters |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/openapi.py` | Docstring-driven OpenAPI 3.1 builder & Scalar HTML renderer |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/rest_api.py` | Starlette REST route adapter |
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/mcp_tools.py` | FastMCP tool registrations (`brain_*`) |

## Block Diagram (MCP Setup & Components)

```mermaid
flowchart TD
    subgraph Client["Client Layer (agy-cli on Host PC)"]
        AGY["agy CLI"]
        MCPCFG["~/.gemini/config/mcp_config.json (chdb-brain -> http://127.0.0.1:8765/mcp)"]
        CACHE["~/.gemini/antigravity-cli/mcp/chdb-brain/*.json (cached tool schemas)"]
        SKILL["~/.gemini/config/skills/chdb-brain-recall/SKILL.md (recall workflow)"]
    end

    subgraph Runtime["Container & Launch Layer (Rootless Podman, network_mode: host)"]
        RUNNER["~/workspace/github/winwinteam/local-infra/chdb_brain/scripts/run_chdb_brain.sh"]
        ENVFILE["~/workspace/github/winwinteam/local-infra/chdb_brain/.env"]
        COMPOSE["~/workspace/github/winwinteam/local-infra/chdb_brain/docker-compose.yaml"]
        DOCKERFILE["~/workspace/github/winwinteam/local-infra/chdb_brain/Dockerfile"]
    end

    subgraph Server["Server & Storage Layer (Container: chdb_brain, Port 8765)"]
        APP["uvicorn ──▶ Starlette ASGI app (~/workspace/github/winwinteam/local-infra/chdb_brain/app/server.py)"]
        REST["REST routes: /healthz, /api/memories, /api/ingest/transcripts, /api/backup, /api/restore"]
        DOCS["Scalar API Reference: /docs, /openapi.json"]
        FASTMCP["/mcp: FastMCP('chdb-brain', stateless_http=True) - 7 brain_* tools"]
        ENGINE["Single-writer asyncio.Lock + chdb.session.Session + _idle_reaper()"]
        DATA["~/workspace/github/winwinteam/local-infra/chdb_brain/data (bind-mounted /data:Z; brain.memories, brain.transcripts)"]
    end

    AGY --> MCPCFG
    AGY --> CACHE
    AGY -.-> SKILL
    AGY -->|"Streamable HTTP POST /mcp"| FASTMCP

    RUNNER --> ENVFILE
    RUNNER --> COMPOSE
    COMPOSE --> DOCKERFILE
    COMPOSE -->|"starts chdb_brain"| APP

    APP --> REST
    APP --> DOCS
    APP --> FASTMCP
    REST --> ENGINE
    FASTMCP --> ENGINE
    ENGINE --> DATA
```

## Sequence Diagram (Startup, Discovery & Tool Call Operations)

```mermaid
sequenceDiagram
    autonumber
    participant Run as run_chdb_brain.sh
    participant Cfg as .env + docker-compose.yaml
    participant Srv as uvicorn / Starlette (~/workspace/github/winwinteam/local-infra/chdb_brain/app/server.py)
    participant DB as chDB Session (~/workspace/github/winwinteam/local-infra/chdb_brain/data)
    participant Agy as agy CLI (~/.gemini/config/mcp_config.json)
    participant Cache as ~/.gemini/antigravity-cli/mcp/chdb-brain/*.json

    Note over Run,DB: Phase 1 - Startup
    Run->>Cfg: Read ~/workspace/github/winwinteam/local-infra/chdb_brain/.env and docker-compose.yaml
    Run->>Srv: Build ~/workspace/github/winwinteam/local-infra/chdb_brain/Dockerfile (if hash changed) and start chdb_brain
    Srv->>DB: Init database brain (brain.memories, brain.transcripts)
    loop Until HTTP 200
        Run->>Srv: GET http://127.0.0.1:8765/healthz
        Srv-->>Run: 200 OK
    end

    Note over Agy,Cache: Phase 2 - MCP Registration & Tool Discovery
    Agy->>Agy: Load chdb-brain URL from ~/.gemini/config/mcp_config.json
    Agy->>Srv: POST http://127.0.0.1:8765/mcp (initialize, tools/list)
    Srv-->>Agy: JSON schemas for 7 brain_* tools
    Agy->>Cache: Save tool schemas as *.json

    Note over Agy,DB: Phase 3 - Runtime Tool Call (guided by ~/.gemini/config/skills/chdb-brain-recall/SKILL.md)
    Agy->>Srv: POST http://127.0.0.1:8765/mcp (tools/call brain_search / brain_query / brain_remember)
    Srv->>Srv: FastMCP routes to tool handler in ~/workspace/github/winwinteam/local-infra/chdb_brain/app/server.py
    Srv->>DB: Acquire _LOCK and run SQL via asyncio.to_thread(chdb.session.Session)
    DB-->>Srv: Query rows / insert confirmation
    Srv-->>Agy: JSON tool result

    Note over Srv,DB: Phase 4 - Idle Memory Reclaim
    Srv->>DB: After CHDB_BRAIN_IDLE_CLOSE_SEC (60s), _idle_reaper() acquires _LOCK and closes Session
    Srv->>Srv: gc.collect() + malloc_trim(0)
```

## WORM & Append-Only Restore Design (`LEFT ANTI JOIN`)

`POST /api/restore` (and MCP `brain_restore`) defaults to **`replace=false`**, implementing an **idempotent, append-only** merge via ClickHouse's `LEFT ANTI JOIN` instead of destructive `TRUNCATE` + reload.

### Why `replace=true` (`TRUNCATE`) Violates WORM & Append-Only Auditability

Running `TRUNCATE TABLE brain.memories; TRUNCATE TABLE brain.transcripts;` before importing Parquet snapshots breaks append-only invariants in three ways:

1. **Destructive overwrite (violates WORM):** Existing rows—including any memories or transcripts written **after** the snapshot was taken—are permanently erased rather than preserved as immutable history.
2. **Broken audit chain:** Rewriting historical table state prevents proving what the database contained before the restore.
3. **Non-atomic failure window:** Even with a pre-`TRUNCATE` snapshot readability check, a mid-transfer failure (network drop or OOM) during the second table import leaves the tables truncated until retried.

### How `LEFT ANTI JOIN` Works

`A LEFT ANTI JOIN B ON A.key = B.key` returns **only the rows from `A` (left) that have no matching key in `B` (right)**.

```mermaid
flowchart LR
    SNAP["Left: S3/RustFS Parquet Snapshot (s3() table function)"]
    LOCAL["Right: Local Key-Only Hash Set (SELECT key FROM brain.*)"]
    JOIN["LEFT ANTI JOIN ON key + LIMIT 1 BY key"]
    DROP["Matching keys dropped (prevents duplicates)"]
    INSERT["Missing keys appended (INSERT INTO brain.*)"]
    KEEP["Local-only rows untouched (no TRUNCATE)"]

    SNAP --> JOIN
    LOCAL --> JOIN
    JOIN -->|"Key exists locally"| DROP
    JOIN -->|"Key missing locally"| INSERT
    LOCAL -.->|"Never erased"| KEEP
```

**Worked Example (`brain.memories`):**

| Stage | Row IDs | Result |
| :--- | :--- | :--- |
| Local table before restore | `{A, C}` | `A` (old), `C` (written after backup) |
| RustFS Parquet snapshot | `{A, B}` | `A` (already local), `B` (missing locally) |
| `LEFT ANTI JOIN` output | `{B}` | `A` is dropped; only missing `B` passes through |
| Local table after 1st restore | `{A, B, C}` | `A` kept once, `B` restored, `C` preserved |
| Local table after 2nd restore | `{A, B, C}` | **0 new rows inserted** (strictly idempotent) |

### Production SQL Queries (`app/src/repository.py`)

`brain.memories` (`MergeTree`, deduplicated by UUID `id`):

```sql
INSERT INTO brain.memories
SELECT s.*
FROM s3('<memories_url>', '<access_key>', '<secret_key>', 'Parquet') AS s
LEFT ANTI JOIN (SELECT id FROM brain.memories) AS m
  ON s.id = m.id
LIMIT 1 BY s.id
SETTINGS s3_retry_attempts = 2, s3_connect_timeout_ms = 2000,
         s3_request_timeout_ms = 15000, s3_max_single_read_retries = 1
```

`brain.transcripts` (`ReplacingMergeTree(ingested_at)`, deduplicated by composite key):

```sql
INSERT INTO brain.transcripts
SELECT s.*
FROM s3('<transcripts_url>', '<access_key>', '<secret_key>', 'Parquet') AS s
LEFT ANTI JOIN (
    SELECT source, agent, conversation_id, entry_id
    FROM brain.transcripts FINAL
) AS t
  ON s.source = t.source
 AND s.agent = t.agent
 AND s.conversation_id = t.conversation_id
 AND s.entry_id = t.entry_id
LIMIT 1 BY s.source, s.agent, s.conversation_id, s.entry_id
SETTINGS s3_retry_attempts = 2, s3_connect_timeout_ms = 2000,
         s3_request_timeout_ms = 15000, s3_max_single_read_retries = 1
```

### ClickHouse / chDB Engineering Properties

- **Compact right-side hash table:** ClickHouse materializes the right side of a hash join in memory. Projecting only key columns (`SELECT id FROM brain.memories` or the 4 transcript key columns) avoids loading `content` / `metadata` into RAM under `CHDB_BRAIN_MAX_QUERY_MEM_BYTES`.
- **No SQL `NULL` pitfall:** Key columns (`id`, `source`, `agent`, `conversation_id`, `entry_id`) are non-nullable `String` / `LowCardinality(String)`, so equality matching is exact.
- **Intra-snapshot deduplication (`LIMIT 1 BY ...`):** `LEFT ANTI JOIN` only compares snapshot rows against *existing* local rows. Adding `LIMIT 1 BY` guarantees duplicate keys inside a single Parquet snapshot are also collapsed to one row.
- **Fail-fast S3 safeguards:**
  - TCP reachability preflight runs *before* acquiring chDB's single-writer lock (`HTTP 503` in milliseconds when RustFS is stopped).
  - Bounded S3 settings (`s3_retry_attempts = 2`) prevent chDB `4.5.1`'s default `500`-retry hang.
  - When `replace=true` is explicitly requested for disaster-recovery resets, both Parquet snapshots are verified readable via `SELECT count() FROM s3(...)` *before* `TRUNCATE TABLE` runs (`HTTP 502` abort if unreadable).
  - S3 credentials are redacted from all error strings before logging or returning JSON, and step-by-step `INFO` logs record exact `append/anti-join` row deltas (`+N new`), totals, and elapsed timings.

### Scope & Future WORM Hardening

`POST /api/backup` currently writes to fixed keys (`memories.parquet` and `transcripts.parquet`) with `s3_truncate_on_insert = 1` for compatibility with `scripts/mirror_to_rustfs.py` and `scripts/rustfs_sql.py`. Full end-to-end WORM compliance can be extended in two follow-up layers:

1. **Immutable snapshot objects in RustFS:** Write each backup under a unique timestamped prefix (e.g., `brains/<user>/snapshots/<iso-utc>/`) and enable S3 Object Lock / bucket versioning.
2. **Append-only audit log (`brain.audit_log`):** Record every backup, restore, and ingest operation (timestamp, action, snapshot URL, before/after row counts, status) in a dedicated never-truncated `MergeTree` table.

## API Reference

- **Operations Runbook:** see [runbook.md](runbook.md) for syncing `~/.gemini` prompt history, checking chDB rows (`brain_stats` / `brain_query.py`), and running RustFS backups.
- **Unified Portal (Scalar):** see the `API Reference` tab in the `local-infra` docs portal (`chdb-brain`).
- **Live Server (Host PC):** `http://127.0.0.1:8765/docs` (`http://127.0.0.1:8765/openapi.json`).
