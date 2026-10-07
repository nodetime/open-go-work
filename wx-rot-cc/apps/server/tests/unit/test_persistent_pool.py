"""_PooledSession 用例(ADR-004 D2/D5):FIFO 配对、recorder 轮路由、
崩溃全唤醒、close 幂等。fake 进程注入,不起真 CLI。"""
from __future__ import annotations

import asyncio
import json
import signal

import pytest

from application.ports import ClaudeExecutionError
from infrastructure.claude_runner import _PooledSession


class _Rec:
    """recorder 桩:记录 append。"""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def begin(self) -> int:
        return 1

    def append(self, *, kind: str, tool: str = "", text: str = "", payload: str = "") -> None:
        self.events.append(dict(kind=kind, tool=tool, text=text, payload=payload))


class _FakeStdin:
    """stdin 桩:记录写入;broken 置 True 后写即断管。"""

    def __init__(self) -> None:
        self.written: list[bytes] = []
        self.broken = False

    def write(self, data: bytes) -> None:
        if self.broken:
            raise BrokenPipeError()
        self.written.append(data)

    async def drain(self) -> None:
        return None


class _FakeProc:
    """proc 桩:stdout 用真 StreamReader(可喂行/EOF),信号即终局。"""

    def __init__(self) -> None:
        self.stdin = _FakeStdin()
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


def test_FIFO配对_各轮事件落各recorder():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        recA, recB = _Rec(), _Rec()
        fA = await s.submit("问A", recA)
        fB = await s.submit("问B", recB)
        # 两行 user JSON 都已进 stdin(排队语义:CC 自行按序处理)
        assert [json.loads(w)["message"]["content"] for w in proc.stdin.written] == ["问A", "问B"]
        proc._line(_assistant("先答A"))
        proc._line(_result("终A"))
        proc._line(_assistant("再答B"))
        proc._line(_result("终B"))
        ra, rb = await fA, await fB
        assert ra["result"] == "终A" and rb["result"] == "终B"
        # recorder 轮路由:A 轮事件落 recA,B 轮落 recB;result 行同样
        # 经 _consume 落账(payload 全文是 turns 视图超长回复的唯一载体)
        assert [(e["kind"], e["text"]) for e in recA.events] == [
            ("text", "先答A"), ("result", "终A")]
        assert [(e["kind"], e["text"]) for e in recB.events] == [
            ("text", "再答B"), ("result", "终B")]
        assert s.idle and not s.busy
        await s.close()

    asyncio.run(scenario())


def test_EOF崩溃_在途与排队future全唤醒():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("问A", _Rec())
        fB = await s.submit("问B", _Rec())
        proc.stdout.feed_eof()  # 进程崩了:无 result 直接断流
        for f in (fA, fB):
            with pytest.raises(ClaudeExecutionError):
                await f
        assert s.closed
        await s.close()

    asyncio.run(scenario())


def test_close幂等_SIGTERM优雅_未完成轮报错():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        fA = await s.submit("长任务", _Rec())  # 无 result 在途
        await s.close(grace=2)
        assert proc.signals == [signal.SIGTERM] and not proc.killed
        with pytest.raises(ClaudeExecutionError):
            await fA
        await s.close()  # 幂等:不炸不重复发信号
        assert proc.signals == [signal.SIGTERM]

    asyncio.run(scenario())


def test_stdin断管_submit抛错且进程回收():
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        proc.stdin.broken = True
        with pytest.raises(ClaudeExecutionError):
            await s.submit("问", _Rec())
        assert s.closed  # 断管即回收,不留僵尸

    asyncio.run(scenario())
