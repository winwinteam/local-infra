"""Self-contained, strictly allowlisted interactive terminal for chDB Brain.

Provides a Stripe-Shell-style browser terminal (Option 1) that executes only
predefined read-only commands via ``fetch()`` against the server's existing
``/healthz``, ``/openapi.json``, ``/api/*``, and ``/mcp`` endpoints.

- Zero OS shell access, zero ``eval``, zero arbitrary URLs or SQL.
- Uses Python stdlib only so static OpenAPI/Scalar builds never require
  ``chdb`` or ``mcp``.
"""

from __future__ import annotations

import html
from typing import Literal

__all__ = ["render_terminal_page", "render_terminal_widget"]

_TERMINAL_CSS = """
.chdb-term-root,
.chdb-term-root *,
.chdb-term-fab,
.chdb-term-fab * {
  box-sizing: border-box;
}

.chdb-term-fab {
  position: fixed;
  right: 20px;
  bottom: 20px;
  z-index: 9998;
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  border: 1px solid #30363d;
  border-radius: 999px;
  background: #0d1117;
  color: #e6edf3;
  font: 600 13px/1 ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  cursor: pointer;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  transition: border-color 0.15s ease, transform 0.15s ease, background 0.15s ease;
}

.chdb-term-fab:hover {
  border-color: #58a6ff;
  background: #161b22;
  transform: translateY(-1px);
}

.chdb-term-fab-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #3fb950;
  box-shadow: 0 0 0 3px rgba(63, 185, 80, 0.2);
}

.chdb-term-root {
  display: flex;
  flex-direction: column;
  background: #0d1117;
  color: #e6edf3;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "Liberation Mono", monospace;
  font-size: 12.5px;
  line-height: 1.5;
}

.chdb-term-drawer {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  height: 360px;
  z-index: 9999;
  border-top: 1px solid #30363d;
  box-shadow: 0 -10px 30px rgba(0, 0, 0, 0.55);
  transform: translateY(105%);
  opacity: 0;
  pointer-events: none;
  transition: transform 0.18s ease, opacity 0.18s ease, height 0.15s ease;
}

.chdb-term-drawer.chdb-term-open {
  transform: translateY(0);
  opacity: 1;
  pointer-events: auto;
}

.chdb-term-drawer.chdb-term-expanded {
  height: min(78vh, 720px);
}

.chdb-term-page {
  width: 100%;
  height: 100vh;
}

.chdb-term-header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 14px;
  background: #161b22;
  border-bottom: 1px solid #30363d;
  flex-shrink: 0;
}

.chdb-term-title-group {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.chdb-term-title {
  font-weight: 700;
  color: #f0f6fc;
  white-space: nowrap;
}

.chdb-term-origin {
  color: #8b949e;
  font-size: 11.5px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chdb-term-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid #30363d;
  background: #0d1117;
  color: #8b949e;
  font-size: 11px;
  white-space: nowrap;
}

.chdb-term-badge.chdb-term-ok {
  border-color: rgba(63, 185, 80, 0.45);
  color: #3fb950;
}

.chdb-term-badge.chdb-term-warn {
  border-color: rgba(210, 153, 34, 0.45);
  color: #d29922;
}

.chdb-term-badge.chdb-term-err {
  border-color: rgba(248, 81, 73, 0.5);
  color: #f85149;
}

.chdb-term-header-actions {
  display: flex;
  align-items: center;
  gap: 6px;
}

.chdb-term-btn,
.chdb-term-link {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 4px 9px;
  border: 1px solid #30363d;
  border-radius: 6px;
  background: #21262d;
  color: #c9d1d9;
  font: 500 11.5px/1.2 ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  text-decoration: none;
  cursor: pointer;
  white-space: nowrap;
}

.chdb-term-btn:hover,
.chdb-term-link:hover {
  border-color: #8b949e;
  background: #30363d;
  color: #f0f6fc;
}

.chdb-term-btn-primary {
  border-color: #2ea043;
  background: #238636;
  color: #ffffff;
}

.chdb-term-btn-primary:hover {
  border-color: #3fb950;
  background: #2ea043;
  color: #ffffff;
}

.chdb-term-toolbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  padding: 8px 14px;
  background: #0d1117;
  border-bottom: 1px solid #21262d;
  flex-shrink: 0;
}

.chdb-term-select {
  flex: 1 1 280px;
  min-width: 200px;
  max-width: 520px;
  padding: 5px 8px;
  border: 1px solid #30363d;
  border-radius: 6px;
  background: #161b22;
  color: #e6edf3;
  font: 12px/1.3 ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.chdb-term-select:focus {
  outline: none;
  border-color: #58a6ff;
}

.chdb-term-output {
  flex: 1 1 auto;
  overflow-y: auto;
  padding: 12px 14px;
  margin: 0;
  background: #0d1117;
}

.chdb-term-line {
  white-space: pre-wrap;
  word-break: break-word;
  margin: 0 0 2px 0;
}

.chdb-term-banner {
  color: #79c0ff;
}

.chdb-term-cmd {
  margin-top: 8px;
  color: #f0f6fc;
  font-weight: 600;
}

.chdb-term-prompt-tag {
  color: #3fb950;
  font-weight: 700;
}

.chdb-term-meta {
  color: #8b949e;
  font-size: 11.5px;
  margin-bottom: 4px;
}

.chdb-term-ok-text {
  color: #3fb950;
}

.chdb-term-info-text {
  color: #c9d1d9;
}

.chdb-term-dim-text {
  color: #8b949e;
}

.chdb-term-warn-text {
  color: #d29922;
}

.chdb-term-err-text {
  color: #f85149;
}

.chdb-term-json {
  margin: 2px 0 8px 0;
  padding: 8px 10px;
  border-left: 2px solid #30363d;
  border-radius: 0 6px 6px 0;
  background: #161b22;
  color: #c9d1d9;
  font-family: inherit;
  font-size: 12px;
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-x: auto;
}

.chdb-term-json.chdb-term-err-box {
  border-left-color: #f85149;
  background: rgba(248, 81, 73, 0.08);
  color: #ffa198;
}

.chdb-term-json.chdb-term-ok-box {
  border-left-color: #3fb950;
}

.chdb-term-help-group {
  margin: 8px 0 4px 0;
  color: #79c0ff;
  font-weight: 700;
}

.chdb-term-help-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
  margin: 2px 0;
}

.chdb-term-help-cmd {
  display: inline-block;
  padding: 1px 6px;
  border: 1px solid #30363d;
  border-radius: 4px;
  background: #161b22;
  color: #58a6ff;
  font: inherit;
  cursor: pointer;
}

.chdb-term-help-cmd:hover {
  border-color: #58a6ff;
  background: rgba(88, 166, 255, 0.14);
}

.chdb-term-input-row {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 9px 14px;
  background: #161b22;
  border-top: 1px solid #30363d;
  flex-shrink: 0;
}

.chdb-term-input {
  flex: 1 1 auto;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: #f0f6fc;
  font: 13px/1.4 ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.chdb-term-input::placeholder {
  color: #6e7681;
}

.chdb-term-hint {
  color: #6e7681;
  font-size: 11px;
  white-space: nowrap;
}

@media (max-width: 640px) {
  .chdb-term-hint {
    display: none;
  }
  .chdb-term-origin {
    display: none;
  }
}
"""

_TERMINAL_JS = r"""
(function () {
  "use strict";

  const root = document.getElementById("chdb-term-root");
  if (!root || root.dataset.initialized === "1") {
    return;
  }
  root.dataset.initialized = "1";

  const MODE = root.dataset.mode || "drawer";
  const CONFIGURED_BASE = (root.dataset.apiBase || "").replace(/\/+$/, "");
  const API_BASE = CONFIGURED_BASE || window.location.origin;

  const fab = document.getElementById("chdb-term-fab");
  const originEl = document.getElementById("chdb-term-origin");
  const badgeEl = document.getElementById("chdb-term-badge");
  const selectEl = document.getElementById("chdb-term-select");
  const runBtn = document.getElementById("chdb-term-run");
  const clearBtn = document.getElementById("chdb-term-clear");
  const expandBtn = document.getElementById("chdb-term-expand");
  const closeBtn = document.getElementById("chdb-term-close");
  const outputEl = document.getElementById("chdb-term-output");
  const inputEl = document.getElementById("chdb-term-input");

  if (originEl) {
    originEl.textContent = API_BASE;
  }

  const COMMAND_LIST = Object.freeze([
    Object.freeze({
      group: "System & Health",
      cmd: "health",
      desc: "Shallow health check (GET /healthz?deep=false)"
    }),
    Object.freeze({
      group: "System & Health",
      cmd: "health --deep",
      desc: "Deep chDB SQL SELECT 1 probe (GET /healthz?deep=true)"
    }),
    Object.freeze({
      group: "System & Health",
      cmd: "openapi",
      desc: "Inspect OpenAPI 3.1 metadata, servers, and paths"
    }),
    Object.freeze({
      group: "Memories (Read-Only)",
      cmd: "memories recent --limit 5",
      desc: "List latest memories (optional --limit 1..50)"
    }),
    Object.freeze({
      group: "Memories (Read-Only)",
      cmd: "memories search smoke",
      desc: "Search memories by keyword (supports --transcripts, --limit 1..50)"
    }),
    Object.freeze({
      group: "Memories (Read-Only)",
      cmd: "memories summary",
      desc: "Summarize up to 200 recent memories by source and agent"
    }),
    Object.freeze({
      group: "chDB & MCP (Read-Only)",
      cmd: "mcp ping",
      desc: "JSON-RPC initialize handshake on POST /mcp"
    }),
    Object.freeze({
      group: "chDB & MCP (Read-Only)",
      cmd: "mcp tools",
      desc: "List all registered MCP tools via POST /mcp tools/list"
    }),
    Object.freeze({
      group: "chDB & MCP (Read-Only)",
      cmd: "chdb stats",
      desc: "Call brain_stats for memory & transcript row counts"
    }),
    Object.freeze({
      group: "chDB & MCP (Read-Only)",
      cmd: "chdb tables",
      desc: "Call brain_query with SHOW TABLES FROM brain"
    }),
    Object.freeze({
      group: "chDB & MCP (Read-Only)",
      cmd: "chdb version",
      desc: "Call brain_query for chDB version, database, and server time"
    }),
    Object.freeze({
      group: "Performance & Benchmarks",
      cmd: "bench health --n 5",
      desc: "Measure N sequential GET /healthz?deep=false calls (1..20)"
    }),
    Object.freeze({
      group: "Performance & Benchmarks",
      cmd: "bench health --deep --n 3",
      desc: "Measure cold vs warm GET /healthz?deep=true probes (1..10)"
    }),
    Object.freeze({
      group: "Performance & Benchmarks",
      cmd: "bench memories --n 5",
      desc: "Measure N sequential GET /api/memories?limit=20 calls (1..10)"
    }),
    Object.freeze({
      group: "Error Demos (Zero Mutation)",
      cmd: "error 400",
      desc: "Trigger real HTTP 400 via POST /api/memories with empty content"
    }),
    Object.freeze({
      group: "Error Demos (Zero Mutation)",
      cmd: "error 404",
      desc: "Trigger real HTTP 404 via GET /api/does-not-exist"
    }),
    Object.freeze({
      group: "Error Demos (Zero Mutation)",
      cmd: "error sql-guard",
      desc: "Trigger real read-only SQL guard rejection via brain_query"
    }),
    Object.freeze({
      group: "Utilities",
      cmd: "help",
      desc: "Show clickable allowlisted command reference"
    }),
    Object.freeze({
      group: "Utilities",
      cmd: "clear",
      desc: "Clear terminal output"
    })
  ]);

  const AUTOCOMPLETE_CMDS = Object.freeze([
    "health",
    "health --deep",
    "openapi",
    "memories recent",
    "memories recent --limit 5",
    "memories search smoke",
    "memories search smoke --transcripts --limit 10",
    "memories summary",
    "mcp ping",
    "mcp tools",
    "chdb stats",
    "chdb tables",
    "chdb version",
    "bench health",
    "bench health --n 5",
    "bench health --deep --n 3",
    "bench memories --n 5",
    "error 400",
    "error 404",
    "error sql-guard",
    "help",
    "clear"
  ]);

  const history = [];
  let historyIdx = -1;
  let running = false;

  function populateDropdown() {
    if (!selectEl) {
      return;
    }
    const groups = new Map();
    for (const item of COMMAND_LIST) {
      if (!groups.has(item.group)) {
        groups.set(item.group, []);
      }
      groups.get(item.group).push(item);
    }
    while (selectEl.firstChild) {
      selectEl.removeChild(selectEl.firstChild);
    }
    const placeholder = document.createElement("option");
    placeholder.value = "";
    placeholder.textContent = "Pick a predefined command...";
    selectEl.appendChild(placeholder);

    for (const [groupName, items] of groups.entries()) {
      const optgroup = document.createElement("optgroup");
      optgroup.label = groupName;
      for (const item of items) {
        const option = document.createElement("option");
        option.value = item.cmd;
        option.textContent = item.cmd + "  —  " + item.desc;
        optgroup.appendChild(option);
      }
      selectEl.appendChild(optgroup);
    }
  }

  function formatBytes(bytes) {
    if (bytes < 1024) {
      return bytes + " B";
    }
    if (bytes < 1024 * 1024) {
      return (bytes / 1024).toFixed(1) + " KB";
    }
    return (bytes / (1024 * 1024)).toFixed(2) + " MB";
  }

  function byteLength(text) {
    if (typeof TextEncoder !== "undefined") {
      return new TextEncoder().encode(text).length;
    }
    return text.length;
  }

  function setBadge(label, state) {
    if (!badgeEl) {
      return;
    }
    badgeEl.textContent = label;
    badgeEl.className = "chdb-term-badge";
    if (state === "ok") {
      badgeEl.classList.add("chdb-term-ok");
    } else if (state === "warn") {
      badgeEl.classList.add("chdb-term-warn");
    } else if (state === "err") {
      badgeEl.classList.add("chdb-term-err");
    }
  }

  function scrollBottom() {
    outputEl.scrollTop = outputEl.scrollHeight;
  }

  function appendLine(text, className) {
    const div = document.createElement("div");
    div.className = "chdb-term-line " + (className || "chdb-term-info-text");
    div.textContent = text;
    outputEl.appendChild(div);
    scrollBottom();
    return div;
  }

  function appendCommandEcho(rawCmd) {
    const div = document.createElement("div");
    div.className = "chdb-term-line chdb-term-cmd";
    const prompt = document.createElement("span");
    prompt.className = "chdb-term-prompt-tag";
    prompt.textContent = "brain@chdb:~$ ";
    const text = document.createElement("span");
    text.textContent = rawCmd;
    div.appendChild(prompt);
    div.appendChild(text);
    outputEl.appendChild(div);
    scrollBottom();
  }

  function appendBox(text, variant) {
    const pre = document.createElement("pre");
    pre.className = "chdb-term-json";
    if (variant === "ok") {
      pre.classList.add("chdb-term-ok-box");
    } else if (variant === "err") {
      pre.classList.add("chdb-term-err-box");
    }
    pre.textContent = text;
    outputEl.appendChild(pre);
    scrollBottom();
  }

  function appendTelemetry(method, path, status, statusText, ms, bytes, isError) {
    const state = isError ? "err" : (status >= 200 && status < 300 ? "ok" : "warn");
    const statusLabel = status > 0
      ? status + (statusText ? " " + statusText : "")
      : "NETWORK ERROR";
    const lineText =
      method + " " + path + "  ->  " + statusLabel +
      "  ·  " + ms.toFixed(1) + " ms  ·  " + formatBytes(bytes);
    const colorCls = state === "ok"
      ? "chdb-term-ok-text"
      : (state === "err" ? "chdb-term-err-text" : "chdb-term-warn-text");
    const div = appendLine(lineText, "chdb-term-meta " + colorCls);
    setBadge(statusLabel + " · " + ms.toFixed(1) + " ms · " + formatBytes(bytes), state);
    return div;
  }

  function prettyJsonOrText(raw) {
    try {
      return JSON.stringify(JSON.parse(raw), null, 2);
    } catch (_err) {
      return raw || "(empty response body)";
    }
  }

  function parseMcpPayload(rawText) {
    const lines = rawText.split(/\r?\n/);
    const dataLines = [];
    for (const line of lines) {
      if (line.startsWith("data:")) {
        const chunk = line.slice(5).trim();
        if (chunk && chunk !== "[DONE]") {
          dataLines.push(chunk);
        }
      }
    }
    if (dataLines.length > 0) {
      const candidate = dataLines[dataLines.length - 1];
      return JSON.parse(candidate);
    }
    return JSON.parse(rawText);
  }

  async function timedFetch(path, options) {
    const url = API_BASE + path;
    const t0 = performance.now();
    try {
      const res = await fetch(url, Object.assign({ cache: "no-store" }, options || {}));
      const rawText = await res.text();
      const ms = performance.now() - t0;
      return {
        ok: res.ok,
        status: res.status,
        statusText: res.statusText || "",
        rawText: rawText,
        bytes: byteLength(rawText),
        ms: ms,
        contentType: res.headers.get("content-type") || "",
        networkError: null
      };
    } catch (err) {
      const ms = performance.now() - t0;
      return {
        ok: false,
        status: 0,
        statusText: "FETCH_ERROR",
        rawText: String(err && err.message ? err.message : err),
        bytes: 0,
        ms: ms,
        contentType: "",
        networkError: err
      };
    }
  }

  async function callMcp(rpcPayload) {
    return timedFetch("/mcp", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream"
      },
      body: JSON.stringify(rpcPayload)
    });
  }

  function extractMcpText(resultObj) {
    if (!resultObj || !Array.isArray(resultObj.content)) {
      return JSON.stringify(resultObj, null, 2);
    }
    const parts = resultObj.content.map(function (entry) {
      if (entry && typeof entry.text === "string") {
        return entry.text;
      }
      return JSON.stringify(entry, null, 2);
    });
    return parts.join("\n");
  }

  function clampInt(raw, fallback, minVal, maxVal) {
    if (raw === undefined || raw === null || raw === "") {
      return { value: fallback, error: null };
    }
    if (!/^\d+$/.test(String(raw))) {
      return { value: null, error: "Expected positive integer, got: " + raw };
    }
    const parsed = parseInt(String(raw), 10);
    if (Number.isNaN(parsed)) {
      return { value: null, error: "Invalid integer: " + raw };
    }
    return { value: Math.max(minVal, Math.min(parsed, maxVal)), error: null };
  }

  function tokenize(input) {
    const tokens = [];
    const re = /"([^"]*)"|'([^']*)'|(\S+)/g;
    let match;
    while ((match = re.exec(input)) !== null) {
      if (match[1] !== undefined) {
        tokens.push(match[1]);
      } else if (match[2] !== undefined) {
        tokens.push(match[2]);
      } else {
        tokens.push(match[3]);
      }
    }
    return tokens;
  }

  function percentile(sorted, p) {
    if (sorted.length === 0) {
      return 0;
    }
    const idx = Math.ceil((p / 100) * sorted.length) - 1;
    return sorted[Math.max(0, Math.min(idx, sorted.length - 1))];
  }

  function asciiBar(ms, maxMs) {
    const width = 18;
    const ratio = maxMs > 0 ? Math.min(1, ms / maxMs) : 0;
    const filled = Math.max(1, Math.round(ratio * width));
    return "#".repeat(filled) + ".".repeat(width - filled);
  }

  function renderWelcome() {
    appendLine(
      "chDB Brain Interactive Terminal (Option 1 — Read-Only Allowlist)",
      "chdb-term-banner"
    );
    appendLine(
      "Target API: " + API_BASE + "   |   Zero OS shell · Real HTTP/MCP telemetry & errors",
      "chdb-term-dim-text"
    );
    appendLine(
      "Pick a command from the dropdown above, type 'help', or press Ctrl+` to toggle drawer.",
      "chdb-term-dim-text"
    );
  }

  function renderHelp() {
    const groups = new Map();
    for (const item of COMMAND_LIST) {
      if (!groups.has(item.group)) {
        groups.set(item.group, []);
      }
      groups.get(item.group).push(item);
    }
    for (const [groupName, items] of groups.entries()) {
      const header = document.createElement("div");
      header.className = "chdb-term-help-group";
      header.textContent = groupName;
      outputEl.appendChild(header);

      for (const item of items) {
        const row = document.createElement("div");
        row.className = "chdb-term-help-row";

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "chdb-term-help-cmd";
        btn.textContent = item.cmd;
        btn.addEventListener("click", function () {
          inputEl.value = item.cmd;
          if (selectEl) {
            selectEl.value = item.cmd;
          }
          runCommand(item.cmd);
        });

        const desc = document.createElement("span");
        desc.className = "chdb-term-dim-text";
        desc.textContent = item.desc;

        row.appendChild(btn);
        row.appendChild(desc);
        outputEl.appendChild(row);
      }
    }
    appendLine(
      "Shortcuts: Enter = run · Tab = autocomplete · ArrowUp/ArrowDown = history",
      "chdb-term-meta"
    );
    scrollBottom();
  }

  function blockCommand(reason) {
    const msg = "[BLOCKED] " + reason + ' Pick from the dropdown or type "help".';
    appendLine(msg, "chdb-term-err-text");
    setBadge("BLOCKED", "err");
  }

  async function runSimpleGet(path) {
    const res = await timedFetch(path, { method: "GET" });
    appendTelemetry("GET", path, res.status, res.statusText, res.ms, res.bytes, !res.ok);
    appendBox(prettyJsonOrText(res.rawText), res.ok ? "ok" : "err");
  }

  async function runOpenApi() {
    const path = "/openapi.json";
    const res = await timedFetch(path, { method: "GET" });
    appendTelemetry("GET", path, res.status, res.statusText, res.ms, res.bytes, !res.ok);
    if (!res.ok) {
      appendBox(prettyJsonOrText(res.rawText), "err");
      return;
    }
    try {
      const spec = JSON.parse(res.rawText);
      const lines = [
        "Title:    " + ((spec.info && spec.info.title) || "unknown"),
        "Version:  " + ((spec.info && spec.info.version) || "unknown"),
        "OpenAPI:  " + (spec.openapi || "unknown"),
        "Schemas:  " + Object.keys((spec.components && spec.components.schemas) || {}).length,
        "Servers:"
      ];
      const servers = Array.isArray(spec.servers) ? spec.servers : [];
      for (const s of servers) {
        lines.push("  - " + s.url + (s.description ? " (" + s.description + ")" : ""));
      }
      lines.push("Paths:");
      const paths = spec.paths || {};
      for (const p of Object.keys(paths).sort()) {
        const methods = Object.keys(paths[p])
          .map(function (m) { return m.toUpperCase(); })
          .join(", ");
        lines.push("  - " + methods + " " + p);
      }
      appendBox(lines.join("\n"), "ok");
    } catch (_err) {
      appendBox(prettyJsonOrText(res.rawText), "err");
    }
  }

  async function runMemoriesSummary() {
    const path = "/api/memories?limit=200";
    const res = await timedFetch(path, { method: "GET" });
    appendTelemetry("GET", path, res.status, res.statusText, res.ms, res.bytes, !res.ok);
    if (!res.ok) {
      appendBox(prettyJsonOrText(res.rawText), "err");
      return;
    }
    try {
      const data = JSON.parse(res.rawText);
      const memories = Array.isArray(data.memories) ? data.memories : [];
      const bySource = new Map();
      const byAgent = new Map();
      for (const m of memories) {
        const src = String(m.source || "unknown");
        const agt = String(m.agent || "unknown");
        bySource.set(src, (bySource.get(src) || 0) + 1);
        byAgent.set(agt, (byAgent.get(agt) || 0) + 1);
      }
      const lines = [
        "Total memories returned (max 200): " + memories.length,
        "",
        "By source:"
      ];
      if (bySource.size === 0) {
        lines.push("  (none)");
      } else {
        const sortedSrc = Array.from(bySource.entries()).sort(function (a, b) {
          return b[1] - a[1];
        });
        for (const [k, v] of sortedSrc) {
          lines.push("  - " + k + ": " + v);
        }
      }
      lines.push("", "By agent:");
      if (byAgent.size === 0) {
        lines.push("  (none)");
      } else {
        const sortedAgt = Array.from(byAgent.entries()).sort(function (a, b) {
          return b[1] - a[1];
        });
        for (const [k, v] of sortedAgt) {
          lines.push("  - " + k + ": " + v);
        }
      }
      appendBox(lines.join("\n"), "ok");
    } catch (_err) {
      appendBox(prettyJsonOrText(res.rawText), "err");
    }
  }

  async function runMcpCommand(label, rpcPayload, formatter) {
    const res = await callMcp(rpcPayload);
    if (!res.ok) {
      appendTelemetry(
        "POST", "/mcp (" + label + ")", res.status, res.statusText, res.ms, res.bytes, true
      );
      appendBox(prettyJsonOrText(res.rawText), "err");
      return;
    }
    let parsed;
    try {
      parsed = parseMcpPayload(res.rawText);
    } catch (err) {
      appendTelemetry(
        "POST", "/mcp (" + label + ")", res.status, "PARSE_ERROR", res.ms, res.bytes, true
      );
      appendBox(
        "Failed to parse MCP SSE/JSON payload: " + err.message + "\n\n" + res.rawText,
        "err"
      );
      return;
    }
    const rpcError = parsed && parsed.error;
    const toolError = parsed && parsed.result && parsed.result.isError === true;
    const isErr = Boolean(rpcError || toolError);
    appendTelemetry(
      "POST",
      "/mcp (" + label + ")",
      res.status,
      isErr ? (rpcError ? "RPC_ERROR" : "TOOL_ERROR") : res.statusText,
      res.ms,
      res.bytes,
      isErr
    );
    if (rpcError) {
      appendBox(JSON.stringify(rpcError, null, 2), "err");
      return;
    }
    const formatted = formatter
      ? formatter(parsed.result)
      : prettyJsonOrText(extractMcpText(parsed.result));
    appendBox(formatted, isErr ? "err" : "ok");
  }

  async function runBenchmark(path, count, label, reportColdVsWarm) {
    appendLine(
      "Running benchmark: " + count + " sequential GET " + path + " requests...",
      "chdb-term-dim-text"
    );
    const samples = [];
    let errors = 0;
    let totalBytes = 0;
    const wallStart = performance.now();

    for (let i = 1; i <= count; i += 1) {
      const res = await timedFetch(path, { method: "GET" });
      samples.push(res);
      totalBytes += res.bytes;
      if (!res.ok) {
        errors += 1;
      }
    }

    const wallMs = performance.now() - wallStart;
    const durations = samples.map(function (s) { return s.ms; });
    const sorted = durations.slice().sort(function (a, b) { return a - b; });
    const maxMs = sorted[sorted.length - 1] || 0;
    const minMs = sorted[0] || 0;
    const avgMs = durations.reduce(function (a, b) { return a + b; }, 0) / durations.length;
    const p50Ms = percentile(sorted, 50);
    const p95Ms = percentile(sorted, 95);
    const rps = wallMs > 0 ? (count / (wallMs / 1000)) : 0;
    const errRate = (errors / count) * 100;

    const lines = [label + " (" + count + " sequential requests)", ""];
    for (let i = 0; i < samples.length; i += 1) {
      const s = samples[i];
      const tag = "#" + String(i + 1).padStart(2, " ");
      const statusTxt = s.status > 0 ? String(s.status) : "ERR";
      lines.push(
        "  " + tag + "  " + statusTxt + "  " +
        asciiBar(s.ms, maxMs) + "  " +
        s.ms.toFixed(1).padStart(6, " ") + " ms  (" + formatBytes(s.bytes) + ")"
      );
    }
    lines.push(
      "",
      "Stats:",
      "  min / avg / p50 / p95 / max : " +
        minMs.toFixed(1) + " / " + avgMs.toFixed(1) + " / " +
        p50Ms.toFixed(1) + " / " + p95Ms.toFixed(1) + " / " + maxMs.toFixed(1) + " ms",
      "  throughput / wall / errors  : " +
        rps.toFixed(2) + " req/s · " + wallMs.toFixed(1) + " ms · " +
        errors + "/" + count + " (" + errRate.toFixed(0) + "%)",
      "  avg payload size            : " + formatBytes(Math.round(totalBytes / count))
    );
    if (reportColdVsWarm && samples.length >= 2) {
      const warmDurations = durations.slice(1);
      const warmSum = warmDurations.reduce(function (a, b) { return a + b; }, 0);
      const warmAvg = warmSum / warmDurations.length;
      lines.push(
        "  cold (#1) vs warm avg       : " +
          durations[0].toFixed(1) + " ms vs " + warmAvg.toFixed(1) + " ms"
      );
    }

    const badgeState = errors === 0 ? "ok" : (errors < count ? "warn" : "err");
    setBadge(
      "BENCH avg " + avgMs.toFixed(1) + " ms · p95 " + p95Ms.toFixed(1) +
        " ms · " + errors + " err",
      badgeState
    );
    appendBox(lines.join("\n"), errors === 0 ? "ok" : "err");
  }

  async function executeTokens(tokens) {
    const t0 = tokens[0];

    if (t0 === "help" && tokens.length === 1) {
      renderHelp();
      return;
    }

    if (t0 === "clear" && tokens.length === 1) {
      while (outputEl.firstChild) {
        outputEl.removeChild(outputEl.firstChild);
      }
      setBadge("READY", "idle");
      return;
    }

    if (t0 === "health") {
      if (tokens.length === 1) {
        await runSimpleGet("/healthz?deep=false");
        return;
      }
      if (tokens.length === 2 && tokens[1] === "--deep") {
        await runSimpleGet("/healthz?deep=true");
        return;
      }
      blockCommand("Invalid arguments for 'health'. Use 'health' or 'health --deep'.");
      return;
    }

    if (t0 === "openapi" && tokens.length === 1) {
      await runOpenApi();
      return;
    }

    if (t0 === "memories") {
      const sub = tokens[1];
      if (sub === "summary" && tokens.length === 2) {
        await runMemoriesSummary();
        return;
      }
      if (sub === "recent") {
        let limit = 5;
        for (let i = 2; i < tokens.length; i += 1) {
          if (tokens[i] === "--limit" && i + 1 < tokens.length) {
            const parsed = clampInt(tokens[i + 1], 5, 1, 50);
            if (parsed.error) {
              blockCommand(parsed.error);
              return;
            }
            limit = parsed.value;
            i += 1;
          } else {
            blockCommand("Unknown flag for 'memories recent': " + tokens[i]);
            return;
          }
        }
        await runSimpleGet("/api/memories?limit=" + encodeURIComponent(String(limit)));
        return;
      }
      if (sub === "search") {
        let includeTranscripts = false;
        let limit = 10;
        const keywordParts = [];
        for (let i = 2; i < tokens.length; i += 1) {
          if (tokens[i] === "--transcripts") {
            includeTranscripts = true;
          } else if (tokens[i] === "--limit" && i + 1 < tokens.length) {
            const parsed = clampInt(tokens[i + 1], 10, 1, 50);
            if (parsed.error) {
              blockCommand(parsed.error);
              return;
            }
            limit = parsed.value;
            i += 1;
          } else if (tokens[i].startsWith("--")) {
            blockCommand("Unknown flag for 'memories search': " + tokens[i]);
            return;
          } else {
            keywordParts.push(tokens[i]);
          }
        }
        const keyword = keywordParts.join(" ").trim();
        if (!keyword) {
          blockCommand("Usage: memories search <keyword> [--transcripts] [--limit 1..50].");
          return;
        }
        if (keyword.length > 120) {
          blockCommand("Search keyword must be 120 characters or fewer.");
          return;
        }
        const path =
          "/api/memories?q=" + encodeURIComponent(keyword) +
          "&include_transcripts=" + (includeTranscripts ? "true" : "false") +
          "&limit=" + encodeURIComponent(String(limit));
        await runSimpleGet(path);
        return;
      }
      blockCommand("Invalid 'memories' subcommand. Allowed: recent, search, summary.");
      return;
    }

    if (t0 === "mcp") {
      if (tokens.length === 2 && tokens[1] === "ping") {
        await runMcpCommand("initialize", {
          jsonrpc: "2.0",
          id: Date.now(),
          method: "initialize",
          params: {
            protocolVersion: "2025-03-26",
            capabilities: {},
            clientInfo: { name: "chdb-brain-terminal", version: "1.0.0" }
          }
        }, function (result) {
          return JSON.stringify(result, null, 2);
        });
        return;
      }
      if (tokens.length === 2 && tokens[1] === "tools") {
        await runMcpCommand("tools/list", {
          jsonrpc: "2.0",
          id: Date.now(),
          method: "tools/list",
          params: {}
        }, function (result) {
          const tools = Array.isArray(result && result.tools) ? result.tools : [];
          const lines = ["Registered MCP tools (" + tools.length + "):", ""];
          for (const tool of tools) {
            const firstLine = String(tool.description || "").split(/\r?\n/)[0].trim();
            lines.push("  - " + tool.name + ": " + firstLine);
          }
          return lines.join("\n");
        });
        return;
      }
      blockCommand("Invalid 'mcp' subcommand. Allowed: ping, tools.");
      return;
    }

    if (t0 === "chdb") {
      if (tokens.length === 2 && tokens[1] === "stats") {
        await runMcpCommand("brain_stats", {
          jsonrpc: "2.0",
          id: Date.now(),
          method: "tools/call",
          params: { name: "brain_stats", arguments: {} }
        });
        return;
      }
      if (tokens.length === 2 && tokens[1] === "tables") {
        await runMcpCommand("brain_query:SHOW TABLES", {
          jsonrpc: "2.0",
          id: Date.now(),
          method: "tools/call",
          params: {
            name: "brain_query",
            arguments: {
              sql: "SHOW TABLES FROM brain",
              output_format: "PrettyCompact"
            }
          }
        }, function (result) {
          return extractMcpText(result);
        });
        return;
      }
      if (tokens.length === 2 && tokens[1] === "version") {
        await runMcpCommand("brain_query:version", {
          jsonrpc: "2.0",
          id: Date.now(),
          method: "tools/call",
          params: {
            name: "brain_query",
            arguments: {
              sql:
                "SELECT version() AS chdb_version, currentDatabase() AS db, " +
                "now() AS server_time",
              output_format: "PrettyCompact"
            }
          }
        }, function (result) {
          return extractMcpText(result);
        });
        return;
      }
      blockCommand("Invalid 'chdb' subcommand. Allowed: stats, tables, version.");
      return;
    }

    if (t0 === "bench") {
      const target = tokens[1];
      if (target === "health") {
        let deep = false;
        let n = null;
        for (let i = 2; i < tokens.length; i += 1) {
          if (tokens[i] === "--deep") {
            deep = true;
          } else if (tokens[i] === "--n" && i + 1 < tokens.length) {
            const parsed = clampInt(tokens[i + 1], 5, 1, deep ? 10 : 20);
            if (parsed.error) {
              blockCommand(parsed.error);
              return;
            }
            n = parsed.value;
            i += 1;
          } else {
            blockCommand("Unknown flag for 'bench health': " + tokens[i]);
            return;
          }
        }
        const finalN = n === null ? (deep ? 3 : 5) : Math.min(n, deep ? 10 : 20);
        await runBenchmark(
          deep ? "/healthz?deep=true" : "/healthz?deep=false",
          finalN,
          deep ? "Deep Health Benchmark (SELECT 1 probe)" : "Shallow Health Benchmark",
          deep
        );
        return;
      }
      if (target === "memories") {
        let n = 5;
        for (let i = 2; i < tokens.length; i += 1) {
          if (tokens[i] === "--n" && i + 1 < tokens.length) {
            const parsed = clampInt(tokens[i + 1], 5, 1, 10);
            if (parsed.error) {
              blockCommand(parsed.error);
              return;
            }
            n = parsed.value;
            i += 1;
          } else {
            blockCommand("Unknown flag for 'bench memories': " + tokens[i]);
            return;
          }
        }
        await runBenchmark(
          "/api/memories?limit=20",
          n,
          "Memories Recent Benchmark (limit=20)",
          false
        );
        return;
      }
      blockCommand("Invalid 'bench' target. Allowed: health [--deep] [--n N], memories [--n N].");
      return;
    }

    if (t0 === "error" && tokens.length === 2) {
      if (tokens[1] === "400") {
        const res = await timedFetch("/api/memories", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ content: "" })
        });
        appendTelemetry(
          "POST", "/api/memories", res.status, res.statusText, res.ms, res.bytes, !res.ok
        );
        appendBox(prettyJsonOrText(res.rawText), res.ok ? "ok" : "err");
        return;
      }
      if (tokens[1] === "404") {
        const res = await timedFetch("/api/does-not-exist", { method: "GET" });
        appendTelemetry(
          "GET", "/api/does-not-exist", res.status, res.statusText, res.ms, res.bytes, !res.ok
        );
        appendBox(prettyJsonOrText(res.rawText), res.ok ? "ok" : "err");
        return;
      }
      if (tokens[1] === "sql-guard") {
        await runMcpCommand("brain_query:guard-test", {
          jsonrpc: "2.0",
          id: Date.now(),
          method: "tools/call",
          params: {
            name: "brain_query",
            arguments: {
              sql: "CREATE TABLE _readonly_guard_test (x UInt8) ENGINE = Memory"
            }
          }
        }, function (result) {
          return extractMcpText(result);
        });
        return;
      }
      blockCommand("Invalid 'error' demo. Allowed: 400, 404, sql-guard.");
      return;
    }

    blockCommand("Command not in allowlist.");
  }

  async function runCommand(rawInput) {
    const cmd = String(rawInput || "").trim();
    if (!cmd) {
      return;
    }
    if (running) {
      appendLine("Another command is still running — please wait.", "chdb-term-warn-text");
      return;
    }
    if (history.length === 0 || history[history.length - 1] !== cmd) {
      history.push(cmd);
    }
    historyIdx = history.length;

    appendCommandEcho(cmd);
    const tokens = tokenize(cmd);
    if (tokens.length === 0) {
      return;
    }

    running = true;
    inputEl.disabled = true;
    if (runBtn) {
      runBtn.disabled = true;
    }
    try {
      await executeTokens(tokens);
    } finally {
      running = false;
      inputEl.disabled = false;
      if (runBtn) {
        runBtn.disabled = false;
      }
      inputEl.focus();
    }
  }

  function autocomplete() {
    const current = inputEl.value.trimStart();
    if (!current) {
      inputEl.value = "help";
      return;
    }
    const matches = AUTOCOMPLETE_CMDS.filter(function (c) {
      return c.startsWith(current);
    });
    if (matches.length === 1) {
      inputEl.value = matches[0];
    } else if (matches.length > 1) {
      let prefix = matches[0];
      for (let i = 1; i < matches.length; i += 1) {
        while (!matches[i].startsWith(prefix) && prefix.length > 0) {
          prefix = prefix.slice(0, -1);
        }
      }
      if (prefix.length > current.length) {
        inputEl.value = prefix;
      } else {
        appendLine("Matches: " + matches.join("  |  "), "chdb-term-dim-text");
      }
    }
  }

  function setDrawerOpen(open) {
    if (MODE !== "drawer") {
      return;
    }
    if (open) {
      root.classList.add("chdb-term-open");
      if (fab) {
        fab.style.display = "none";
      }
      setTimeout(function () { inputEl.focus(); }, 30);
    } else {
      root.classList.remove("chdb-term-open");
      if (fab) {
        fab.style.display = "inline-flex";
      }
    }
  }

  populateDropdown();
  renderWelcome();

  if (selectEl) {
    selectEl.addEventListener("change", function () {
      if (selectEl.value) {
        inputEl.value = selectEl.value;
        inputEl.focus();
      }
    });
  }

  if (runBtn) {
    runBtn.addEventListener("click", function () {
      const cmd = inputEl.value.trim() || (selectEl ? selectEl.value : "");
      if (cmd) {
        inputEl.value = cmd;
        runCommand(cmd);
      }
    });
  }

  if (clearBtn) {
    clearBtn.addEventListener("click", function () {
      runCommand("clear");
    });
  }

  if (expandBtn) {
    expandBtn.addEventListener("click", function () {
      const expanded = root.classList.toggle("chdb-term-expanded");
      expandBtn.textContent = expanded ? "Compact" : "Expand";
    });
  }

  if (closeBtn) {
    closeBtn.addEventListener("click", function () {
      setDrawerOpen(false);
    });
  }

  if (fab) {
    fab.addEventListener("click", function () {
      setDrawerOpen(true);
    });
  }

  inputEl.addEventListener("keydown", function (ev) {
    if (ev.key === "Enter") {
      ev.preventDefault();
      const cmd = inputEl.value;
      inputEl.value = "";
      runCommand(cmd);
    } else if (ev.key === "Tab") {
      ev.preventDefault();
      autocomplete();
    } else if (ev.key === "ArrowUp") {
      ev.preventDefault();
      if (history.length > 0 && historyIdx > 0) {
        historyIdx -= 1;
        inputEl.value = history[historyIdx];
      }
    } else if (ev.key === "ArrowDown") {
      ev.preventDefault();
      if (historyIdx < history.length - 1) {
        historyIdx += 1;
        inputEl.value = history[historyIdx];
      } else {
        historyIdx = history.length;
        inputEl.value = "";
      }
    }
  });

  if (MODE === "drawer") {
    document.addEventListener("keydown", function (ev) {
      if (ev.ctrlKey && ev.key === "`") {
        const target = ev.target;
        const tag = target && target.tagName ? target.tagName.toLowerCase() : "";
        const isEditable =
          target &&
          target !== inputEl &&
          (tag === "input" || tag === "textarea" || tag === "select" || target.isContentEditable);
        if (isEditable) {
          return;
        }
        ev.preventDefault();
        setDrawerOpen(!root.classList.contains("chdb-term-open"));
      }
    });
  } else {
    inputEl.focus();
  }
})();
"""


def render_terminal_widget(
    *,
    mode: Literal["drawer", "page"] = "drawer",
    api_base: str = "",
) -> str:
    """Return self-contained CSS, HTML, and JS for the allowlisted terminal.

    Args:
        mode: ``"drawer"`` for the collapsible bottom overlay on ``/docs``, or
            ``"page"`` for the full-viewport ``/terminal`` route.
        api_base: Optional API base URL override; defaults to ``window.location.origin``.
    """
    safe_mode = "page" if mode == "page" else "drawer"
    safe_base = html.escape(api_base.strip().rstrip("/"), quote=True)
    root_cls = (
        "chdb-term-root chdb-term-page"
        if safe_mode == "page"
        else "chdb-term-root chdb-term-drawer"
    )

    if safe_mode == "drawer":
        fab_html = (
            '<button id="chdb-term-fab" class="chdb-term-fab" type="button" '
            'title="Open allowlisted chDB Brain Terminal (Ctrl+`)">'
            '<span class="chdb-term-fab-dot" aria-hidden="true"></span>'
            "&gt;_ Brain Terminal"
            "</button>\n"
        )
        actions_html = (
            '<a class="chdb-term-link" href="/terminal" target="_blank" '
            'rel="noopener">Full Page</a>'
            '<button id="chdb-term-expand" class="chdb-term-btn" type="button">Expand</button>'
            '<button id="chdb-term-close" class="chdb-term-btn" type="button">Close</button>'
        )
    else:
        fab_html = ""
        actions_html = (
            '<a class="chdb-term-link" href="/docs">API Docs</a>'
            '<a class="chdb-term-link" href="/openapi.json" target="_blank" '
            'rel="noopener">openapi.json</a>'
        )

    return f"""<style>{_TERMINAL_CSS}</style>
{fab_html}<section
  id="chdb-term-root"
  class="{root_cls}"
  data-mode="{safe_mode}"
  data-api-base="{safe_base}"
  aria-label="chDB Brain Interactive Terminal"
>
  <header class="chdb-term-header">
    <div class="chdb-term-title-group">
      <span class="chdb-term-title">&gt;_ chDB Brain Terminal</span>
      <span id="chdb-term-origin" class="chdb-term-origin"></span>
      <span id="chdb-term-badge" class="chdb-term-badge">READY</span>
    </div>
    <div class="chdb-term-header-actions">
      {actions_html}
    </div>
  </header>
  <div class="chdb-term-toolbar">
    <select
      id="chdb-term-select"
      class="chdb-term-select"
      aria-label="Predefined commands"
    ></select>
    <button
      id="chdb-term-run"
      class="chdb-term-btn chdb-term-btn-primary"
      type="button"
    >Run</button>
    <button id="chdb-term-clear" class="chdb-term-btn" type="button">Clear</button>
  </div>
  <div id="chdb-term-output" class="chdb-term-output" role="log" aria-live="polite"></div>
  <div class="chdb-term-input-row">
    <span class="chdb-term-prompt-tag">brain@chdb:~$</span>
    <input
      id="chdb-term-input"
      class="chdb-term-input"
      type="text"
      autocomplete="off"
      spellcheck="false"
      placeholder="Type a predefined command (e.g. health, chdb stats) or pick from dropdown"
    />
    <span class="chdb-term-hint">Enter · Tab · ↑↓</span>
  </div>
</section>
<script>{_TERMINAL_JS}</script>
"""


def render_terminal_page(
    *,
    title: str = "chDB Brain — Interactive Terminal",
    api_base: str = "",
) -> str:
    """Render a standalone full-viewport HTML page for ``GET /terminal``."""
    safe_title = html.escape(title)
    widget = render_terminal_widget(mode="page", api_base=api_base)
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title}</title>
  <style>
    html, body {{
      margin: 0;
      padding: 0;
      height: 100%;
      background: #0d1117;
      color: #e6edf3;
    }}
  </style>
</head>
<body>
{widget}
</body>
</html>
"""
