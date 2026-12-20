#!/usr/bin/env bash
# ==============================================================================
# run_mariomo_visualize_chdb.sh
# Launch the interactive marimo notebook (mariomo_visualize_chdb.py) for chdb_brain.
# ==============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)"
NOTEBOOK_PATH="${SCRIPT_DIR}/mariomo_visualize_chdb.py"

if ! command -v uv >/dev/null 2>&1; then
    echo "[ERROR] 'uv' is required but was not found in PATH." >&2
    exit 1
fi

if [ ! -f "$NOTEBOOK_PATH" ]; then
    echo "[ERROR] Notebook not found: $NOTEBOOK_PATH" >&2
    exit 1
fi

MARIMO_CMD="edit"
WITH_PKGS="marimo>=0.10.0,pandas>=2.0.0,altair>=5.0.0"
EXTRA_ARGS=()

while [ $# -gt 0 ]; do
    case "$1" in
        --run)
            MARIMO_CMD="run"
            shift
            ;;
        --edit)
            MARIMO_CMD="edit"
            shift
            ;;
        --direct)
            WITH_PKGS="${WITH_PKGS},chdb"
            shift
            ;;
        -h|--help)
            cat <<'EOF'
Usage: run_mariomo_visualize_chdb.sh [OPTIONS] [-- MARIMO_ARGS...]

Options:
  --edit     Launch in marimo edit mode (default)
  --run      Launch in read-only marimo app mode
  --direct   Include 'chdb' dependency for Direct chDB Data Dir mode
  -h, --help Show this help message

Any additional arguments (e.g. --port 2718 --host 0.0.0.0) are passed to marimo.
EOF
            exit 0
            ;;
        --)
            shift
            EXTRA_ARGS+=("$@")
            break
            ;;
        *)
            EXTRA_ARGS+=("$1")
            shift
            ;;
    esac
done

exec uv run --with "$WITH_PKGS" marimo "$MARIMO_CMD" --watch "$NOTEBOOK_PATH" "${EXTRA_ARGS[@]}"
