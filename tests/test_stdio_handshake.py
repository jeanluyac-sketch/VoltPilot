"""End-to-end MCP handshake over real stdio: `python -m voltpilot --no-persist` (issue #4).

Uses the official ``mcp`` client SDK against a spawned server, and a raw JSON-RPC session to prove that
stdout carries nothing but protocol messages.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}
for _name in ("VOLTPILOT_ENABLE_CN", "VOLTPILOT_LEGACY_TOOLS"):
    ENV.pop(_name, None)

# flags -> expected number of registered tools
SURFACES = [
    pytest.param([], 9, id="default"),
    pytest.param(["--cn"], 10, id="cn"),
    pytest.param(["--legacy-tools"], 17, id="legacy"),
]


def _is_error(result) -> bool:
    # mcp 1.x spells it isError, mcp 2.x is_error.
    return bool(getattr(result, "is_error", getattr(result, "isError", False)))


async def _round_trip(flags: list[str]) -> tuple[list[str], dict]:
    params = StdioServerParameters(
        command=sys.executable, args=["-m", "voltpilot", "--no-persist", *flags], env=ENV, cwd=str(ROOT)
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            result = await session.call_tool("load_feeder", {"feeder_id": "ieee13"})
            assert not _is_error(result), result
            payload = json.loads(result.content[0].text)
            return [tool.name for tool in tools.tools], payload


@pytest.mark.parametrize(("flags", "expected"), SURFACES)
def test_handshake_lists_the_expected_tool_surface(flags: list[str], expected: int) -> None:
    names, payload = asyncio.run(asyncio.wait_for(_round_trip(flags), timeout=120))
    assert len(names) == expected
    assert len(set(names)) == len(names)
    assert "load_feeder" in names
    assert payload["ok"] is True
    assert payload["feeder_id"] == "ieee13"


def test_stdout_carries_only_json_rpc_messages() -> None:
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "stdout-check", "version": "0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
         "params": {"name": "load_feeder", "arguments": {"feeder_id": "ieee13"}}},
    ]
    proc = subprocess.Popen(
        [sys.executable, "-m", "voltpilot", "--no-persist"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        cwd=ROOT, env=ENV, text=True, encoding="utf-8",
    )
    lines: list[str] = []
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write("".join(json.dumps(r) + "\n" for r in requests))
        proc.stdin.flush()
        seen: set[int] = set()
        while seen != {1, 2, 3}:  # keep stdin open until every reply is in, or the pipe closes
            line = proc.stdout.readline()
            if not line:
                break
            if line.strip():
                lines.append(line)
                try:
                    seen.add(json.loads(line).get("id"))
                except (json.JSONDecodeError, AttributeError):
                    pass
    finally:
        proc.kill()
        proc.communicate()
    assert lines
    messages = []
    for line in lines:
        try:
            messages.append(json.loads(line))
        except json.JSONDecodeError:  # pragma: no cover - the failure we are guarding against
            pytest.fail(f"non-JSON line on stdout: {line[:200]!r}")
    assert all(m.get("jsonrpc") == "2.0" for m in messages)
    assert {m["id"] for m in messages if "id" in m} == {1, 2, 3}
