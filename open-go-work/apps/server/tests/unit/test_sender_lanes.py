"""SenderLanes 用例:per-sender FIFO 串行 + 忙时立即回执(消灭长任务期石沉大海)。

三个承诺:
1. 同 sender 依次执行且有序(防 CC resume 同会话分叉)
2. 前一条执行中,新消息立即回执忙提示(不等执行完)
3. 不同 sender 互不阻塞(并发)
"""
from __future__ import annotations

import asyncio

from application.lanes import SenderLanes
from domain.message import InboundMessage


def msg(sender: str, text: str = "hi") -> InboundMessage:
    return InboundMessage(sender=sender, text=text, context_token="", sender_name="")


class Recorder:
    """emit 替身:可挂起指定消息,记录 (sender, text) 完成序。"""

    def __init__(self) -> None:
        self.order: list[tuple[str, str]] = []
        self.gates: dict[str, asyncio.Event] = {}
        self.done: list[asyncio.Event] = []

    def gate(self, sender: str) -> asyncio.Event:
        e = asyncio.Event()
        self.gates[sender] = e
        return e

    async def emit(self, m: InboundMessage) -> None:
        if m.sender in self.gates:
            await self.gates[m.sender].wait()
        self.order.append((m.sender, m.text))
        e = asyncio.Event()
        e.set()
        self.done.append(e)


class AckRecorder:
    def __init__(self) -> None:
        self.texts: list[str] = []

    async def ack(self, m: InboundMessage, text: str) -> None:
        self.texts.append(text)


def lanes(rec: Recorder, ack: AckRecorder) -> SenderLanes:
    return SenderLanes(
        emit=rec.emit, ack=ack.ack,
        busy_text="⏳ 还在干上一个活({min} 分钟),这条已记录,完成即依次处理")


async def test_同sender串行且有序():
    rec, ack = Recorder(), AckRecorder()
    g = rec.gate("u")  # 第一条挂起,验证第二条不会插队执行
    ln = lanes(rec, ack)
    ln.submit(msg("u", "1"))
    ln.submit(msg("u", "2"))
    ln.submit(msg("u", "3"))
    await asyncio.sleep(0)  # 让 lane 起跑、回执落账
    assert rec.order == []  # 全被第一条挡住
    assert len(ack.texts) == 2  # 2、3 都收到忙回执
    g.set()
    await asyncio.sleep(0.05)
    assert rec.order == [("u", "1"), ("u", "2"), ("u", "3")]


async def test_忙回执带分钟数_不足一分钟按1():
    rec, ack = Recorder(), AckRecorder()
    rec.gate("u")
    ln = lanes(rec, ack)
    ln.submit(msg("u", "1"))
    ln.submit(msg("u", "2"))
    await asyncio.sleep(0)
    assert "1 分钟" in ack.texts[0]  # 刚起步:不足 1 分钟按 1


async def test_不同sender互不阻塞():
    rec, ack = Recorder(), AckRecorder()
    rec.gate("a")  # a 挂起
    ln = lanes(rec, ack)
    ln.submit(msg("a", "a1"))
    ln.submit(msg("b", "b1"))
    await asyncio.sleep(0.05)
    assert rec.order == [("b", "b1")]  # b 不等 a
    assert ack.texts == []  # b 不算忙


async def test_队列消化后再来不回忙():
    rec, ack = Recorder(), AckRecorder()
    ln = lanes(rec, ack)
    ln.submit(msg("u", "1"))
    await asyncio.sleep(0.05)  # 1 已执行完
    ln.submit(msg("u", "2"))
    await asyncio.sleep(0.05)
    assert rec.order == [("u", "1"), ("u", "2")]
    assert ack.texts == []  # 空闲提交无忙回执


async def test_连发三条_一条执行两条回执():
    """现场复现:一次发 3 条,首条执行、后两条立即回执(不再石沉大海)。"""
    rec, ack = Recorder(), AckRecorder()
    rec.gate("u")
    ln = lanes(rec, ack)
    for i in range(3):
        ln.submit(msg("u", str(i)))
    await asyncio.sleep(0)
    assert len(ack.texts) == 2


async def test_队列有界_满时丢新条并回执不静默():
    rec, ack = Recorder(), AckRecorder()
    rec.gate("u")
    ln = SenderLanes(emit=rec.emit, ack=ack.ack, busy_text="⏳ 忙({min})",
                     queue_max=3, full_text="⚠️ 满了({max}),这条没接住")
    ln.submit(msg("u", "run"))  # 执行中(gated),占住队头
    await asyncio.sleep(0)  # 让 lane 取走 run,队列腾空(界只算排队中的)
    for i in range(3):  # 灌满队列(每条都忙回执)
        ln.submit(msg("u", f"q{i}"))
    await asyncio.sleep(0)  # 忙回执落账后取基线
    busy = len(ack.texts)
    assert busy == 3
    ln.submit(msg("u", "overflow"))  # 在途 5 条:队列满
    await asyncio.sleep(0)
    assert "没接住" in ack.texts[-1] and "3" in ack.texts[-1]  # 满回执带容量
    assert len(ack.texts) == busy + 1  # 只发满回执,不再叠忙回执
    ack.texts.clear()
    rec.gates["u"].set()
    await asyncio.sleep(0.05)
    assert [t for _s, t in rec.order] == ["run", "q0", "q1", "q2"]  # overflow 未入队
    assert ack.texts == []


async def test_snapshot_在途与排队_空闲不报():
    """快照口:网页执行指示/停止钮看它知道 IM 任务活着(含摘要与秒数)。"""
    from application.lanes import SenderLanes
    from domain.message import InboundMessage

    def m(sender="u1", text="任务A"):
        return InboundMessage(sender=sender, text=text, context_token="t")

    out: list[InboundMessage] = []
    release = asyncio.Event()

    async def emit(msg):
        out.append(msg)
        if msg.text == "任务A":
            await release.wait()  # 卡住模拟长任务

    async def ack(msg, text): ...

    lanes = SenderLanes(emit=emit, ack=ack, busy_text="忙")
    lanes.submit(m(text="任务A"))
    await asyncio.sleep(0.05)
    lanes.submit(m(text="排队B"))  # 同 sender 排队
    lanes.submit(m(sender="u2", text="闲人"))  # 空 lane 立即完成
    await asyncio.sleep(0.05)
    snap = lanes.snapshot()
    assert len(snap) == 1  # u1 在途;u2 已空闲不报
    assert snap[0]["running"] is True and snap[0]["queued"] == 1
    assert snap[0]["text"] == "任务A" and snap[0]["sec"] >= 0
    release.set()
    await asyncio.sleep(0.05)
    assert lanes.snapshot() == []  # 全部收口


async def test_snapshot_带来源渠道_飞书与微信各报各的():
    """执行指示要写清是哪个渠道的任务:飞书会话键 feishu:<chat_id>,其余是微信。"""
    release = asyncio.Event()

    async def emit(_msg):
        await release.wait()

    async def ack(_msg, _text):
        return None

    lanes = SenderLanes(emit=emit, ack=ack, busy_text="忙")
    lanes.submit(InboundMessage(sender="wx_user", text="微信任务", context_token="t"))
    lanes.submit(InboundMessage(
        sender="feishu:oc_1", text="飞书任务", context_token="om_1", channel="feishu"))
    await asyncio.sleep(0.05)
    by_text = {r["text"]: r["channel"] for r in lanes.snapshot()}
    assert by_text == {"微信任务": "ilink", "飞书任务": "feishu"}
    release.set()
    await asyncio.sleep(0.05)
