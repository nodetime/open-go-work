"""CLI Runner 单测:mock subprocess,验证 --resume 失败的自动降级与网关 env 绑定。

会话接续的可靠性契约:
  - 带 session_id 执行失败(会话过期/不存在)→ 自动去 session 重跑一次
  - 首次执行(无 session)失败 → 不重试,直接抛
  - 超时 → 不重试(重跑只会双倍耗时)

模型-网关绑定契约(ADR-014 单通道):
  - 有 model 且网关运行 → env 注入 ANTHROPIC_BASE_URL/API_KEY + --model
  - 有 model 但网关不可用 → 抛 GatewayUnavailableError(不降级直连,不起进程)
  - 无 model(且无全局默认)→ 不注入 env,现状不变
  - direct_model 直连通道已删除:签名与端口契约均无此参数
"""
import asyncio
import inspect
import json
import logging
from pathlib import Path
from typing import cast

import pytest

from application.ports import (
    ClaudeExecutionError,
    ClaudeFatalError,
    ClaudeRunner,
    GatewayUnavailableError,
)
from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner


@pytest.fixture(autouse=True)
def _one_shot_mode(monkeypatch):
    """本文件全测 one-shot 语义(降级/超时/信号/行缓冲):关长驻池分流,
    池路径的行为在 test_persistent_pool.py 独立覆盖(ADR-004)。"""
    monkeypatch.setenv("OGW_CC_PERSISTENT", "0")


# 安全网配套(ADR-014 D1:所有 spawn 恒绑网关):本文件 runner 默认注入
# FakeGateway 与 tmp db(cc-gateway-settings.json 不落生产 data/);显式
# 传 gateway(含 None 测网关缺席)不受影响。sentinel 区分"没传"与"传 None"。
_GW_DEFAULT = object()


@pytest.fixture(autouse=True)
def _runner_safety_net(tmp_path, monkeypatch):
    orig = ClaudeCliRunner.__init__

    def patched(self, s, *, gateway=_GW_DEFAULT):  # type: ignore[assignment]
        if gateway is _GW_DEFAULT:
            gateway = FakeGateway()
        s.db_path = tmp_path / "t.db"
        orig(self, s, gateway=gateway)

    monkeypatch.setattr(ClaudeCliRunner, "__init__", patched)

# stream-json 事件流(ADR-001):assistant 正文行 + result 终态行
OK_STREAM = (
    '{"type":"assistant","message":{"content":[{"type":"text","text":"答案"}]}}\n'
    '{"type":"result","result":"答案","session_id":"s-new"}\n'
)
OK_JSON = OK_STREAM  # 旧名兼容:既有用例的 stdout 出参


class FakeGateway:
    def __init__(self, running: bool = True, state: str = "running") -> None:
        self.running = running
        self._state = state

    def state(self) -> str:
        return self._state

    def is_running(self) -> bool:
        return self.running

    def base_url(self) -> str:
        return "http://127.0.0.1:4600"

    def api_key(self) -> str:
        return "sk-master"


class _FakeReader:
    """逐行流 reader:模拟 asyncio StreamReader.readline 的最小面。"""

    def __init__(self, data: bytes) -> None:
        self._lines = data.splitlines(keepends=True)

    async def readline(self) -> bytes:
        return self._lines.pop(0) if self._lines else b""

    async def read(self, n: int = -1) -> bytes:
        out = b"".join(self._lines)
        self._lines = []
        return out


class _FakeStdin:
    """stdin 桩:池路径 submit 写行用;one-shot 起进程后即关(closed 记录)。"""

    def __init__(self) -> None:
        self.closed = False

    def write(self, data: bytes) -> None:
        pass

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class FakeProc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = _FakeReader(stdout.encode())
        self.stderr = _FakeReader(stderr.encode())
        self.stdin = _FakeStdin()
        self.killed = False

    async def wait(self) -> int:
        return self.returncode

    def kill(self) -> None:  # 超时路径会调用
        self.killed = True


class _StallReader(_FakeReader):
    """挂起 reader:kill 前 readline 永远挂起(模拟流卡死),kill 后收敛为空。"""

    def __init__(self) -> None:
        super().__init__(b"")
        self.stalled = True

    async def readline(self) -> bytes:
        if self.stalled:
            await asyncio.sleep(9999)
        return b""



class TimeoutProc(FakeProc):
    """stdout 换挂起 reader:整体 deadline 到点触发超时(kill→流收敛)。"""

    def __init__(self) -> None:
        super().__init__()
        self.stdout = _StallReader()

    def kill(self) -> None:
        super().kill()
        self.stdout.stalled = False  # kill 后 read 收敛,err drain 任务能结束


class _OverflowReader(_FakeReader):
    """行缓冲超限 reader:readline 抛 ValueError(单行事件超 limit 的 asyncio 行为)。"""

    async def readline(self) -> bytes:
        raise ValueError("Separator is not found")


class OverflowProc(FakeProc):
    """模拟 stream-json 单行事件超 16MB:readline 即抛 ValueError。"""

    def __init__(self) -> None:
        super().__init__()
        self.stdout = _OverflowReader(b"")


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


def settings(**over) -> Settings:
    """runner 测试 Settings 工厂:over 覆盖项直传(db_path 等)。"""
    return Settings(_env_file=None, zhipu_api_key="", claude_cwd=Path("."),
                    claude_timeout=5, **over)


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


async def test_行缓冲超限_确定性失败_带会话也不重试(monkeypatch):
    """16MB 上限撞的是本次负载,不是会话状态:降级重跑必然二次撞墙。"""
    calls, _ = make_runner(monkeypatch, [OverflowProc()])
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeFatalError, match="行缓冲"):
        await r.run("读大文件", session_id="s-1")
    assert len(calls) == 1  # 不重试


async def test_降级重跑_新轮重锚prompt事件(monkeypatch):
    """调用方只在首轮锚 prompt;降级轮的提问气泡由 run 补(实际重发的 prompt)。"""
    calls, _ = make_runner(
        monkeypatch, [FakeProc(1, stderr="No conversation found"), FakeProc(0, stdout=OK_JSON)]
    )
    r = ClaudeCliRunner(settings())
    rec = _Rec()
    rec.begin()  # 模拟调用方首轮锚定(routes/process_message 的职责)
    await r.run("问题", session_id="s-expired", recorder=rec)
    assert len(calls) == 2 and "--resume" not in calls[1]
    assert rec.begins == [1, 2]  # 降级分支重开了轮
    prompts = [e for e in rec.events if e["kind"] == "prompt"]
    assert len(prompts) == 1 and prompts[0]["text"] == "问题"
    assert prompts[0]["payload"] == "问题"  # 全量保真,不吃 4000 截断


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


async def test_should_reject_pack_when_name_escapes_pack_root(monkeypatch, tmp_path):
    """路径穿越仍是确定性失败:不起进程、不重试。"""
    calls, _ = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=tmp_path / "packs")
    )
    with pytest.raises(ClaudeFatalError, match="技能包"):
        await r.run("写标题", packs=("../evil",))
    assert calls == []


async def test_should_skip_granted_pack_and_still_run_when_dir_missing(monkeypatch, tmp_path):
    """授权了但目录不在(运行时数据漂移):跳过该包照常执行,不让整个项目的消息全部失败。"""
    calls, _ = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(
        Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=tmp_path / "packs")
    )
    await r.run("写标题", packs=("copywriting",))
    dirs = [Path(calls[0][i + 1]).name for i, a in enumerate(calls[0]) if a == "--plugin-dir"]
    assert "copywriting" not in dirs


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


async def test_有模型且网关运行_注入env且传model(monkeypatch, tmp_path):
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(db_path=tmp_path / "t.db"), gateway=FakeGateway())
    await r.run("问题", model="glm")
    argv = calls[0]
    assert argv[argv.index("--model") + 1] == "glm"
    assert envs[0] and envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_网关不可用_抛GatewayUnavailableError不起进程(monkeypatch, caplog):
    """ADR-014 D2:单通道强制——网关 off/failed 不再降级直连。

    异常在 spawn 之前抛出(快速失败),消息含网关 state 与 mode;
    继承 ClaudeFatalError:带 session 也不降级重跑。
    """
    calls, _envs = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway(running=False, state="failed"))
    with caplog.at_level(logging.ERROR), pytest.raises(
            GatewayUnavailableError, match=r"state=failed.*mode=local"):
        await r.run("问题", model="glm", session_id="s-1")
    assert calls == []  # 未起任何进程
    with pytest.raises(GatewayUnavailableError, match="网关"):
        await r.run("问题", model="glm")


def test_GatewayUnavailableError属Fatal族_既有错误处理兼容():
    """继承链:GatewayUnavailableError → ClaudeFatalError → ClaudeExecutionError,
    run() 的重试分层与上层 except ClaudeExecutionError 均按既有语义接住。"""
    assert issubclass(GatewayUnavailableError, ClaudeFatalError)
    assert issubclass(GatewayUnavailableError, ClaudeExecutionError)


async def test_网关未注入_有模型同样快速失败(monkeypatch):
    """无 gateway(测试/精简装配)与网关 off 同语义:不静默直连。"""
    calls, _envs = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        Settings(_env_file=None, zhipu_api_key="", claude_cwd=Path("."),
                 claude_timeout=5, claude_model="glm-5.3"),
        gateway=None)  # 显式缺席(不被安全网 fixture 兜底)
    with pytest.raises(GatewayUnavailableError, match=r"state=absent"):
        await r.run("问题")
    assert calls == []


async def test_无模型可解析_安全网仍绑网关(monkeypatch, tmp_path):
    """ADR-014 D1 安全网:final_model 空(调用方漏传且无全局默认)时
    argv 不带 --model,但 env 恒为网关值、--settings 恒追加——不存在
    裸 spawn 路径(生产实查:claude_model 配错前缀读空曾致静默直连)。"""
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway())  # claude_model 空
    await r.run("问题")
    assert "--model" not in calls[0]
    assert "--settings" in calls[0]
    assert envs[0] and envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_网关不可用_无模型路径同样抛错零spawn(monkeypatch):
    """安全网不分模型有无:网关 failed 时即便 final_model 空也快速失败。"""
    calls, _envs = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway(running=False, state="off"))
    with pytest.raises(GatewayUnavailableError, match=r"state=off"):
        await r.run("问题")
    assert calls == []


async def test_网关通道_argv含settings_文件内容与权限正确(monkeypatch, tmp_path):
    """ADR-014 D2 补实施:CC 启动会用 user settings 的 env 块覆盖继承变量,
    仅父进程注入不够——网关通道须 --settings 文件钉死(env 注入保留)。"""
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(db_path=tmp_path / "t.db"), gateway=FakeGateway())
    await r.run("问题", model="glm")
    argv = calls[0]
    i = argv.index("--settings")
    p = Path(argv[i + 1])
    assert p == tmp_path / "cc-gateway-settings.json"  # 服务数据目录,非 workspace
    data = json.loads(p.read_text("utf-8"))
    assert data == {"env": {
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:4600",
        "ANTHROPIC_API_KEY": "sk-master"}}
    assert p.stat().st_mode & 0o777 == 0o600
    # 父进程 env 注入保留(双层保险)
    assert envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_网关key绝不进argv(monkeypatch, tmp_path):
    """key 走 0600 文件:argv 任一项(ps 可见面)不得含 key 明文。"""
    calls, _envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(db_path=tmp_path / "t.db"), gateway=FakeGateway())
    await r.run("问题", model="glm")
    assert all("sk-master" not in a for a in calls[0])


async def test_所有spawn恒追加settings_无裸进程路径(monkeypatch):
    """安全网反向断言:无论模型解析结果如何,argv 必带 --settings(旧
    "非网关通道不追加"语义已随 D1 安全网废弃,不存在第二条路)。"""
    calls, _envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=FakeGateway())  # claude_model 空
    await r.run("问题")
    assert "--settings" in calls[0]


async def test_settings文件随网关端点变化刷新(monkeypatch, tmp_path):
    """网关 url/key 变化 → 同一文件按内容差异重写(无残留旧端点)。"""

    class OtherGateway(FakeGateway):
        def base_url(self) -> str:
            return "http://10.0.0.8:4000"

    calls, _envs = make_runner(
        monkeypatch, [FakeProc(0, stdout=OK_JSON), FakeProc(0, stdout=OK_JSON)])
    db = tmp_path / "t.db"
    r = ClaudeCliRunner(settings(db_path=db), gateway=FakeGateway())
    await r.run("一", model="glm")
    p = tmp_path / "cc-gateway-settings.json"
    assert json.loads(p.read_text("utf-8"))["env"]["ANTHROPIC_BASE_URL"] == (
        "http://127.0.0.1:4600")
    r2 = ClaudeCliRunner(settings(db_path=db), gateway=OtherGateway())
    await r2.run("二", model="glm")
    now = json.loads(p.read_text("utf-8"))["env"]["ANTHROPIC_BASE_URL"]
    assert now == "http://10.0.0.8:4000"  # 刷新生效
    assert calls[1][calls[1].index("--settings") + 1] == str(p)


def test_direct_model通道已删除_新旧契约签名均无此参数():
    """ADR-014 D2:direct_model 参数从实现与端口契约同步移除,
    旧调用传此参将直接 TypeError(不再有静默直连语义)。"""
    for fn in (ClaudeCliRunner.run, ClaudeRunner.run):
        assert "direct_model" not in inspect.signature(fn).parameters


async def test_配了zhipu_key_所有通道都注入子进程env(monkeypatch):
    """连接器 key 通道:packs .mcp.json 的 ${ZHIPU_API_KEY} 由子进程环境展开;
    D1 安全网下网关 env 恒随行(与 zhipu key 并存)。"""
    _calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(_env_file=None, claude_cwd=Path("."),
                                 claude_timeout=5, zhipu_api_key="zk-1"))
    await r.run("问题")
    assert envs[0] and envs[0]["ZHIPU_API_KEY"] == "zk-1"
    assert envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_zhipu_key与网关env并存(monkeypatch, tmp_path):
    _calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(_env_file=None, claude_cwd=Path("."), claude_timeout=5,
                                 db_path=tmp_path / "t.db",
                                 zhipu_api_key="zk-1"), gateway=FakeGateway())
    await r.run("问题", model="glm")
    assert envs[0]["ZHIPU_API_KEY"] == "zk-1"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_全局默认模型_网关运行_同样注入env(monkeypatch, tmp_path):
    """回归(10-05 定时任务事故):全局默认 claude_model 此前只传 --model
    不注网关 env,CLI 直连对网关别名报 unrecognized_model、退出码 1。
    全局默认与单次别名同规:网关运行即注入 BASE_URL/API_KEY。
    ADR-014 后 claude_model 语义=网关别名,值无需改。"""
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(
        Settings(_env_file=None, zhipu_api_key="", claude_cwd=Path("."),
                 claude_timeout=5, claude_model="glm-5.3",
                 db_path=tmp_path / "t.db"),
        gateway=FakeGateway(),
    )
    await r.run("问题")
    assert calls[0][calls[0].index("--model") + 1] == "glm-5.3"
    assert envs[0] and envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"


async def test_全局默认模型_网关没跑_同样快速失败(monkeypatch):
    """全局默认与单次别名同规:网关不可用抛 GatewayUnavailableError。"""
    calls, _envs = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        Settings(_env_file=None, zhipu_api_key="", claude_cwd=Path("."),
                 claude_timeout=5, claude_model="glm-5.3"),
        gateway=FakeGateway(running=False, state="off"),
    )
    with pytest.raises(GatewayUnavailableError, match=r"state=off"):
        await r.run("问题")
    assert calls == []


async def test_池空compact_绑网关argv与env(monkeypatch, tmp_path):
    """ADR-014 D1 补:compact 池空重起不再是直连裸进程——argv 带全局默认
    --model 与 --settings 覆盖文件,env 注网关值(user settings 直连失效)。"""
    monkeypatch.setenv("OGW_CC_PERSISTENT", "1")  # 池路径(本文件默认关)
    calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(
        settings(db_path=tmp_path / "t.db", claude_model="glm-5.3"),
        gateway=FakeGateway())
    result = await r.compact("sid-compact", cwd=str(tmp_path))
    assert result.text == "答案"
    argv = calls[0]
    assert "--resume" in argv and "sid-compact" in argv
    assert argv[argv.index("--model") + 1] == "glm-5.3"  # 全局默认别名
    p = Path(argv[argv.index("--settings") + 1])
    assert p == tmp_path / "cc-gateway-settings.json"
    assert envs[0] and envs[0]["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"
    assert envs[0]["ANTHROPIC_API_KEY"] == "sk-master"
    await r.close_pool()


async def test_网关不可用compact_抛错不起进程(monkeypatch, tmp_path):
    """compact 与主链同规:网关 failed 时 spawn 前抛 GatewayUnavailableError。"""
    monkeypatch.setenv("OGW_CC_PERSISTENT", "1")
    calls, _envs = make_runner(monkeypatch, [])
    r = ClaudeCliRunner(
        settings(db_path=tmp_path / "t.db", claude_model="glm-5.3"),
        gateway=FakeGateway(running=False, state="failed"))
    with pytest.raises(GatewayUnavailableError, match=r"state=failed.*mode=local"):
        await r.compact("sid-compact", cwd=str(tmp_path))
    assert calls == []  # 未起任何进程(含裸进程)


async def test_池空compact_带传入的模型别名(monkeypatch, tmp_path):
    """compact(model=...) 池空分支:调用方解析的别名优先于全局默认。"""
    monkeypatch.setenv("OGW_CC_PERSISTENT", "1")
    calls, _envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(
        settings(db_path=tmp_path / "t.db", claude_model="glm-5.3"),
        gateway=FakeGateway())
    await r.compact("sid-c", cwd=str(tmp_path), model="m-fast")
    argv = calls[0]
    assert argv[argv.index("--model") + 1] == "m-fast"  # 传入别名,非全局默认
    assert "--settings" in argv
    await r.close_pool()


async def test_非常驻compact_带传入的模型别名(monkeypatch, tmp_path):
    """compact(model=...) 非常驻分支(_exec):同款传参,argv 带 --model。"""
    monkeypatch.setenv("OGW_CC_PERSISTENT", "0")  # 本测试显式走 one-shot
    calls, _envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(
        settings(db_path=tmp_path / "t.db", claude_model="glm-5.3"),
        gateway=FakeGateway())
    await r.compact("sid-c2", cwd=str(tmp_path), model="m-fast")
    argv = calls[0]
    assert argv[argv.index("--model") + 1] == "m-fast"
    assert "--settings" in argv


class _Rec:
    """recorder 桩:记录 append 调用序列与 begin 开轮次数。"""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.begins: list[int] = []

    def begin(self) -> int:
        n = len(self.begins) + 1
        self.begins.append(n)
        return n

    def append(self, *, kind: str, tool: str = "", text: str = "", payload: str = "",
               msg_uuid: str | None = None,
               absorbed_uuids: str | None = None) -> None:
        self.events.append(dict(kind=kind, tool=tool, text=text, payload=payload,
                                msg_uuid=msg_uuid, absorbed_uuids=absorbed_uuids))

    def bind_outbound(self, outbound_id: int) -> None:
        pass


STREAM_FULL = (
    '{"type":"assistant","message":{"content":[{"type":"thinking","thinking":"嗯"}'
    ',{"type":"text","text":"查一下"},{"type":"tool_use","name":"Read"'
    ',"input":{"file_path":"/a/b.py"}}]}}\n'
    '{"type":"user","message":{"content":[{"type":"tool_result","content":"file 40 lines"}]}}\n'
    '{"type":"assistant","message":{"content":[{"type":"text","text":"答案"}]}}\n'
    '{"type":"result","result":"答案","session_id":"s-new"}\n'
)


async def test_事件流_逐块拆分落账_recorder收到工具与文本(monkeypatch):
    rec = _Rec()
    make_runner(monkeypatch, [FakeProc(0, stdout=STREAM_FULL)])
    r = ClaudeCliRunner(settings())
    result = await r.run("问题", recorder=rec)
    assert result.text == "答案" and result.session_id == "s-new"
    kinds = [(e["kind"], e["tool"]) for e in rec.events]
    assert kinds == [
        ("start", ""),  # 进程登记即落(已交给 CC),先于任何流事件
        ("thinking", ""), ("text", ""), ("tool_use", "Read"),
        ("tool_result", ""), ("text", ""), ("result", ""),
    ]
    tu = rec.events[3]
    assert "b.py" in tu["text"]  # tool_use 摘要取首个入参值


async def test_无recorder_事件流照常解析零影响(monkeypatch):
    make_runner(monkeypatch, [FakeProc(0, stdout=STREAM_FULL)])
    r = ClaudeCliRunner(settings())
    result = await r.run("问题")
    assert result.text == "答案"


async def test_one_shot进程登记后落start_先于任何流事件(monkeypatch):
    """one-shot 路径 prompt 走命令行参数、没有 stdin:start 是「已交给 CC」
    的唯一留痕,须在进程登记(_active)之后、读流之前落——排在全部流事件前。"""
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=STREAM_FULL)])
    r = ClaudeCliRunner(settings())
    await r.run("问题", recorder=rec)
    assert rec.events[0]["kind"] == "start"


class _ExplodingOnStartRec(_Rec):
    """append 遇 start 抛错:落账失败不许影响执行主流程。"""

    def __init__(self) -> None:
        super().__init__()
        self.tried_start = False

    def append(self, *, kind: str, **kw) -> None:
        if kind == "start":
            self.tried_start = True
            raise RuntimeError("账本写不进")
        super().append(kind=kind, **kw)


async def test_start落账失败_one_shot照常执行到终态(monkeypatch):
    rec = _ExplodingOnStartRec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=STREAM_FULL)])
    r = ClaudeCliRunner(settings())
    result = await r.run("问题", recorder=rec)
    assert result.text == "答案"
    assert rec.tried_start, "确实尝试过落 start"
    assert [e["kind"] for e in rec.events][-1] == "result"  # 流事件照常落账


async def test_坏行静默跳过_不影响终态(monkeypatch, caplog):
    """跳过不炸流,但不能零日志:线上丢事件时要能定位(账本 H3)。"""
    stream = "not-json\n" + OK_JSON
    make_runner(monkeypatch, [FakeProc(0, stdout=stream)])
    r = ClaudeCliRunner(settings())
    with caplog.at_level(logging.WARNING):
        result = await r.run("问题", recorder=_Rec())
    assert result.text == "答案"
    assert any("坏行" in rec.getMessage() for rec in caplog.records)


async def test_tool_use摘要只认字符串入参_非字符串不产repr(monkeypatch):
    """H4:Edit 的 edits 是 list,str(v) 会产 "[{...}]" Python repr。"""
    stream = (
        '{"type":"assistant","message":{"content":[{"type":"tool_use",'
        '"name":"Edit","input":{"edits":[{"old":"a"}],'
        '"file_path":"/x/b.py"}}]}}\n' + OK_JSON
    )
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=stream)])
    r = ClaudeCliRunner(settings())
    await r.run("改", recorder=rec)
    tu = next(e for e in rec.events if e["kind"] == "tool_use")
    assert tu["text"] == "/x/b.py"  # 取首个字符串入参,不是 "[{...}]"


async def test_result终态落账_全文进payload不受4000截断(monkeypatch):
    """超长回复刷新后不再永久截尾:text 列截断摘要,payload 全量保真。"""
    long_reply = "字" * 5000
    stream = (
        '{"type":"assistant","message":{"content":[{"type":"text","text":"部分"}]}}\n'
        f'{{"type":"result","result":"{long_reply}","session_id":"s-new"}}\n'
    )
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=stream)])
    r = ClaudeCliRunner(settings())
    result = await r.run("问题", recorder=rec)
    assert result.text == long_reply
    finals = [e for e in rec.events if e["kind"] == "result"]
    assert len(finals) == 1
    assert finals[0]["text"] == long_reply[:4000]  # 摘要列截断
    assert long_reply in finals[0]["payload"]  # payload 全文


async def test_one_shot带msg_uuid_留空不炸(monkeypatch):
    """P0 S1:one-shot 的 prompt 走命令行参数,uuid 无法随行——msg_uuid
    收下但忽略(对账退回旧行为),绝不因多传一个参数炸掉执行。"""
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings())
    result = await r.run("问题", recorder=rec, msg_uuid="u-oneshot")
    assert result.text == "答案"  # 执行照常到终态
    # one-shot 无 stdin 喂 user 行:对账字段全空(prompt 由调用方落,不在此链)
    assert all(e["msg_uuid"] is None and e["absorbed_uuids"] is None
               for e in rec.events)


async def test_result带user_message_uuids_落账absorbed(monkeypatch):
    """P0 S1:result 顶层的 user_message_uuids 回显(吸收顺序)落对账列。"""
    stream = (
        '{"type":"result","result":"答","session_id":"s-new",'
        '"user_message_uuids":["u-1","u-2"]}\n'
    )
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=stream)])
    r = ClaudeCliRunner(settings())
    await r.run("问题", recorder=rec)
    res = [e for e in rec.events if e["kind"] == "result"]
    assert json.loads(res[0]["absorbed_uuids"]) == ["u-1", "u-2"]


async def test_降级重跑_prompt重锚带上msg_uuid(monkeypatch):
    """P0 S1:降级重跑分支重开一轮补 prompt 时,msg_uuid 一并带上——
    对账锚的是「这条消息」,不是「第几次尝试」。"""
    calls, _ = make_runner(
        monkeypatch, [FakeProc(1, stderr="No conversation found"), FakeProc(0, stdout=OK_JSON)]
    )
    r = ClaudeCliRunner(settings())
    rec = _Rec()
    rec.begin()  # 模拟调用方首轮锚定(routes/process_message 的职责)
    await r.run("问题", session_id="s-expired", recorder=rec, msg_uuid="u-retry")
    assert len(calls) == 2
    prompts = [e for e in rec.events if e["kind"] == "prompt"]
    assert len(prompts) == 1 and prompts[0]["msg_uuid"] == "u-retry"


async def test_信号杀死不降级重跑_急停即停(monkeypatch):
    """急停/OOM 强杀:被信号终止与负载无关也不该重跑,直抛确定性失败。"""
    calls, _ = make_runner(monkeypatch, [FakeProc(-9)])
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeFatalError, match="已停止"):
        await r.run("干活", session_id="s-1")
    assert len(calls) == 1  # 急停后绝不再起进程


async def test_err_task挂起_超时收敛不挂死(monkeypatch):
    """kill 后 MCP 孙进程可能持 stderr 不 EOF:err_task 必须有超时兜底。"""
    import infrastructure.claude_runner as cr

    monkeypatch.setattr(cr, "ERR_DRAIN_TIMEOUT", 0.05)

    class _StallErrReader(_FakeReader):
        async def read(self, n: int = -1) -> bytes:
            await asyncio.sleep(9999)
            return b""

    proc = FakeProc(0, stdout=OK_JSON)
    proc.stderr = _StallErrReader(b"")
    make_runner(monkeypatch, [proc])
    r = ClaudeCliRunner(settings())
    result = await r.run("问题")  # 能返回即没挂死
    assert result.text == "答案"


async def test_子进程OSError归入Fatal不裸穿(monkeypatch):
    """fork 失败/EMFILE 等裸 OSError 也要走端口契约的确定性失败。"""

    async def fake_exec(*args: str, **kwargs: object) -> FakeProc:
        raise PermissionError("no more fds")

    monkeypatch.setattr(
        "infrastructure.claude_runner.asyncio.create_subprocess_exec", fake_exec)
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeFatalError, match="子进程"):
        await r.run("问题", session_id="s-1")


async def test_result终态is_error_按执行失败抛(monkeypatch):
    """退出码 0 但终态带 is_error:错误文本不能当正常回复发给用户。"""
    stream = (
        '{"type":"result","result":"上下文超限","session_id":"s-new",'
        '"is_error":true}\n'
    )
    make_runner(monkeypatch, [FakeProc(0, stdout=stream)])
    r = ClaudeCliRunner(settings())
    with pytest.raises(ClaudeExecutionError, match="上下文超限"):
        await r.run("问题")


async def test_tool_result超大payload截断落账(monkeypatch):
    """Write 类工具整份文件回显:payload 落库必须有界,防事件表无界膨胀。"""
    big = "x" * 300_000
    stream = (
        '{"type":"user","message":{"content":[{"type":"tool_result","content":"'
        + big + '"}]}}\n' + OK_JSON
    )
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=stream)])
    r = ClaudeCliRunner(settings())
    await r.run("问题", recorder=rec)
    tr = next(e for e in rec.events if e["kind"] == "tool_result")
    assert len(tr["payload"]) < 300_000  # 截断
    assert "截断" in tr["payload"]
    assert tr["text"] == big[:4000]  # 摘要列照旧


async def test_网关env显式覆盖项目settings与继承变量(monkeypatch, tmp_path):
    """ADR-014 D2:子进程 env 里网关 ANTHROPIC_* 显式覆盖项目
    .claude/settings.json 的 env 段同名变量——漏注回落=静默直连,必须杜绝。"""
    proj = tmp_path / "proj"
    (proj / ".claude").mkdir(parents=True)
    (proj / ".claude" / "settings.json").write_text(
        '{"env": {"ANTHROPIC_BASE_URL": "http://legacy-direct",'
        ' "ANTHROPIC_API_KEY": "sk-legacy"}}', encoding="utf-8")
    _calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(db_path=proj / "srv" / "t.db"), gateway=FakeGateway())
    await r.run("问题", model="glm", cwd=str(proj))
    merged = envs[0]
    assert merged is not None
    assert merged["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"  # 网关赢
    assert merged["ANTHROPIC_API_KEY"] == "sk-master"
    assert "legacy-direct" not in str(merged) and "sk-legacy" not in str(merged)


async def test_密钥模式落账前脱敏(monkeypatch):
    """CC 排查问题时会 cat 配置文件:密钥明文落库=永久泄露面。"""
    secret_line = (
        '{"type":"user","message":{"content":[{"type":"tool_result",'
        '"content":"OSS_SECRET_ACCESS_KEY=abc123def456ghi789xyz\\n'
        'key sk-abcdefghijklmnop1234 ok"}]}}\n'
    )
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=secret_line + OK_JSON)])
    r = ClaudeCliRunner(settings())
    await r.run("排查", recorder=rec)
    tr = next(e for e in rec.events if e["kind"] == "tool_result")
    blob = tr["text"] + tr["payload"]
    assert "abc123def456ghi789xyz" not in blob  # 原钥绝不落库
    assert "sk-abcdefghijklmnop1234" not in blob
    assert "REDACTED" in blob


def test_redact_env_任意格式网关key按键名打码():
    """调度快照脱敏(线上实查补洞):自定义 master key 不一定带 sk- 前缀,
    按值格式打码有洞——键名含 KEY/TOKEN/SECRET/PASSWORD 即整值打码。"""
    plain = "my-plain-master-key-1234567890"  # 无 sk- 前缀,格式任意
    out = ClaudeCliRunner._redact_env({"ANTHROPIC_API_KEY": plain})
    assert out["ANTHROPIC_API_KEY"] == "***REDACTED***"
    for key in ("GATEWAY_TOKEN", "CLIENT_SECRET", "DB_PASSWORD",
                "anthropic_api_key"):  # 大小写不敏感
        assert ClaudeCliRunner._redact_env({key: "v"})[key] == "***REDACTED***"


def test_redact_env_ZHIPU_KEY被打码():
    """线上实测回归:49 字明文 ZHIPU_API_KEY 曾按值格式漏出。"""
    out = ClaudeCliRunner._redact_env({"ZHIPU_API_KEY": "x" * 49})
    assert out["ZHIPU_API_KEY"] == "***REDACTED***"
    assert "x" * 10 not in str(out)


def test_redact_env_非密钥键原样保留():
    """非密钥键(URL/超时等)不打码;普通值内嵌的密钥格式仍走模式兜底。"""
    out = ClaudeCliRunner._redact_env({
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:4000",
        "MCP_TIMEOUT": "600000",
        "PLAIN_NOTE": "token=sk-abcdefghijklmnop1234",  # 非密钥键,值走格式兜底
    })
    assert out["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4000"
    assert out["MCP_TIMEOUT"] == "600000"
    assert "sk-abcdefghijklmnop1234" not in out["PLAIN_NOTE"]  # 模式兜底仍生效


async def test_调度快照_网关env密钥按键名打码(monkeypatch):
    """链路级:真实 run 后 last_dispatch 的 env 里,任意格式网关 key 已打码,
    BASE_URL 原样(快照在管理台可查看、可一键复制,明文=泄露面)。"""

    class PlainKeyGateway(FakeGateway):
        def api_key(self) -> str:
            return "my-plain-master-key-1234567890"  # 无 sk- 前缀

    make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings(), gateway=PlainKeyGateway())
    await r.run("问题", model="glm")
    env = r.last_dispatch()["env"]
    assert env["ANTHROPIC_API_KEY"] == "***REDACTED***"
    assert "my-plain-master-key" not in str(env)
    assert env["ANTHROPIC_BASE_URL"] == "http://127.0.0.1:4600"


def test_pool_link_如实报告三态():
    """pool_link:不在池/已收 → None;池中 → alive+busy+idle_sec。"""
    from config import Settings
    from infrastructure.claude_runner import ClaudeCliRunner, _PooledSession
    runner = ClaudeCliRunner(Settings(_env_file=None))
    assert runner.pool_link("不在池") is None
    s = _PooledSession("sid-1", ("fp",), FakeProc())
    runner._pool["sid-1"] = s
    link = runner.pool_link("sid-1")
    assert link is not None and link["alive"] is True
    assert link["busy"] is False and link["idle_sec"] >= 0
    s._current = object()  # 有在途轮 → busy
    assert runner.pool_link("sid-1")["busy"] is True
    s.closed = True  # 已收
    assert runner.pool_link("sid-1") is None


async def test_should_mount_platform_pack_after_granted_packs_when_spawning(monkeypatch, tmp_path):
    root = make_pack(tmp_path, "copywriting")
    calls, _ = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(claude_cwd=Path("."), claude_timeout=5, pack_root=root))
    await r.run("写标题", packs=("copywriting",))
    argv = calls[0]
    dirs = [Path(argv[i + 1]).name for i, a in enumerate(argv) if a == "--plugin-dir"]
    from infrastructure.claude_runner import PLATFORM_PACKS

    assert dirs == ["copywriting", *PLATFORM_PACKS]  # 授权包在前,平台包按序常驻追加


async def test_should_skip_platform_pack_when_missing(monkeypatch, tmp_path):
    import infrastructure.claude_runner as cr

    monkeypatch.setattr(cr, "BUILTIN_PACK_ROOT", tmp_path / "nowhere")
    calls, _ = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(Settings(claude_cwd=Path("."), claude_timeout=5,
                                 pack_root=tmp_path / "packs"))
    await r.run("hi")
    assert "--plugin-dir" not in calls[0]


# CC 拒绝 root 跑 bypassPermissions,除非声明身处有意隔离的环境(2.1.322 源码
# isRootOutsideDeliberateSandbox:uid==0 且 IS_SANDBOX!="1")。本测试进程可能
# 继承了宿主的 IS_SANDBOX(以 root 跑的 CC 会话即如此),先剥掉才测得出真红。
@pytest.mark.parametrize("persistent", ["1", "0"], ids=["池路径", "one-shot"])
async def test_should_inject_is_sandbox_when_service_runs_as_root(monkeypatch, persistent):
    monkeypatch.setenv("OGW_CC_PERSISTENT", persistent)
    monkeypatch.delenv("IS_SANDBOX", raising=False)
    monkeypatch.setattr("infrastructure.claude_runner.os.geteuid", lambda: 0)
    _calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    r = ClaudeCliRunner(settings())
    await r.run("问题", new_session_id="sid-root", permission_mode="bypassPermissions")
    await r.close_pool()
    assert envs[0] is not None and envs[0].get("IS_SANDBOX") == "1"


async def test_should_not_inject_is_sandbox_when_service_runs_as_non_root(monkeypatch):
    """非 root 部署(如线上 admin 用户)行为不变:不替 CC 声明沙箱。"""
    monkeypatch.delenv("IS_SANDBOX", raising=False)
    monkeypatch.setattr("infrastructure.claude_runner.os.geteuid", lambda: 1000)
    _calls, envs = make_runner(monkeypatch, [FakeProc(0, stdout=OK_JSON)])
    await ClaudeCliRunner(settings()).run("问题", permission_mode="bypassPermissions")
    assert "IS_SANDBOX" not in (envs[0] or {})


async def test_should_close_stdin_when_one_shot_spawned(monkeypatch):
    """one-shot 的 prompt 走命令行:stdin 管道不关,CC 干等 3 秒并告警
    "no stdin data received in 3s"(实测 2.1.322);起进程后立即关 = 无管道输入。"""
    proc = FakeProc(0, stdout=OK_JSON)
    make_runner(monkeypatch, [proc])
    await ClaudeCliRunner(settings()).run("问题")
    assert proc.stdin.closed


# ---- 每轮更改:CC 工具结果自带的补丁(tool_use_result.structuredPatch)落成 edit_patch 事件 ----
def _user_event(tool_use_result: dict | None, tool_use_id: str = "toolu_E") -> str:
    ev: dict = {"type": "user", "message": {"content": [
        {"type": "tool_result", "tool_use_id": tool_use_id, "content": "ok"}]}}
    if tool_use_result is not None:
        ev["tool_use_result"] = tool_use_result
    return json.dumps(ev, ensure_ascii=False) + "\n"


async def _patches(monkeypatch, tool_use_result: dict | None) -> list[dict]:
    rec = _Rec()
    rec.begin()
    make_runner(monkeypatch, [FakeProc(0, stdout=_user_event(tool_use_result) + OK_STREAM)])
    await ClaudeCliRunner(settings()).run("问题", recorder=rec)
    return [e for e in rec.events if e["kind"] == "edit_patch"]


_EDIT_RESULT = {
    "filePath": "/w/a.py", "oldString": "old", "newString": "new1\nnew2",
    "originalFile": "ORIGINAL-FULL-TEXT",
    "structuredPatch": [{"oldStart": 3, "oldLines": 2, "newStart": 3, "newLines": 3,
                         "lines": [" ctx", "-old", "+new1", "+new2"]}],
}


async def test_should_record_edit_patch_when_tool_result_has_structured_patch(monkeypatch):
    patches = await _patches(monkeypatch, _EDIT_RESULT)
    assert len(patches) == 1
    body = json.loads(patches[0]["payload"])
    assert (body["ref"], body["file_path"], body["kind"]) == ("toolu_E", "/w/a.py", "update")
    assert (body["added"], body["removed"], body["truncated"]) == (2, 1, False)
    assert body["hunks"][0]["old_start"] == 3
    assert body["hunks"][0]["lines"] == [" ctx", "-old", "+new1", "+new2"]


async def test_should_not_store_original_file_when_recording_patch(monkeypatch):
    """originalFile 是整份原文件:只落补丁行,原文不进账本。"""
    patches = await _patches(monkeypatch, _EDIT_RESULT)
    assert "ORIGINAL-FULL-TEXT" not in patches[0]["payload"]


async def test_should_record_create_patch_when_write_creates_file(monkeypatch):
    """Write 新建时 CC 给的补丁为空:内容整份按新增行入块。"""
    patches = await _patches(monkeypatch, {"type": "create", "filePath": "/w/n.txt",
                                           "content": "l1\nl2\n", "structuredPatch": []})
    body = json.loads(patches[0]["payload"])
    assert (body["kind"], body["added"], body["removed"]) == ("create", 2, 0)
    assert body["hunks"][0]["lines"] == ["+l1", "+l2"]


async def test_should_cap_patch_lines_when_patch_is_huge(monkeypatch):
    """计数按全部行(精确),落库的行封顶 2000(标 truncated)。"""
    huge = {"filePath": "/w/big.txt", "structuredPatch": [
        {"oldStart": 1, "oldLines": 0, "newStart": 1, "newLines": 2500, "lines": ["+x"] * 2500}]}
    body = json.loads((await _patches(monkeypatch, huge))[0]["payload"])
    assert body["added"] == 2500
    assert sum(len(h["lines"]) for h in body["hunks"]) == 2000
    assert body["truncated"] is True


async def test_should_redact_secrets_when_patch_contains_keys(monkeypatch):
    leaky = {"filePath": "/w/.env", "structuredPatch": [
        {"oldStart": 1, "oldLines": 0, "newStart": 1, "newLines": 1,
         "lines": ["+OSS_SECRET_ACCESS_KEY=abc123def456ghi789"]}]}
    patches = await _patches(monkeypatch, leaky)
    assert "abc123def456ghi789" not in patches[0]["payload"]


async def test_should_not_record_patch_when_tool_result_has_no_patch(monkeypatch):
    assert await _patches(monkeypatch, None) == []
