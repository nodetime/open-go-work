"""runner 平台派 id(ADR-007):new_session_id 首建走 --session-id(出生证)。

契约:resuming(--resume)与首建(--session-id)互斥;池以 sid 为键不区分
形态;存量路径(session_id 直传)argv 零变化。
"""
from __future__ import annotations

import pytest
from test_claude_cli_runner import OK_STREAM, FakeGateway, FakeProc

from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner


def _runner(tmp_path, monkeypatch) -> tuple[ClaudeCliRunner, list]:
    monkeypatch.setenv("OGW_CC_PERSISTENT", "0")  # one-shot 语义先行
    r = ClaudeCliRunner(Settings(_env_file=None, admin_key="k",
                             db_path=tmp_path / "t.db"),
                         gateway=FakeGateway())
    seen: list[dict] = []

    async def spawn(args, cwd, env):
        seen.append({"args": list(args)})
        return FakeProc(stdout=OK_STREAM)

    r._spawn = spawn
    return r, seen


@pytest.mark.asyncio()
async def test_首建带sessionid不带resume(tmp_path, monkeypatch):
    r, seen = _runner(tmp_path, monkeypatch)
    await r.run("任务", new_session_id="11111111-2222-3333-4444-555555555555")
    args = seen[0]["args"]
    i = args.index("--session-id")
    assert args[i + 1] == "11111111-2222-3333-4444-555555555555"
    assert "--resume" not in args


@pytest.mark.asyncio()
async def test_续跑照旧resume无sessionid(tmp_path, monkeypatch):
    r, seen = _runner(tmp_path, monkeypatch)
    await r.run("任务", session_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    args = seen[0]["args"]
    assert "--resume" in args
    assert "--session-id" not in args


@pytest.mark.asyncio()
async def test_同传时resume优先(tmp_path, monkeypatch):
    """session_id 与 new_session_id 同传:老锚点优先(续跑语义),不炸。"""
    r, seen = _runner(tmp_path, monkeypatch)
    await r.run("任务", session_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                new_session_id="11111111-2222-3333-4444-555555555555")
    args = seen[0]["args"]
    assert "--resume" in args and "--session-id" not in args
