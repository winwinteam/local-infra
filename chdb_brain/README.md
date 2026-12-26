# chDB Brain (`chdb_brain`)

Single-writer **chDB** analytical memory server exposed over **Streamable HTTP MCP** (`/mcp`) and REST (`/api/*`).

Designed to serve **one shared brain** across:
- **Environments:** host PC (`source="host"`) and guest VMs (`source="vm"`)
- **LLM Agents:** `agy-cli`, `claude` (Claude Code), and `codex` (OpenAI Codex)

All agents read and write the same `brain` database (tagged with `source`, `agent`, `workspace`), while a single container on the host PC owns the sole `chdb.session.Session` (`one writer`).

---

## MCP Architecture & Operations

### Block Diagram (MCP Setup & Components)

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
        FASTMCP["/mcp: FastMCP('chdb-brain', stateless_http=True) - 7 brain_* tools"]
        ENGINE["Single-writer asyncio.Lock + chdb.session.Session + _idle_reaper()"]
        DATA["~/workspace/github/winwinteam/local-infra/chdb_brain/data (bind-mounted /data:Z; brain.memories, brain.transcripts)"]
    end

    subgraph Optional["Optional Backup & Mirror Utilities"]
        SYNC["~/workspace/github/winwinteam/local-infra/chdb_brain/scripts/sync_gemini.py"]
        BACKUP["~/workspace/github/winwinteam/local-infra/chdb_brain/scripts/backup_to_rustfs.sh"]
        RUSTFS["RustFS / S3 endpoint (http://127.0.0.1:9100)"]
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
    APP --> FASTMCP
    REST --> ENGINE
    FASTMCP --> ENGINE
    ENGINE --> DATA

    SYNC -->|"POST /api/ingest/transcripts"| REST
    BACKUP -->|"POST /api/backup or /api/restore"| REST
    ENGINE -.->|"Parquet s3() backup/restore"| RUSTFS
```

### Sequence Diagram (Startup, Discovery & Tool Call Operations)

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

---

## Quick Start (Run on Host PC)

```bash
cd chdb_brain
cp .env.example .env
bash scripts/run_chdb_brain.sh
bash scripts/test_chdb_brain.sh
```

- **MCP endpoint (Host PC):** `http://127.0.0.1:8765/mcp`
- **MCP endpoint (from VM):** `http://<HOST_IP>:8765/mcp` (same host IP used for OTEL → Grafana)
- **Health check:** `http://127.0.0.1:8765/healthz`
- **Scalar API Reference (live + terminal drawer):** `http://127.0.0.1:8765/docs` (`/openapi.json`)
- **Interactive Terminal (allowlisted, read-only):** `http://127.0.0.1:8765/terminal`

---

## API Documentation (Scalar — Local, GitHub Pages & Cloudflare)

- **Service Markdown docs:** [docs/architecture.md](docs/architecture.md) (`chdb_brain/docs/` holds pure Markdown documentation, matching `langfuse/docs/`).
- **Live Scalar UI:** `http://127.0.0.1:8765/docs` (`http://127.0.0.1:8765/openapi.json`) — includes a collapsible **Brain Terminal** drawer (`Ctrl+` `` ` ``) with a predefined read-only command dropdown, latency telemetry, benchmarks, and real error demos.
- **Standalone Interactive Terminal:** `http://127.0.0.1:8765/terminal` (browser-only `fetch()` allowlist — zero OS shell, zero `eval`, safe for agentic browsing).
- **Unified Monorepo Portal:** published from root [`docs-portal/`](../docs-portal/) via [`.github/workflows/docs-portal.yml`](../.github/workflows/docs-portal.yml) to both **GitHub Pages** (`https://winwinteam.github.io/local-infra/`) and **Cloudflare Workers Static Assets** (`cf` CLI + Vite plugin).

Build the unified portal locally (no `chdb` runtime required):

```bash
cd ..
uv run --no-project --with pydantic --with starlette --with markdown \
  python3 docs-portal/scripts/build_portal.py --out docs-portal/public
```

Export only `chdb_brain`'s OpenAPI 3.1 spec:

```bash
cd chdb_brain
uv run --no-project --with pydantic --with starlette \
  python3 scripts/build_scalar_docs.py --out ../docs-portal/public/specs --spec-only
```

---

## Connecting Agents (Shared Cross-Provider Memory)

### 1. `agy-cli` (Host PC or VM)
Add `chdb-brain` to your MCP server config (`~/.gemini/config/mcp_config.json`):
```json
{
  "mcpServers": {
    "chdb-brain": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```
*(In the VM, replace `127.0.0.1` with your host PC IP.)*

### 2. Claude Code (`claude`)
```bash
claude mcp add --transport http chdb-brain http://127.0.0.1:8765/mcp
```

### 3. OpenAI Codex (`codex`)
In `~/.codex/config.toml`:
```toml
[mcp_servers.chdb-brain]
url = "http://127.0.0.1:8765/mcp"
```

---

## Exposed MCP Tools

| Tool | Purpose |
| :--- | :--- |
| `brain_remember` | Store a durable memory tagged with `source`, `agent`, `workspace`, `category`, `tags`. |
| `brain_search` | Search shared memories (and optionally mirrored transcripts via `include_transcripts=true`). |
| `brain_recent` | List the most recent memories (filterable by `source`, `agent`, `workspace`). |
| `brain_query` | Run read-only ClickHouse SQL (`SELECT`, `WITH`, `SHOW`, `DESCRIBE`, `EXPLAIN`) — supports chDB table functions (`s3()`, `url()`, `postgresql()`, etc.). |
| `brain_stats` | View memory and transcript counts grouped by `(source, agent)`. |
| `brain_backup` | Export `memories` and `transcripts` as Parquet snapshots to local RustFS/S3. |
| `brain_restore` | Restore `memories` and `transcripts` from Parquet snapshots in RustFS/S3. |

---

## Local S3 Backup & Restore (RustFS — Zero S3 Fees, On-Demand)

RustFS is configured with `restart: "no"` so it stays stopped (`0 MiB` RAM) until you run a backup or restore:

1. One-time setup: copy `rustfs/.env.example` → `rustfs/.env` and add `CHDB_BRAIN_S3_*` from `chdb_brain/.env.example` into `chdb_brain/.env`.
2. Run on-demand backup or restore (automatically starts RustFS, syncs Parquet snapshots to `agent-brain/brains/vin/`, and stops RustFS immediately after):
   ```bash
   cd chdb_brain
   bash scripts/backup_to_rustfs.sh                   # backup
   bash scripts/backup_to_rustfs.sh --restore         # append restore
   bash scripts/backup_to_rustfs.sh --restore-replace # truncate & restore
   ```

---

## Mirroring `~/.gemini` Memory (Host PC & VM)

`scripts/sync_gemini.py` uses Python stdlib only and ingests `transcript.jsonl` + `history.jsonl` idempotently into `brain.transcripts` (`ReplacingMergeTree` keyed by `(source, agent, conversation_id, entry_id)`):

```bash
# On Host PC:
python3 scripts/sync_gemini.py --source host --url http://127.0.0.1:8765

# Inside VM:
python3 scripts/sync_gemini.py --source vm --url http://<HOST_IP>:8765
```
