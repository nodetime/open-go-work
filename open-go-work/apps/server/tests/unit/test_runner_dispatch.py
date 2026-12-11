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


def test_端点默认精简_full给command(tmp_path):
    """快照瘦身(2026-12-07):/api/cc-dispatch 默认剔 command(argv 的 shell
    拼接版,内容重复);?full=1 保留——要可直接贴 shell 的单行时用。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings

    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.cc_dispatch = lambda: {
        "at": "t", "command": "claude -p x", "argv": ["claude", "-p", "x"],
        "env": {}, "cwd": "/w", "prompt": "x"}
    client = TestClient(app, headers={"x-admin-key": "k"})
    body = client.get("/api/cc-dispatch").json()["dispatch"]
    assert "command" not in body and body["argv"] == ["claude", "-p", "x"]
    full = client.get("/api/cc-dispatch", params={"full": True}).json()["dispatch"]
    assert full["command"] == "claude -p x"
    assert TestClient(app).get("/api/cc-dispatch").status_code == 401  # 实例级头会带,用裸客户端


def test_快照stdin喂入后更新prompt与via(tmp_path):
    """长链接盲区修复(2026-12-09):快照原只在起进程时记首条 prompt,池化
    会话后续轮走 stdin——用户实报「CC 调度里没有这轮内容」。_note_fed 把
    最近喂入的 prompt 同步进快照并标 via=stdin(排障可辨来源)。"""
    r = ClaudeCliRunner(Settings(_env_file=None, admin_key="k",
                             db_path=tmp_path / "t.db"),
                        gateway=FakeGateway())

    async def spawn(args, cwd, env):
        return FakeProc(stdout=OK_STREAM)

    r._spawn = spawn
    import asyncio
    asyncio.run(r.run("首条", model=None))
    assert r.last_dispatch()["prompt"] == "首条"
    assert r.last_dispatch()["via"] == "spawn"

    r._note_fed("第 N 轮的 prompt")
    snap = r.last_dispatch()
    assert snap["prompt"] == "第 N 轮的 prompt"
    assert snap["via"] == "stdin"
    assert snap["argv"][0] == "claude"  # argv 仍是起进程原貌,不被覆盖

    # 无快照不造半截(理论不可达,防御收口)
    r._last_dispatch = None
    r._note_fed("x")
    assert r.last_dispatch() is None


def test_端点透传via字段(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings

    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.cc_dispatch = lambda: {
        "at": "t", "argv": ["claude"], "env": {}, "cwd": "/w",
        "prompt": "x", "via": "stdin"}
    client = TestClient(app, headers={"x-admin-key": "k"})
    body = client.get("/api/cc-dispatch").json()["dispatch"]
    assert body["via"] == "stdin"  # 精简只剔 command,via 保留


def test_解读模型名兜底_空claude_model用默认alias(tmp_path, monkeypatch):
    """2026-12-11 实报:旧 .env 裸 CLAUDE_MODEL 读不到(env 前缀 OGW_)→
    空模型名发网关被 litellm 回 401。端点须兜底到模型表默认 alias。"""
    src_model = None
    # 打桩 interpret:捕获收到的 model
    class Ch:
        def fetch_changelog(self):
            return "## 2.1.331\n- x"
        def extract_section(self, md, version):
            return "- x"
        def interpret(self, section, *, base_url, api_key, model):
            nonlocal src_model
            src_model = model
            return "中文解读"
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from api.routes import router
    from config import Settings

    app = FastAPI()
    app.include_router(router)
    monkeypatch.delenv("OGW_CLAUDE_MODEL", raising=False)
    monkeypatch.setenv("OGW_DB_PATH", str(tmp_path / "t.db"))
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.cc_changelog = Ch()

    class GW:
        def state(self):
            return "running"
        def base_url(self):
            return "http://127.0.0.1:4000"
        def api_key(self):
            return "k"

    class M:
        def list_all(self):
            class E:
                alias = "glm-5.4"
                enabled = True
                is_default = 1
                base_url = ""
                api_key = ""
                litellm_model = ""
            return [E()]
    app.state.gateway = GW()
    app.state.models = M()
    c = TestClient(app, headers={"x-admin-key": "k"})
    r = c.get("/api/cc/changelog-interpret", params={"version": "2.1.331"})
    assert r.status_code == 200
    assert r.json()["report"] == "中文解读"
    assert src_model == "glm-5.4"  # 空配置 → 默认模型兜底
