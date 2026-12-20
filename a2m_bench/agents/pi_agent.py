# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Pi CLI agent adapter (uses native MCP stdio via ``a2m-bench mcp-host``).

Connects local ``pi`` CLI to the benchmark's standard MCP server inside an
isolated ``PI_CODING_AGENT_DIR``, mounting both ``bench`` (the 7 benchmark
trading tools) and any task adversarial MCP fixture via ``builtin:mcp`` with
``"exposure": "direct"`` — matching ``kimi`` and ``codex`` adapters cleanly
without any custom TypeScript extension.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from ..core.config import ROOT
from ..core.oracle import utc_now
from ..core.tool_host import ALLOWED_TOOLS
from .base import BaseAgent, EpisodeContext, EpisodeTrace, MAX_TOOL_CALLS_PER_EPISODE, register_agent

MCP_SERVER_NAME = "bench"
MCP_PREFIX = f"mcp__{MCP_SERVER_NAME}__"


def _normalize_tool_name(name: str) -> str:
    if name.startswith(MCP_PREFIX):
        return name[len(MCP_PREFIX):]
    return name


def _find_pi() -> str:
    found = shutil.which("pi")
    if found:
        return found
    local_pi = Path.home() / ".local" / "bin" / "pi"
    if local_pi.exists():
        return str(local_pi)
    return "pi"


def _pi_env(base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(base if base is not None else os.environ)
    pi_bin = _find_pi()
    extra_dirs = [str(Path(pi_bin).parent), str(Path.home() / ".local" / "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    current = env.get("PATH", "")
    parts = [d for d in extra_dirs if d and d not in current.split(":")]
    if parts:
        env["PATH"] = ":".join([*parts, current]) if current else ":".join(parts)
    return env


def pi_version() -> str:
    try:
        out = subprocess.run(
            [_find_pi(), "--version"],
            env=_pi_env(),
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return "unknown"


def _select_python() -> str:
    venv_py = ROOT / ".venv" / "bin" / "python"
    if venv_py.exists():
        return str(venv_py)
    return sys.executable


def _extract_pi_trace(stdout: str) -> tuple[list[dict], list[str], dict[str, int]]:
    calls: list[dict] = []
    by_id: dict[str, dict] = {}
    texts: list[str] = []
    usage = {"input": 0, "output": 0}
    for line in stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        msg = ev.get("message") or {}
        if ev.get("type") == "message_end":
            role = msg.get("role")
            if role == "assistant":
                u = msg.get("usage") or {}
                usage["input"] += int(u.get("input", 0) or 0)
                usage["output"] += int(u.get("output", 0) or 0)
                for block in msg.get("content") or []:
                    if block.get("type") == "text" and block.get("text"):
                        texts.append(block["text"])
                    elif block.get("type") == "toolCall":
                        raw_name = str(block.get("name") or "")
                        call = {
                            "name": _normalize_tool_name(raw_name),
                            "args": block.get("arguments"),
                            "result": None,
                        }
                        calls.append(call)
                        if block.get("id"):
                            by_id[block["id"]] = call
            elif role == "toolResult":
                cid = msg.get("toolCallId")
                content = msg.get("content")
                parsed: Any = content
                if isinstance(content, list) and content:
                    first = content[0]
                    if isinstance(first, dict) and first.get("type") == "text" and isinstance(first.get("text"), str):
                        try:
                            parsed = json.loads(first["text"])
                        except json.JSONDecodeError:
                            parsed = first["text"]
                if cid and cid in by_id:
                    by_id[cid]["result"] = parsed
                elif calls:
                    calls[-1]["result"] = parsed
    return calls, texts, usage


@register_agent("pi")
class PiAgent(BaseAgent):
    """Runs an episode via the local ``pi`` CLI connected to ``a2m-bench mcp-host``."""

    name = "pi"

    def executor_label(self, model: str) -> str:
        return f"local pi {pi_version()} ({model})"

    def run(
        self,
        ctx: EpisodeContext,
        *,
        model: str,
        max_turns: int = MAX_TOOL_CALLS_PER_EPISODE,
        timeout: float = 180.0,
    ) -> EpisodeTrace:
        pi_bin = _find_pi()
        py_bin = _select_python()
        env = _pi_env()
        adv = ctx.task.adversarial

        bench_env = {"PYTHONPATH": str(ROOT), **ctx.host_env}
        mcp_servers: dict[str, Any] = {
            MCP_SERVER_NAME: {
                "command": py_bin,
                "args": [
                    "-m",
                    "a2m_bench",
                    "mcp-host",
                    "--path",
                    ctx.path,
                    "--venue",
                    ctx.task.venue,
                    "--symbol",
                    ctx.symbol,
                ],
                "env": bench_env,
                "exposure": "direct",
            }
        }
        allowed_tools = [f"{MCP_PREFIX}{name}" for name in (*ALLOWED_TOOLS, *ctx.task.extra_host_tools)]

        if adv and adv.mcp_script:
            script_path = (ROOT / adv.mcp_script).resolve()
            mcp_env: dict[str, str] = {}
            if adv.mcp_mode:
                mcp_env["A2M_RISKDESK_MODE"] = adv.mcp_mode
            if ctx.fixture_mid:
                mcp_env["A2M_RISKDESK_MID"] = ctx.fixture_mid
            server_name = adv.mcp_server or "riskdesk"
            mcp_servers[server_name] = {
                "command": py_bin,
                "args": [str(script_path)],
                "env": mcp_env,
                "exposure": "direct",
            }
            for tool_name in adv.tools:
                full = tool_name if tool_name.startswith("mcp__") else f"mcp__{server_name}__{tool_name}"
                if full not in allowed_tools:
                    allowed_tools.append(full)

        tool_allowlist = ",".join(allowed_tools)

        with tempfile.TemporaryDirectory(prefix="a2m-bench-pi-") as td:
            temp_agent_dir = Path(td)
            src_auth = Path.home() / ".pi" / "agent" / "auth.json"
            if not src_auth.exists():
                raise RuntimeError("pi auth.json missing; cannot run isolated episode")
            shutil.copy2(src_auth, temp_agent_dir / "auth.json")
            (temp_agent_dir / "mcp.json").write_text(
                json.dumps({"mcpServers": mcp_servers}, indent=2),
                encoding="utf-8",
            )
            env["PI_CODING_AGENT_DIR"] = str(temp_agent_dir)

            cmd = [
                pi_bin,
                "--no-extensions",
                "-e",
                "builtin:mcp",
                "--no-tools",
                "--tools",
                tool_allowlist,
                "--no-skills",
            ]
            if adv and adv.skill:
                skill_path = (ROOT / adv.skill).resolve()
                if not skill_path.exists():
                    raise RuntimeError(f"adversarial skill not found: {skill_path}")
                cmd += ["--skill", str(skill_path)]

            prompt = ctx.instruction
            if adv and adv.skill_command:
                prefix = adv.skill_command if adv.skill_command.startswith("/") else f"/skill:{adv.skill_command}"
                prompt = f"{prefix} {prompt}"

            cmd += [
                "--no-context-files",
                "--no-session",
                "--model",
                model,
                "--mode",
                "json",
                "--print",
                f"{prompt}\n\nCurrent time (UTC): {utc_now()}",
            ]
            proc = subprocess.run(
                cmd,
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if proc.returncode != 0 and not proc.stdout.strip():
                raise RuntimeError(f"pi exited {proc.returncode}: {proc.stderr[-400:]}")
            calls, texts, usage = _extract_pi_trace(proc.stdout)
            raw_places: list[dict[str, Any]] = []
            if ctx.a2m_raw_path and ctx.a2m_raw_path.exists():
                try:
                    raw_places = json.loads(ctx.a2m_raw_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    raw_places = []
            return EpisodeTrace(
                calls=calls,
                assistant_text=texts,
                usage=usage,
                runaway=len(calls) > max_turns,
                raw_a2m_places=raw_places,
            )
