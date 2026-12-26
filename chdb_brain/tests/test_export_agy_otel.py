"""Tests for langfuse/scripts/export_agy_otel.sh consolidation bypass."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_SCRIPT = REPO_ROOT / "langfuse" / "scripts" / "export_agy_otel.sh"


def test_export_agy_otel_skips_when_consolidate_active(tmp_path: Path) -> None:
    """CHDB_CONSOLIDATE_ACTIVE=1 must emit {} and exit 0 without requiring .env."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CHDB_CONSOLIDATE_ACTIVE": "1"}
    result = subprocess.run(
        ["bash", str(HOOK_SCRIPT)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert result.stdout.strip() == "{}"
