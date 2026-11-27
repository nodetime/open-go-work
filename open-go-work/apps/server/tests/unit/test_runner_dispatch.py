"""CC 调度快照:runner 每次 spawn 记 argv/env(脱敏)/prompt/cwd 全貌。

排障用:前端「复制最近 CC 调度」一键拿全貌——CLI 怎么被调的、env 注了
什么(密钥必 mask)、prompt 全文。只记最近一次(单管理员系统够用)。
"""
from __future__ import annotations

import pytest
from test_claude_cli_runner import OK_STREAM, FakeGateway, FakeProc

from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner


@pytest.fixture(autouse=True)
def _one_shot(monkeypatch):
    monkeypatch.setenv("OGW_CC_PERSISTENT", "0")


@pytest.mark.asyncio()
async def test_调度快照_含argv与prompt(tmp_path, monkeypatch):
    r = ClaudeCliRunner(Settings(_env_file=None, admin_key="k",
                             db_path=tmp_path / "t.db"),
                         gateway=FakeGateway())

    async def spawn(args, cwd, env):
        return FakeProc(stdout=OK_STREAM)

    r._spawn = spawn
    await r.run("任务全文", model=None)
    snap = r.last_dispatch()
    assert snap is not None
    assert "claude" in snap["argv"][0] or snap["argv"][0] == "claude"
    assert snap["prompt"] == "任务全文"
    assert any(a == "--output-format" for a in snap["argv"])
    assert snap["cwd"]  # 调度工作区
    # 原生命令行:可直贴 shell 执行,顺序与 argv 一致
    assert snap["command"].startswith("claude")
    assert "--output-format" in snap["command"]


@pytest.mark.asyncio()
async def test_调度快照_env脱敏(tmp_path, monkeypatch):
    r = ClaudeCliRunner(Settings(_env_file=None, admin_key="k",
                             db_path=tmp_path / "t.db"),
                         gateway=FakeGateway())

    async def spawn(args, cwd, env):
        return FakeProc(stdout=OK_STREAM)

    r._spawn = spawn
    await r.run("x", model=None)
    # 手动打一次带密钥的 env(模拟网关注入路径)
    r._last_dispatch["env"] = r._redact_env({
        "ANTHROPIC_API_KEY": "sk-secret-abcdef123456",
        "MCP_TIMEOUT": "600000"})
    assert "sk-secret" not in str(r.last_dispatch()["env"])
    assert r.last_dispatch()["env"]["MCP_TIMEOUT"] == "600000"
