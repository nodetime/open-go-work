"""CLI Runner 单测:mock subprocess,验证 --resume 失败的自动降级与网关 env 绑定。

会话接续的可靠性契约:
  - 带 session_id 执行失败(会话过期/不存在)→ 自动去 session 重跑一次
  - 首次执行(无 session)失败 → 不重试,直接抛
  - 超时 → 不重试(重跑只会双倍耗时)

模型-网关绑定契约:
  - 有 model 且网关运行 → env 注入 ANTHROPIC_BASE_URL/API_KEY + --model
  - 有 model 但网关没跑 → 记 ERROR,降级直连不传 model
  - 无 model → 不注入 env,现状不变
env 直连契约(direct_model,C1):
  - direct_model 传入 → 照传 --model、不绑网关 env、不记 ERROR(与网关状态无关)
"""
import logging
from pathlib import Path
from typing import cast

import pytest

from application.ports import ClaudeExecutionError
from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner

OK_JSON = '{"result":"答案","session_id":"s-new"}'


class FakeGateway:
    def __init__(self, running: bool = True) -> None:
        self.running = running

    def is_running(self) -> bool:
        return self.running

    def base_url(self) -> str:
        return "http://127.0.0.1:4600"

    def api_key(self) -> str:
        return "sk-master"


class FakeProc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self._stdout = stdout.encode()
        self._stderr = stderr.encode()

    async def communicate(self) -> tuple[bytes, bytes]:
        return self._stdout, self._stderr

    def kill(self) -> None:  # 超时路径会调用
        pass


class TimeoutProc(FakeProc):
    """kill 前抛超时,kill 后(二次 communicate)正常返回——与真实 subprocess 一致。"""

    def __init__(self) -> None:
        super().__init__()
        self.killed = False

    def kill(self) -> None:
        self.killed = True

    async def communicate(self) -> tuple[bytes, bytes]:
        if not self.killed:
            raise TimeoutError
        return b"", b""


def make_runner(
    monkeypatch, procs: list[FakeProc]
) -> tuple[list[list[str]], list[dict[str, str] | None]]:
    """替换 create_subprocess_exec;返回(每次调用的 argv, 每次调用的 env)记录。"""
    calls: list[list[str]] = []
    envs: list[dict[str, str] | None] = []

    async def fake_exec(*args: str, **kwargs: object) -> FakeProc:
        calls.append(list(args))
        envs.append(cast(dict[str, str] | None, kwargs.get("env")))
        return procs.pop(0)

    monkeypatch.setattr("infrastructure.claude_runner.asyncio.create_subprocess_exec", fake_exec)
    return calls, envs


def settings() -> Settings:
    return Settings(_env_file=None, zhipu_api_key="", claude_cwd=Path("."), claude_timeout=5)


async def test_带resume失败_自动降级新会话重跑一次(monkeypatch):
    calls, _ = make_runner(
        monkeypatch,
        [FakeProc(1, stderr="No conversation found"), FakeProc(0, stdout=OK_JSON)],
    )
    r = ClaudeCliRunner(settings())
    result = await r.run("问题", session_id="s-expired")
    assert result.text == "答案" and result.session_id == "s-new"
    assert len(calls) == 2
    assert "--resume" in calls[0] and "s-expired" in calls[0]
    assert "--resume" not in calls[1]  # 降级:新会话


async def test_首次执行失败_不重试直接抛(monkeypatch):
    calls, _ = make_runner(monkeypatch, [FakeProc(1, stderr="api error")])
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeExecutionError):
        await r.run("问题")
    assert len(calls) == 1


async def test_超时不重试_即使带了session(monkeypatch):
    calls, _ = make_runner(monkeypatch, [TimeoutProc()])
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeExecutionError, match="超时"):
        await r.run("问题", session_id="s-1")
    assert len(calls) == 1


async def test_降级重跑也失败_最终抛错(monkeypatch):
    calls, _ = make_runner(
        monkeypatch, [FakeProc(1, stderr="bad session"), FakeProc(1, stderr="api error")]
    )
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeExecutionError):
        await r.run("问题", session_id="s-expired")
    assert len(calls) == 2


def make_pack(tmp_path: Path, name: str) -> Path:
    d = tmp_path / "packs" / name / ".claude-plugin"
    d.mkdir(parents=True)
    (d / "plugin.json").write_text("{}", encoding="utf-8")
    return tmp_path / "packs"


async def test_技能包追加plugin_dir参数(monkeypatch, tmp_path):
    root = make_pack(tmp_path, "copywriting")
    calls, _ = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=root))
    await r.run("写标题", packs=("copywriting",))
    argv = calls[0]
    i = argv.index("--plugin-dir")
    assert argv[i + 1].endswith("copywriting")


async def test_不存在的包拒止且不起进程(monkeypatch, tmp_path):
    calls, _ = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=tmp_path / "packs")
    )
    with pytest.raises(ClaudeExecutionError, match="技能包"):
        await r.run("写标题", packs=("nosuch",))
    assert calls == []


async def test_路径穿越拒止(monkeypatch, tmp_path):
    make_pack(tmp_path, "copywriting")
    calls, _ = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=tmp_path / "packs")
    )
    with pytest.raises(ClaudeExecutionError, match="技能包"):
        await r.run("写标题", packs=("../etc",))
    assert calls == []


async def test_permission_mode透传(monkeypatch):
    calls, _ = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings())
    await r.run("任务", permission_mode="plan")
    argv = calls[0]
    i = argv.index("--permission-mode")
    assert argv[i + 1] == "plan"


async def test_有模型且网关运行_注入env且传model(monkeypatch):
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway())
    await r.run("问题", model="glm")
    argv = calls[0]
    assert argv[argv.index("--model") + 1] == "glm"
    assert envs[0] and envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_有模型但网关没跑_降级直连不传model(monkeypatch, caplog):
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway(running=False))
    with caplog.at_level(logging.ERROR):
        await r.run("问题", model="glm")
    assert "--model" not in calls[0]
    assert envs[0] is None  # 降级直连:不注入网关 env
    assert any("网关" in rec.getMessage() for rec in caplog.records)


async def test_无模型_不注入env_现状不变(monkeypatch):
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway())
    await r.run("问题")
    assert envs[0] is None and "--model" not in calls[0]


async def test_env直连_网关off_照传model无env无ERROR(monkeypatch, caplog):
    """C1 forever:env 直连通道与网关状态无关——网关 off 也照传 --model。

    存量视觉路由走 direct_model:不因网关未运行被误判为别名而降级,
    --model 原样传、无网关 env、无 ERROR 假警报。
    """
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway(running=False))
    with caplog.at_level(logging.ERROR):
        await r.run("看图", direct_model="glm-5.3-flash")
    assert calls[0][calls[0].index("--model") + 1] == "glm-5.3-flash"
    assert envs[0] is None  # env 直连:不绑网关
    assert caplog.records == []  # 无 ERROR 假警报


async def test_配了zhipu_key_所有通道都注入子进程env(monkeypatch):
    """连接器 key 通道:packs .mcp.json 的 ${ZHIPU_API_KEY} 由子进程环境展开。"""
    _calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(claude_cwd=Path("."), claude_timeout=5,
                                 zhipu_api_key="zk-1"))
    await r.run("问题")
    assert envs[0] and envs[0]["ZHIPU_API_KEY"] == "zk-1"
    # 不误绑网关:不覆盖 os.environ 已有的 ANTHROPIC_*(本测试进程自身可能带)
    import os
    assert envs[0].get("ANTHROPIC_API_KEY") != "sk-master"
    assert envs[0].get("ANTHROPIC_BASE_URL", os.environ.get(
        "ANTHROPIC_BASE_URL")) == os.environ.get("ANTHROPIC_BASE_URL")


async def test_zhipu_key与网关env并存(monkeypatch):
    _calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(claude_cwd=Path("."), claude_timeout=5,
                                 zhipu_api_key="zk-1"), gateway=FakeGateway())
    await r.run("问题", model="glm")
    assert envs[0]["ZHIPU_API_KEY"] == "zk-1"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_全局默认模型_网关运行_同样注入env(monkeypatch):
    """回归(10-05 定时任务事故):全局默认 claude_model 此前只传 --model
    不注网关 env,CLI 直连对网关别名报 unrecognized_model、退出码 1。
    全局默认与单次别名同规:网关运行即注入 BASE_URL/API_KEY。"""
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(
        Settings(_env_file=None, zhipu_api_key="", claude_cwd=Path("."),
                 claude_timeout=5, claude_model="glm-5.3"),
        gateway=FakeGateway(),
    )
    await r.run("问题")
    assert calls[0][calls[0].index("--model") + 1] == "glm-5.3"
    assert envs[0] and envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_全局默认模型_网关没跑_降级不传model(monkeypatch, caplog):
    """全局默认与单次别名同规:网关未运行时降级默认直连,不硬传别名。"""
    calls, _envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(
        Settings(_env_file=None, zhipu_api_key="", claude_cwd=Path("."),
                 claude_timeout=5, claude_model="glm-5.3"),
        gateway=FakeGateway(running=False),
    )
    with caplog.at_level(logging.ERROR):
        await r.run("问题")
    assert "--model" not in calls[0]
    assert any("网关" in rec.getMessage() for rec in caplog.records)
