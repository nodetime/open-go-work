"""CLI Runner 单测:mock subprocess,验证 --resume 失败的自动降级。

会话接续的可靠性契约:
  - 带 session_id 执行失败(会话过期/不存在)→ 自动去 session 重跑一次
  - 首次执行(无 session)失败 → 不重试,直接抛
  - 超时 → 不重试(重跑只会双倍耗时)
"""
from pathlib import Path

import pytest

from application.ports import ClaudeExecutionError
from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner

OK_JSON = '{"result":"答案","session_id":"s-new"}'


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


def make_runner(monkeypatch, procs: list[FakeProc]) -> list[list[str]]:
    """替换 create_subprocess_exec;返回每次调用的 argv 记录。"""
    calls: list[list[str]] = []

    async def fake_exec(*args: str, **kwargs: object) -> FakeProc:
        calls.append(list(args))
        return procs.pop(0)

    monkeypatch.setattr("infrastructure.claude_runner.asyncio.create_subprocess_exec", fake_exec)
    return calls


def settings() -> Settings:
    return Settings(claude_cwd=Path("."), claude_timeout=5)


async def test_带resume失败_自动降级新会话重跑一次(monkeypatch):
    calls = make_runner(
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
    calls = make_runner(monkeypatch, [FakeProc(1, stderr="api error")])
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeExecutionError):
        await r.run("问题")
    assert len(calls) == 1


async def test_超时不重试_即使带了session(monkeypatch):
    calls = make_runner(monkeypatch, [TimeoutProc()])
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeExecutionError, match="超时"):
        await r.run("问题", session_id="s-1")
    assert len(calls) == 1


async def test_降级重跑也失败_最终抛错(monkeypatch):
    calls = make_runner(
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
    calls = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=root))
    await r.run("写标题", packs=("copywriting",))
    argv = calls[0]
    i = argv.index("--plugin-dir")
    assert argv[i + 1].endswith("copywriting")


async def test_不存在的包拒止且不起进程(monkeypatch, tmp_path):
    calls = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=tmp_path / "packs")
    )
    with pytest.raises(ClaudeExecutionError, match="技能包"):
        await r.run("写标题", packs=("nosuch",))
    assert calls == []


async def test_路径穿越拒止(monkeypatch, tmp_path):
    make_pack(tmp_path, "copywriting")
    calls = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=tmp_path / "packs")
    )
    with pytest.raises(ClaudeExecutionError, match="技能包"):
        await r.run("写标题", packs=("../etc",))
    assert calls == []


async def test_permission_mode透传(monkeypatch):
    calls = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings())
    await r.run("任务", permission_mode="plan")
    argv = calls[0]
    i = argv.index("--permission-mode")
    assert argv[i + 1] == "plan"
