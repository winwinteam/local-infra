# Python Style & Formatting (SSOT)

- Treat `pyproject.toml` at the repository root as the **Single Source of Truth (SSOT)** for all Python linting (`ruff check`), Black-compatible formatting (`ruff format`), and Google-style docstrings (`Args:`, `Returns:`, `Raises:`).
- Do **not** override `line-length`, `select`, quote style, or other formatting options with CLI flags (such as `--line-length 88`) that conflict with `pyproject.toml`.
- `.agents/hooks.json` automatically runs `ruff format` (format-only) on `PostToolUse` for `write_file` and `edit_file`.
- Before finishing Python edits, verify with `ruff check` and `ruff format --check` against the repo root `pyproject.toml` so changes match `.pre-commit-config.yaml`.

@[pyproject.toml](pyproject.toml)

# Memory Consolidation (`agy --project`)

- **Dedicated project:** Sleep-time consolidation (`consolidate_memories.py`) MUST run with `agy --project chdb-consolidate` (never `default-cli-project` or an active repo project).
- **Bootstrap (do NOT use `--new-project`):** Empirically verified (`agy` CLI) that `--new-project` ignores `--project` and creates a random-UUID project named after CWD, while `--project <missing>` silently falls back to `default-cli-project` (exit 0). Bootstrap by provisioning `~/.gemini/config/projects/chdb-consolidate.json` (`{"id": "chdb-consolidate", "name": "chdb-consolidate", "projectResources": {}}`), and still resolve `id` dynamically from `~/.gemini/config/projects/*.json` as defense-in-depth.
- **Sync exclusion:** `sync_gemini.py` MUST skip conversations whose `conversation_summaries.project_id` matches the consolidation project ID (with first-`USER_INPUT` `startswith("[chdb-consolidate]")` as fallback when SQLite is unavailable; never substring-match `[chdb-consolidate]`).
- **No interactive work:** Never use `--project chdb-consolidate` for interactive coding or design sessions; sessions in this project are excluded from `brain.transcripts` and `brain.memories`.
- **Isolation pairing:** Always pair `--project chdb-consolidate` with `CHDB_CONSOLIDATE_ACTIVE=1` (once wired in `export_agy_otel.sh`, exits early with `{}`), `--disable-slash-commands`, and print-mode MCP/tool isolation. Note: `agy --print` loads ~50 default tools (~19.9K base input tokens, cached to ~2.2K + 17.7K cache read).
- **Retention:** `agy conversations clean` has **no `--project` flag**. Prune ephemeral consolidation sessions strictly by explicit IDs queried from `conversation_summaries.db` for the consolidation `project_id` (`agy conversations clean --yes <id...>`), never blind `--older-than`.
