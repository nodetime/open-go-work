"""池的「空壳结果」防御。

2026-11-30 实案:上一轮留有后台子 Agent 时,下一条消息喂进去后 CC 先吐了一个
0 轮次的空 result(237 毫秒),真正的工作接着在跑。读循环把空结果当终态结算:
调用方 2 秒拿到空回复,其后的事件没人记账,直到再下一条消息才被算到那一条头上
(账本里 17 次这种结果,5 次是整轮「提问 + 空结果」)。

约定:这一轮还没出过任何内容就来了 result → 先扣住;后续有输出就当没发生,
宽限期内确实没有输出才按空结果结算(不许把请求挂死)。"""
from __future__ import annotations

import asyncio
import json

import pytest
from test_persistent_pool import _assistant, _FakeProc, _Rec, _result

from infrastructure import claude_runner as cr
from infrastructure.claude_runner import _PooledSession


def _empty_result() -> dict:
    """CC 实吐的空壳结果原样(2026-11-30 22:13,第 957 轮)。"""
    return {"type": "result", "subtype": "success", "is_error": False,
            "num_turns": 0, "duration_ms": 237, "result": "", "session_id": "sid-x"}


@pytest.fixture()
def short_grace(monkeypatch):
    """宽限期缩到 0.2 秒:用例里等得起。"""
    monkeypatch.setattr(cr, "_EMPTY_RESULT_GRACE_SEC", 0.2)


def test_空壳结果先扣住_后续有输出就当没发生(short_grace):
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _Rec()
        f = await s.submit("重发的话", rec)
        proc._line(_empty_result())  # 这一轮还没出过任何内容
        await asyncio.sleep(0.05)
        assert not f.done(), "空壳结果不许立刻结算——调用方会拿到空回复"
        assert s.busy, "扣住期间会话仍是忙线,新消息照常排队"
        proc._line(_assistant("真正的回复"))
        proc._line(_result("真正的回复"))
        got = await asyncio.wait_for(f, 1)
        assert got["result"] == "真正的回复"
        # 空壳结果不落账:时间线上这一轮只有真正的回复
        assert [(e["kind"], e["text"]) for e in rec.events] == [
            ("start", ""), ("text", "真正的回复"), ("result", "真正的回复")]
        assert s.idle
        await s.close()

    asyncio.run(scenario())


def test_宽限期内确实没有输出_按空结果结算不挂死(short_grace):
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _Rec()
        f = await s.submit("问", rec)
        proc._line(_empty_result())
        got = await asyncio.wait_for(f, 2)
        assert got["result"] == "" and got["num_turns"] == 0
        assert [e["kind"] for e in rec.events] == ["start", "result"], "结算时结果照常落账"
        assert s.idle, "结算后会话空闲,后面的消息能继续"

    asyncio.run(scenario())


def test_出过内容的轮_空结果照常立刻结算(short_grace):
    """真正的零轮次回复(先有工具往返、最终没说话)不能被扣住。"""
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _Rec()
        f = await s.submit("问", rec)
        proc._line({"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "ok"}]}})
        proc._line(_empty_result())
        got = await asyncio.wait_for(f, 0.1)  # tool_result 已算内容:空结果照常立刻结算
        assert got["num_turns"] == 0

    asyncio.run(scenario())


def test_不记账的轮不扣_压缩照旧秒回(short_grace):
    """/compact 走同一个池,本来就没有内容行;它不传 recorder,不受这道防御影响。"""
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        f = await s.submit("/compact", None)
        proc._line(_result("压缩完"))
        got = await asyncio.wait_for(f, 0.05)
        assert got["result"] == "压缩完"

    asyncio.run(scenario())


def test_扣住期间来了第二条消息_结算后照常喂入(short_grace):
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        f_a = await s.submit("A", _Rec())
        proc._line(_empty_result())
        f_b = await s.submit("B", _Rec())  # A 被扣住:B 只排队
        assert len(proc.stdin.written) == 1
        proc._line(_assistant("答A"))
        proc._line(_result("答A"))
        assert (await asyncio.wait_for(f_a, 1))["result"] == "答A"
        await asyncio.sleep(0.01)
        assert json.loads(proc.stdin.written[1])["message"]["content"] == "B"
        proc._line(_result("答B"))
        assert (await asyncio.wait_for(f_b, 1))["result"] == "答B"

    asyncio.run(scenario())


def test_先来一行空的assistant再空结果_照样扣住(short_grace):
    """961 轮实案(2026-11-30 23:40):CC 冷启动后先吐一行空 assistant(text 为空),
    再吐 0 轮次空 result——「出过内容行」的判定被空文本骗过,2 秒落账空回复。
    判定要看内容行的文本,不看行数。"""
    async def scenario():
        proc = _FakeProc()
        s = _PooledSession("sid-x", ("fp",), proc)
        await s.start()
        rec = _Rec()
        f = await s.submit("问", rec)
        proc._line(_assistant(""))  # 空 text 的 assistant 行:不是真输出
        proc._line(_empty_result())
        await asyncio.sleep(0.05)
        assert not f.done(), "空 assistant 行不算「出过内容」,空结果仍要扣住"
        assert s.busy
        proc._line(_assistant("真正的回复"))
        proc._line(_result("真正的回复"))
        got = await asyncio.wait_for(f, 1)
        assert got["result"] == "真正的回复"

    asyncio.run(scenario())
