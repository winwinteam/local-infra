#!/usr/bin/env python3
"""OpenTelemetry step exporter for Antigravity CLI PostToolUse & Stop hooks.

Receives tool and turn execution metadata via stdin from Antigravity CLI, constructs
OpenTelemetry spans correlated with the conversation trace ID, and exports them to Langfuse.

Follows strict environment validation (no_env_fallback): defaults live only in the root .env.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import random
import re
import socket
import subprocess
import sys
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse

logger = logging.getLogger("export_agy_otel_to_langfuse")


def load_env_file(env_path: Path) -> dict[str, str]:
    """Parse key=value pairs from .env with fallback if python-dotenv is not installed."""
    if not env_path.is_file():
        return {}

    try:
        from dotenv import dotenv_values

        values = dotenv_values(env_path)
        return {k: str(v) for k, v in values.items() if v is not None}
    except ImportError:
        pass

    env_vars: dict[str, str] = {}
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip("'\"")
            env_vars[k] = v
    return env_vars


def parse_iso_to_utc(iso_str: str | None) -> datetime:
    """Parse ISO-8601 timestamp string into a UTC datetime, defaulting to now(UTC)."""
    if not iso_str:
        return datetime.now(UTC)
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC)
    except (ValueError, TypeError):
        return datetime.now(UTC)


def parse_iso_to_ns(iso_str: str | None) -> int:
    """Parse ISO-8601 timestamp string from transcript to epoch nanoseconds."""
    return int(parse_iso_to_utc(iso_str).timestamp() * 1_000_000_000)


def build_turn_trace_id(
    conv_id: str,
    user_step: dict | None,
    fallback_step_idx: int = 0,
) -> tuple[int, str, str, int]:
    """Build a UTC timestamp-incremental, collision-safe 128-bit OTel trace ID.

    Format: YYYYMMDDHHMMSS (14 UTC digits) + 18 hex chars from SHA-256(conv_id:step_idx:ts)
    for a valid 32-char lowercase hex OTel trace_id that sorts chronologically.
    """
    dt_utc = parse_iso_to_utc(user_step.get("created_at") if user_step else None)
    ts_prefix = dt_utc.strftime("%Y%m%d%H%M%S")
    turn_timestamp = dt_utc.strftime("%Y%m%d-%H%M-%S")
    raw_step_idx = user_step.get("step_index") if user_step else None
    turn_step_idx = int(raw_step_idx) if raw_step_idx is not None else int(fallback_step_idx)
    suffix = hashlib.sha256(f"{conv_id}:{turn_step_idx}:{ts_prefix}".encode()).hexdigest()[:18]
    trace_hex = f"{ts_prefix}{suffix}"
    return int(trace_hex, 16), trace_hex, turn_timestamp, turn_step_idx


def extract_turn_steps(
    transcript_path: str | None,
) -> tuple[dict | None, list[dict], str]:
    """Extract current turn (user prompt, planner generations, tool results) from transcript."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return None, [], ""

    full_path = Path(transcript_path).parent / "transcript_full.jsonl"
    target_file = full_path if full_path.is_file() else Path(transcript_path)

    steps: list[dict] = []
    try:
        with open(target_file, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        steps.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"[export_agy_otel_to_langfuse] Failed reading transcript: {exc}\n")
        return None, [], ""

    if not steps:
        return None, [], ""

    # Locate the beginning of the latest turn (the most recent USER_INPUT step)
    last_user_idx = -1
    for i in range(len(steps) - 1, -1, -1):
        if steps[i].get("source") == "USER_EXPLICIT" and steps[i].get("type") == "USER_INPUT":
            last_user_idx = i
            break

    user_step = steps[last_user_idx] if last_user_idx != -1 else steps[0]
    turn_steps = steps[last_user_idx + 1 :] if last_user_idx != -1 else steps

    final_response = ""
    for s in reversed(turn_steps):
        if s.get("source") == "MODEL" and s.get("type") == "PLANNER_RESPONSE" and s.get("content"):
            final_response = str(s.get("content", ""))
            break

    return user_step, turn_steps, final_response


def deterministic_span_id(conv_id: str, key: str) -> int:
    """Generate a consistent 64-bit unsigned integer span ID from a conversation and key."""
    val = int(hashlib.sha256(f"{conv_id}:{key}".encode()).hexdigest()[:16], 16)
    return val if val != 0 else 1


def resolve_experiment_context(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Resolve A/B experiment environment, tags, and metadata from env vars."""
    source = env if env is not None else os.environ
    arm = (source.get("AGY_EXPERIMENT_ARM") or "").strip()
    experiment_id = (source.get("AGY_EXPERIMENT_ID") or "").strip()

    environment: str | None = None
    tags: list[str] = []

    if arm:
        slug = re.sub(r"[^a-z0-9-]+", "-", arm.lower().replace("_", "-")).strip("-")
        if slug:
            candidate = slug if slug.startswith("ab-") else f"ab-{slug}"
            if candidate.startswith("langfuse"):
                candidate = f"ab-{candidate}"
            environment = candidate[:40].rstrip("-_") or None
        tags.extend(["ab:chdb", f"arm:{arm}"])

    if experiment_id:
        tags.append(f"exp:{experiment_id}")

    return {
        "arm": arm,
        "experiment_id": experiment_id,
        "environment": environment,
        "tags": tags,
    }


def apply_experiment_span_attributes(span: Any, exp_ctx: Mapping[str, Any]) -> None:
    """Propagate experiment environment, tags, and metadata onto a span."""
    environment = exp_ctx.get("environment")
    if environment:
        span.set_attribute("langfuse.environment", environment)
        span.set_attribute("deployment.environment", environment)

    tags = exp_ctx.get("tags")
    if tags:
        span.set_attribute("langfuse.trace.tags", list(tags))

    arm = exp_ctx.get("arm")
    if arm:
        span.set_attribute("langfuse.trace.metadata.experiment_arm", arm)
        span.set_attribute("langfuse.observation.metadata.experiment_arm", arm)

    experiment_id = exp_ctx.get("experiment_id")
    if experiment_id:
        span.set_attribute("langfuse.trace.metadata.experiment_id", experiment_id)
        span.set_attribute("langfuse.observation.metadata.experiment_id", experiment_id)


def resolve_sandbox_url(url: str, default_port: int = 3100) -> str:
    """If url points to loopback and loopback is unreachable, auto-resolve to host gateway."""
    if not ("127.0.0.1" in url or "localhost" in url):
        return url

    parsed = urlparse(url)
    target_port = parsed.port or default_port

    def is_port_open(host: str, port: int) -> bool:
        try:
            with socket.create_connection((host, port), timeout=0.15):
                return True
        except OSError:
            return False

    if is_port_open(parsed.hostname or "127.0.0.1", target_port):
        return url

    # Probe potential host addresses from environment, routing table, or alias
    candidates: list[str] = []
    if os.environ.get("HOST_GATEWAY_IP"):
        candidates.append(os.environ["HOST_GATEWAY_IP"])
    try:
        res = subprocess.run(
            ["ip", "route", "show", "default"],
            capture_output=True,
            text=True,
            timeout=0.5,
            check=False,
        )
        parts = res.stdout.strip().split()
        if "via" in parts:
            candidates.append(parts[parts.index("via") + 1])
    except (subprocess.SubprocessError, OSError):
        pass
    candidates.append("host.docker.internal")

    for candidate in candidates:
        if candidate and is_port_open(candidate, target_port):
            netloc = f"{candidate}:{target_port}" if parsed.port else candidate
            new_parsed = parsed._replace(netloc=netloc)
            resolved = urlunparse(new_parsed)
            sys.stderr.write(
                f"[export_agy_otel_to_langfuse] Auto-detected host gateway: {resolved}\n"
            )
            return resolved

    return url


def export_step() -> None:
    # 0. Prevent blocking when executed manually in an interactive terminal
    if sys.stdin.isatty():
        sys.stderr.write(
            "[export_agy_otel_to_langfuse] Notice: Stdin is interactive (TTY). "
            "To test, pipe JSON input: "
            "echo '{\"toolCall\":...}' | python scripts/export_agy_otel_to_langfuse.py\n"
        )
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return

    # 1. Read PostToolUse payload from stdin
    try:
        raw_input = sys.stdin.read()
        payload = json.loads(raw_input) if raw_input.strip() else {}
    except (json.JSONDecodeError, OSError):
        payload = {}

    # PostToolUse contract expects an empty JSON object on stdout
    sys.stdout.write("{}\n")
    sys.stdout.flush()

    if not payload:
        sys.stderr.write("[export_agy_otel_to_langfuse] Empty payload received, skipping.\n")
        return

    is_stop_event = "terminationReason" in payload or "executionNum" in payload
    conv_id = payload.get("conversationId", str(uuid.uuid4()))
    error_msg = payload.get("error")
    model_name = payload.get("modelName", "agent")
    transcript_path = payload.get("transcriptPath")

    # Optimization: Intermediate PostToolUse hook calls can be skipped to avoid ~170ms overhead
    # per step, delegating full hierarchical trace export to the Stop hook.
    export_on_tool = os.environ.get("AGY_EXPORT_ON_TOOL_USE", "false").lower() in (
        "true",
        "1",
    )
    if not is_stop_event and not export_on_tool:
        return

    # 2. Resolve configuration from project root .env (or CWD .env)
    dotenv_path = Path.cwd() / ".env"
    if not dotenv_path.is_file():
        dotenv_path = Path(__file__).resolve().parent.parent / ".env"
    dotenv = load_env_file(dotenv_path)

    # Respect IS_LANGFUSE_ENABLED toggle
    is_enabled_str = os.environ.get("IS_LANGFUSE_ENABLED") or dotenv.get("IS_LANGFUSE_ENABLED")
    if is_enabled_str is not None and is_enabled_str.strip().lower() != "true":
        return

    # Strictly require URL from env or dotenv (fail fast, no fallback)
    raw_url = (
        os.environ.get("LANGFUSE_SERVER_URL_AGY")
        or dotenv.get("LANGFUSE_SERVER_URL_AGY")
        or os.environ.get("LANGFUSE_SERVER_URL")
        or dotenv.get("LANGFUSE_SERVER_URL")
    )
    if not raw_url:
        raise RuntimeError("LANGFUSE_SERVER_URL (or LANGFUSE_SERVER_URL_AGY) must be set in .env")

    # Expand variable references using strictly defined values
    if "${LANGFUSE_CONNECT_IP}" in raw_url:
        conn_ip = os.environ.get("LANGFUSE_CONNECT_IP") or dotenv.get("LANGFUSE_CONNECT_IP")
        if not conn_ip:
            raise RuntimeError("LANGFUSE_CONNECT_IP must be set in .env")
        raw_url = raw_url.replace("${LANGFUSE_CONNECT_IP}", conn_ip)

    if "${LANGFUSE_UI_PORT}" in raw_url:
        ui_port = os.environ.get("LANGFUSE_UI_PORT") or dotenv.get("LANGFUSE_UI_PORT")
        if not ui_port:
            raise RuntimeError("LANGFUSE_UI_PORT must be set in .env")
        raw_url = raw_url.replace("${LANGFUSE_UI_PORT}", ui_port)

    langfuse_url = raw_url.rstrip("/")

    # Dynamic fallback to host gateway if loopback in sandbox is unreachable
    langfuse_url = resolve_sandbox_url(langfuse_url)

    # Prioritize dedicated AGY credentials, falling back to general project credentials
    public_key = (
        os.environ.get("LANGFUSE_PUBLIC_KEY_AGY")
        or dotenv.get("LANGFUSE_PUBLIC_KEY_AGY")
        or os.environ.get("LANGFUSE_SECRET_PUBLIC_KEY_AGY")
        or dotenv.get("LANGFUSE_SECRET_PUBLIC_KEY_AGY")
        or os.environ.get("LANGFUSE_PUBLIC_KEY")
        or dotenv.get("LANGFUSE_PUBLIC_KEY")
    )
    secret_key = (
        os.environ.get("LANGFUSE_SECRET_KEY_AGY")
        or dotenv.get("LANGFUSE_SECRET_KEY_AGY")
        or os.environ.get("LANGFUSE_SECRET_KEY")
        or dotenv.get("LANGFUSE_SECRET_KEY")
    )

    if not public_key:
        raise RuntimeError("LANGFUSE_PUBLIC_KEY (or LANGFUSE_PUBLIC_KEY_AGY) must be set in .env")
    if not secret_key:
        raise RuntimeError("LANGFUSE_SECRET_KEY (or LANGFUSE_SECRET_KEY_AGY) must be set in .env")

    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import SimpleSpanProcessor
        from opentelemetry.sdk.trace.id_generator import IdGenerator
        from opentelemetry.trace import (
            NonRecordingSpan,
            SpanContext,
            StatusCode,
            TraceFlags,
            set_span_in_context,
        )

        # Extract turn steps once so both Stop and PostToolUse share the same turn trace_id
        user_step, turn_steps, final_response = extract_turn_steps(transcript_path)
        trace_id, trace_hex, turn_timestamp, turn_step_idx = build_turn_trace_id(
            conv_id=conv_id,
            user_step=user_step,
            fallback_step_idx=payload.get("stepIdx", 0),
        )

        class FixedTraceIdGenerator(IdGenerator):
            def __init__(self, tid: int) -> None:
                self._tid = tid

            def generate_span_id(self) -> int:
                return random.getrandbits(64)

            def generate_trace_id(self) -> int:
                return self._tid

        # Experiment tagging context (no-op unless AGY_EXPERIMENT_ARM / AGY_EXPERIMENT_ID set)
        exp_ctx = resolve_experiment_context()

        # Resource attributes identifying the agent session
        resource_attrs: dict[str, Any] = {
            "service.name": "antigravity-cli",
            "telemetry.sdk.language": "python",
            "yolo.mode": "true",
            "session.id": conv_id,
        }
        if exp_ctx["environment"]:
            resource_attrs["langfuse.environment"] = exp_ctx["environment"]
            resource_attrs["deployment.environment"] = exp_ctx["environment"]
        resource = Resource.create(resource_attrs)

        provider = TracerProvider(
            resource=resource,
            id_generator=FixedTraceIdGenerator(trace_id),
        )

        auth_token = base64.b64encode(f"{public_key}:{secret_key}".encode()).decode()
        exporter = OTLPSpanExporter(
            endpoint=f"{langfuse_url}/api/public/otel/v1/traces",
            headers={
                "Authorization": f"Basic {auth_token}",
                "x-langfuse-ingestion-version": "4",
            },
            timeout=3,
        )
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        tracer = provider.get_tracer("antigravity-otel-exporter")

        if is_stop_event:
            now_ns = int(datetime.now(UTC).timestamp() * 1_000_000_000)
            turn_start_ns = parse_iso_to_ns(user_step.get("created_at")) if user_step else now_ns
            turn_end_ns = now_ns
            user_prompt = (
                str(user_step.get("content", "")) if user_step else payload.get("lastUserInput", "")
            )

            # 1. Root Span (covers the whole turn timeline)
            root_span = tracer.start_span("agent:turn", start_time=turn_start_ns)
            root_span.set_attribute("session.id", conv_id)
            root_span.set_attribute("turn.timestamp", turn_timestamp)
            root_span.set_attribute("turn.step_index", turn_step_idx)
            root_span.set_attribute("langfuse.observation.type", "SPAN")
            root_span.set_attribute("input.value", user_prompt)
            root_span.set_attribute("output.value", final_response)
            apply_experiment_span_attributes(root_span, exp_ctx)
            root_ctx = set_span_in_context(root_span)

            # 2. Iterate steps and construct Gantt chart hierarchy
            if turn_steps:
                for i, step in enumerate(turn_steps):
                    s_type = step.get("type")
                    step_start_ns = parse_iso_to_ns(step.get("created_at"))
                    next_start_ns = (
                        parse_iso_to_ns(turn_steps[i + 1].get("created_at"))
                        if i + 1 < len(turn_steps)
                        else turn_end_ns
                    )

                    if s_type == "PLANNER_RESPONSE":
                        is_final = i == len(turn_steps) - 1 or not step.get("tool_calls")
                        name = (
                            "agent:response"
                            if is_final
                            else f"planner:step_{step.get('step_index')}"
                        )
                        gen_span = tracer.start_span(
                            name, context=root_ctx, start_time=step_start_ns
                        )
                        gen_span.set_attribute("langfuse.observation.type", "GENERATION")
                        gen_span.set_attribute("model.name", model_name)
                        gen_span.set_attribute("gen_ai.request.model", model_name)
                        apply_experiment_span_attributes(gen_span, exp_ctx)

                        # Antigravity transcript input_tokens excludes cache_read_tokens;
                        # Langfuse v4 subtracts cache_read_input_tokens from prompt_tokens.
                        in_tok = int(step.get("input_tokens") or 0)
                        out_tok = int(step.get("output_tokens") or 0)
                        cache_read_tok = int(step.get("cache_read_tokens") or 0)
                        prompt_tok = in_tok + cache_read_tok
                        if prompt_tok:
                            gen_span.set_attribute("gen_ai.usage.prompt_tokens", prompt_tok)
                        if cache_read_tok:
                            gen_span.set_attribute(
                                "gen_ai.usage.cache_read_input_tokens", cache_read_tok
                            )
                        if out_tok:
                            gen_span.set_attribute("gen_ai.usage.completion_tokens", out_tok)
                        if prompt_tok or out_tok:
                            gen_span.set_attribute(
                                "gen_ai.usage.total_tokens", prompt_tok + out_tok
                            )

                        content = step.get("content") or step.get("thinking") or ""
                        gen_span.set_attribute("output.value", content)
                        gen_ctx = set_span_in_context(gen_span)

                        # If this planner called a tool, nested tool span executes next
                        if i + 1 < len(turn_steps) and turn_steps[i + 1].get("type") == "GENERIC":
                            tool_step = turn_steps[i + 1]
                            tool_start_ns = parse_iso_to_ns(tool_step.get("created_at"))
                            tool_end_ns = (
                                parse_iso_to_ns(turn_steps[i + 2].get("created_at"))
                                if i + 2 < len(turn_steps)
                                else next_start_ns
                            )
                            tool_calls = step.get("tool_calls") or [{}]
                            tool_name = tool_calls[0].get("name", "tool")
                            tool_args = tool_calls[0].get("args", {})

                            tool_span = tracer.start_span(
                                f"tool:{tool_name}",
                                context=gen_ctx,
                                start_time=tool_start_ns,
                            )
                            tool_span.set_attribute("langfuse.observation.type", "SPAN")
                            tool_span.set_attribute("tool.name", tool_name)
                            apply_experiment_span_attributes(tool_span, exp_ctx)
                            tool_span.set_attribute("input.value", json.dumps(tool_args))
                            tool_span.set_attribute(
                                "output.value", str(tool_step.get("content", ""))[:4096]
                            )
                            if tool_step.get("status") == "ERROR":
                                tool_span.set_status(
                                    StatusCode.ERROR, str(tool_step.get("error", ""))
                                )
                            else:
                                tool_span.set_status(StatusCode.OK)
                            tool_span.end(end_time=tool_end_ns)

                        gen_span.end(end_time=next_start_ns)

            root_span.end(end_time=turn_end_ns)
            sys.stderr.write(
                f"[export_agy_otel_to_langfuse] Exported full trace tree "
                f"(trace_id={trace_hex}) for session {conv_id} to {langfuse_url}\n"
            )
        else:
            # Live PostToolUse fallback when AGY_EXPORT_ON_TOOL_USE=true
            tool_call = payload.get("toolCall", {})
            tool_name = tool_call.get("name", "unknown_tool")
            tool_args = tool_call.get("args", {})
            step_idx = payload.get("stepIdx", 0)

            # Link live tool span under the deterministic per-turn root span ID
            root_span_id = deterministic_span_id(conv_id, f"root_turn:{turn_step_idx}")
            parent_ctx = set_span_in_context(
                NonRecordingSpan(
                    SpanContext(
                        trace_id=trace_id,
                        span_id=root_span_id,
                        is_remote=True,
                        trace_flags=TraceFlags(0x01),
                    )
                )
            )

            with tracer.start_as_current_span(f"tool:{tool_name}", context=parent_ctx) as span:
                span.set_attribute("step.index", step_idx)
                span.set_attribute("session.id", conv_id)
                span.set_attribute("turn.timestamp", turn_timestamp)
                span.set_attribute("turn.step_index", turn_step_idx)
                span.set_attribute("model.name", model_name)
                span.set_attribute("langfuse.observation.type", "SPAN")
                span.set_attribute("tool.name", tool_name)
                apply_experiment_span_attributes(span, exp_ctx)
                if tool_args:
                    input_str = json.dumps(tool_args)
                    span.set_attribute("langfuse.observation.input", input_str)
                    span.set_attribute("input.value", input_str)
                if error_msg:
                    span.set_status(StatusCode.ERROR, description=str(error_msg))
                    span.set_attribute("error.message", str(error_msg))
                else:
                    span.set_status(StatusCode.OK)

            sys.stderr.write(
                f"[export_agy_otel_to_langfuse] Exported live span 'tool:{tool_name}' "
                f"(step {step_idx}) to {langfuse_url}\n"
            )

        provider.shutdown()
    except Exception as exc:  # noqa: BLE001
        sys.stderr.write(f"[export_agy_otel_to_langfuse] Error exporting span: {exc}\n")


if __name__ == "__main__":
    export_step()
