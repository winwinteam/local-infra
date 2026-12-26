# Python Style & Formatting (SSOT)

- Treat `pyproject.toml` at the repository root as the **Single Source of Truth (SSOT)** for all Python linting (`ruff check`), Black-compatible formatting (`ruff format`), and Google-style docstrings (`Args:`, `Returns:`, `Raises:`).
- Do **not** override `line-length`, `select`, quote style, or other formatting options with CLI flags (such as `--line-length 88`) that conflict with `pyproject.toml`.
- `.agents/hooks.json` automatically runs `ruff format` (format-only) on `PostToolUse` for `write_file` and `edit_file`.
- Before finishing Python edits, verify with `ruff check` and `ruff format --check` against the repo root `pyproject.toml` so changes match `.pre-commit-config.yaml`.

@[pyproject.toml](pyproject.toml)
