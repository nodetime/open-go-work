"""runner 挂桥(approval 参数):热审批会话的 argv/env 组装。

契约:approval=True → 三件套(--strict-mcp-config/--mcp-config/
--permission-prompt-tool)+ MCP_TIMEOUT 抬高;False → argv/env 零变化
(存量路径不动)。fingerprint 计入 approval(挂桥会话不与普通会话复用进程)。
"""
from __future__ import annotations

import pytest
from test_claude_cli_runner import OK_STREAM, FakeGateway, FakeProc

from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner

BRIDGE_ARGS = ("--strict-mcp-config", "--permission-prompt-tool")


def _runner(tmp_path, monkeypatch) -> tuple[ClaudeCliRunner, list]:
    monkeypatch.setenv("OGW_CC_PERSISTENT", "0")
    s = Settings(_env_file=None, admin_key="k",
                 approval_mcp_config=tmp_path / "approve-mcp.json",
                 db_path=tmp_path / "t.db")
    r = ClaudeCliRunner(s, gateway=FakeGateway())
    seen: list[dict] = []

    async def spawn(args, cwd, env):
        seen.append({"args": list(args), "env": env})
        return FakeProc(stdout=OK_STREAM)

    r._spawn = spawn
    return r, seen


@pytest.mark.asyncio()
async def test_挂桥时argv三件套与超时抬高(tmp_path, monkeypatch):
    r, seen = _runner(tmp_path, monkeypatch)
    await r.run("任务", approval=True)
    args = seen[0]["args"]
    assert "--strict-mcp-config" in args
    i = args.index("--mcp-config")
    assert args[i + 1].endswith("approve-mcp.json")
    j = args.index("--permission-prompt-tool")
    assert args[j + 1] == "mcp__pilot__approve"
    assert seen[0]["env"]["MCP_TIMEOUT"] == "600000"


@pytest.mark.asyncio()
async def test_不挂桥时argv与env零变化(tmp_path, monkeypatch):
    r, seen = _runner(tmp_path, monkeypatch)
    await r.run("任务")
    args, env = seen[0]["args"], seen[0]["env"]
    assert not any(a in args for a in BRIDGE_ARGS)
    assert env is None or "MCP_TIMEOUT" not in env
