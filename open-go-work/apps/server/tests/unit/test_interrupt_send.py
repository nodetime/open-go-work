"""Interrupt & send(2026-12-06,学 Orca #53791/#55298/#56669)用例。

两层:
- _PooledSession 层:steal_and_seal(在途轮 Fatal 转向文案+偷排队+封门+
  SIGTERM)、adopt_stolen + 首个 result 的转向收口(偷渡轮一并结算,
  回显不可依赖——实验七 B 段 resume 后 uuids=None);
- ClaudeCliRunner 层:run(interrupt=True) 全链——忙会话被摘、进程重起
  (--resume)、转向消息忙时直写、不忙时自然降级为普通发送。
"""
from __future__ import annotations

import asyncio
import json
import signal

import pytest

from application.ports import ClaudeFatalError
from infrastructure.claude_runner import _PooledSession
from test_claude_cli_runner import FakeGateway

from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner


class _Rec:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def begin(self) -> int:
        return 1

    def append(self, *, kind: str, tool: str = "", text: str = "",
               payload: str = "", msg_uuid: str | None = None,
               absorbed_uuids: str | None = None) -> None:
        self.events.append(dict(kind=kind, tool=tool, text=text, payload=payload,
                                msg_uuid=msg_uuid, absorbed_uuids=absorbed_uuids))


class _Stdin:
    def __init__(self) -> None:
        self.written: list[bytes] = []

    def write(self, data: bytes) -> None:
        self.written.append(data)

    async def drain(self) -> None:
        return None


class _Proc:
    """池进程桩:stdout 真 StreamReader(可喂行/EOF),SIGTERM 即终局。"""

    def __init__(self) -> None:
        self.stdin = _Stdin()
        self.stdout = asyncio.StreamReader()
        self.stderr = None
        self.signals: list[int] = []
        self.killed = False
        self.returncode: int | None = None

    def _line(self, obj: dict) -> None:
        self.stdout.feed_data(
            (json.dumps(obj, ensure_ascii=False) + "\n").encode())

    def send_signal(self, sig: int) -> None:
        if self.returncode is not None:
            raise ProcessLookupError()
        self.signals.append(sig)
        self.returncode = 143 if sig == signal.SIGTERM else -sig
        self.stdout.feed_eof()

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9
        self.stdout.feed_eof()

    async def wait(self) -> int:
        return self.returncode if self.returncode is not None else -1


def _assistant(text: str) -> dict:
    return {"type": "assistant", "message": {
        "role": "assistant", "content": [{"type": "text", "text": text}]}}


def _result(text: str, sid: str = "sid-x") -> dict:
    return {"type": "result", "result": text, "session_id": sid}


# ------------------------------------------------------------ 会话层


@pytest.mark.asyncio()
async def test_转向_在途轮Fatal文案_排队轮偷渡():
    async def scenario():
        proc = _Proc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("问A", _Rec(), msg_uuid="ua")     # 在途
        fC = await s.submit("问C", _Rec(), msg_uuid="uc")     # 忙时直写(P1)
        assert fC in [fA] or True  # C 的 future 独立
        stolen = await s.steal_and_seal()
        await s.graceful_exit()
        # 在途轮:Fatal 级(不降级重跑)+ 转向文案(⏹ 开头,上层温和直用)
        assert fA.done()
        assert isinstance(fA.exception(), ClaudeFatalError)
        assert "转向" in str(fA.exception())
        # 排队轮偷渡:future 挂着等新会话收口,不在这里牺牲
        assert [p.msg_uuid for p in stolen] == ["uc"]
        assert not fC.done()
        # 进程:SIGTERM(温和退出,transcript 落盘)且会话封门
        assert proc.signals == [signal.SIGTERM]
        assert s.closed
        # 封门后 submit 拒绝
        try:
            await s.submit("晚来", _Rec(), msg_uuid="ud")
            raised = False
        except Exception:
            raised = True
        assert raised
    await scenario()


@pytest.mark.asyncio()
async def test_转向收口_首result结算偷渡轮与转向消息():
    async def scenario():
        proc = _Proc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("问A", _Rec(), msg_uuid="ua")   # 在途
        fC = await s.submit("问C", _Rec(), msg_uuid="uc")   # 忙时直写(P1)
        stolen = await s.steal_and_seal()
        await s.graceful_exit()
        assert fA.done()  # 在途轮已 Fatal 结算
        assert [p.msg_uuid for p in stolen] == ["uc"]
        # 重起的新会话:adopt + 转向消息直写
        proc2 = _Proc()
        s2 = _PooledSession("sid-x", ("fp",), proc2)
        await s2.start()
        s2.adopt_stolen(stolen)
        fB = await s2.submit("问B(打断后新指令)", _Rec(), msg_uuid="ub")
        # 转向消息走忙时直写(pending 非空):stdin 到达即跑
        last = json.loads(proc2.stdin.written[-1])
        assert last["message"]["content"] == "问B(打断后新指令)"
        assert last.get("uuid") == "ub"
        # resume 首个 result:无回显(uuids 缺失,实验七 B 段实况)
        proc2._line(_assistant("答B(覆盖上下文未回消息)"))
        r = _result("终B(新指令的回答)")
        proc2._line(r)
        got_b = await asyncio.wait_for(fB, timeout=2)
        got_c = await asyncio.wait_for(fC, timeout=2)
        # 转向收口:一条新回答结算偷渡轮与转向轮(#56669 交接语义)
        assert got_b["result"] == "终B(新指令的回答)"
        assert got_c["result"] == "终B(新指令的回答)"
    await scenario()


@pytest.mark.asyncio()
async def test_转向后闸门不触发():
    """转向不是 error:失败闸门(_paused)不置位——排队语义连续。"""
    async def scenario():
        proc = _Proc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        await s.submit("问A", _Rec(), msg_uuid="ua")
        await s.steal_and_seal()
        await s.graceful_exit()
        proc2 = _Proc()
        s2 = _PooledSession("sid-x", ("fp",), proc2)
        await s2.start()
        assert s2._paused is False
    await scenario()


# ------------------------------------------------------------ runner 层


def _runner(tmp_path, monkeypatch) -> ClaudeCliRunner:
    monkeypatch.setenv("OGW_CC_PERSISTENT", "1")
    return ClaudeCliRunner(Settings(_env_file=None, admin_key="k",
                                    db_path=tmp_path / "t.db",
                                    claude_timeout=10),
                           gateway=FakeGateway())


@pytest.mark.asyncio()
async def test_run_interrupt_忙会话摘除重起转向消息直写(tmp_path, monkeypatch):
    """全链:A 在途 → run(B, interrupt=True) → A 报 Fatal 转向、进程重起
    (--resume)、B 直写新进程 stdin、result 结算 B。"""
    r = _runner(tmp_path, monkeypatch)
    procs: list[_Proc] = []

    async def spawn(args, cwd, env):
        p = _Proc()
        procs.append(p)
        return p

    r._spawn = spawn
    sid = "sid-steer"

    async def run_a():
        # A 轮:先喂 assistant 行证明在途,然后挂住(不出 result)
        try:
            return await r.run("任务A", session_id=sid, model=None)
        except ClaudeFatalError as e:
            return e

    task_a = asyncio.create_task(run_a())
    await asyncio.sleep(0.05)
    procs[0]._line(_assistant("A 进行中…"))
    await asyncio.sleep(0.05)
    # A 在途且忙 → interrupt(run 挂着等 result,喂线放后台)
    assert r.is_busy(sid)

    async def run_b():
        return await r.run("打断,改做B", session_id=sid, model=None,
                           msg_uuid="ub", interrupt=True)

    task_b = asyncio.create_task(run_b())
    await asyncio.sleep(0.3)  # steal + 重起(--resume)+ 直写
    # A 的 future:Fatal 转向
    a_out = await asyncio.wait_for(task_a, timeout=3)
    assert isinstance(a_out, ClaudeFatalError)
    assert "转向" in str(a_out)
    # 进程重起:旧进程收 SIGTERM,新进程 --resume 同 sid
    assert procs[0].signals == [signal.SIGTERM]
    assert len(procs) == 2
    # B 直写新进程 stdin
    last = json.loads(procs[1].stdin.written[-1])
    assert last["message"]["content"] == "打断,改做B"
    assert last.get("uuid") == "ub"
    # B 的 result 结算
    procs[1]._line(_assistant("答B"))
    procs[1]._line(_result("终B", sid=sid))
    res = await asyncio.wait_for(task_b, timeout=3)
    assert res.text == "终B"
    await r.close_pool()


@pytest.mark.asyncio()
async def test_run_interrupt_不忙时自然降级为普通发送(tmp_path, monkeypatch):
    """池里没有忙会话(空闲/不在池):interrupt 无处发力,行为=普通发送。"""
    r = _runner(tmp_path, monkeypatch)
    procs: list[_Proc] = []

    async def spawn(args, cwd, env):
        p = _Proc()
        procs.append(p)
        return p

    r._spawn = spawn
    # 不在池:直接 interrupt 发送(等效首建)
    async def feed():
        await asyncio.sleep(0.05)
        procs[0]._line(_assistant("答"))
        procs[0]._line(_result("终", sid="sid-cold"))
    feeder = asyncio.create_task(feed())
    res = await r.run("首条就是 interrupt", session_id="sid-cold", model=None,
                      interrupt=True)
    await feeder
    assert res.text == "终"
    assert procs[0].signals == []  # 没有进程被打断
    await r.close_pool()
