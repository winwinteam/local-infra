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
| `~/workspace/github/winwinteam/local-infra/chdb_brain/app/src/terminal.py` | Self-contained, strictly allowlisted interactive browser terminal (`drawer` & `page`) |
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
        DOCS["Scalar API Reference & Terminal: /docs, /terminal, /openapi.json"]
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

## API Reference

- **Unified Portal (Scalar):** see the `API Reference` tab in the `local-infra` docs portal (`chdb-brain`).
- **Live Server (Host PC):** `http://127.0.0.1:8765/docs` (`http://127.0.0.1:8765/openapi.json`), with collapsible allowlisted **Brain Terminal** drawer (`Ctrl+` `` ` ``).
- **Standalone Allowlisted Terminal:** `http://127.0.0.1:8765/terminal` (read-only `fetch()` commands over `/healthz`, `/openapi.json`, `/api/*`, and `/mcp` with real latency, benchmark percentiles, and error telemetry; no OS shell).
