"""用例:per-sender FIFO 串行分道 + 忙时立即回执。

背景(worker 单线串行的两宗罪):
1. execute 一路 await 到 CC 完成(上限 4h),后续消息全堵内存队列——长任务期
   间新消息石沉大海,连"❌ 失败"都没有(2026-09-23 夜 7 条 in 0 out 实证);
2. 同 sender 若并发 resume 同一 CC 会话会分叉,必须保序。

解法:每 sender 一条 lane(asyncio.Queue + 常驻消费协程)——同 sender 严格
FIFO 串行,跨 sender 并发;前一条执行中来了新消息,立刻回执忙提示
(分钟数不足 1 按 1),不等执行完。回执失败静默(与 aggregator ack 同风格)。
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from typing import Protocol

from domain.message import InboundMessage, channel_of_sender

Emit = Callable[[InboundMessage], Awaitable[None]]
Ack = Callable[[InboundMessage, str], Awaitable[None]]


class _Ack(Protocol):
    async def __call__(self, msg: InboundMessage, text: str) -> None: ...


class SenderLanes:
    """submit 无阻塞入队;忙判定 = 该 sender 有正在执行的消息或队列非空。"""

    def __init__(self, *, emit: Emit, ack: Ack, busy_text: str,
                 queue_max: int = 20,
                 full_text: str = "⚠️ 排队已满({max} 条),这条没接住,等消化几条再发") -> None:
        self._emit = emit
        self._ack = ack
        self._busy_text = busy_text
        self._queue_max = queue_max  # 0 = 无界(不设界)
        self._full_text = full_text
        self._queues: dict[str, asyncio.Queue[InboundMessage]] = {}
        self._since: dict[str, float] = {}  # sender -> 当前执行任务的起点
        self._current: dict[str, str] = {}  # sender -> 当前执行消息摘要(快照展示用)
        self._tasks: set[asyncio.Task[None]] = set()  # 持引用防 GC(RUF006)

    def _spawn(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    def submit(self, msg: InboundMessage) -> None:
        q = self._queues.get(msg.sender)
        if q is None:
            q = asyncio.Queue(maxsize=self._queue_max) if self._queue_max else asyncio.Queue()
            self._queues[msg.sender] = q
            self._spawn(self._lane(msg.sender, q))
        if self._queue_max and q.full():  # 满即弃新条:回执明示,不静默
            with contextlib.suppress(Exception):
                self._spawn(self._ack(
                    msg, self._full_text.format(max=self._queue_max)))
            return
        busy = msg.sender in self._since or not q.empty()
        if busy:
            mins = 1
            start = self._since.get(msg.sender)
            if start is not None:
                mins = max(1, int((time.monotonic() - start) / 60))
            with contextlib.suppress(Exception):
                self._spawn(self._ack(msg, self._busy_text.format(min=mins)))
        q.put_nowait(msg)

    async def _lane(self, sender: str, q: asyncio.Queue[InboundMessage]) -> None:
        while True:
            msg = await q.get()
            self._since[sender] = time.monotonic()
            self._current[sender] = msg.text.replace("\n", " ")[:40]
            try:
                await self._emit(msg)
            finally:
                self._since.pop(sender, None)
                self._current.pop(sender, None)

    def snapshot(self) -> list[dict]:
        """各 sender 在途/排队快照——网页执行指示与停止钮的数据口
        (微信链路任务在服务端跑,前端 busy 必须看这里才知道 AI 活着)。"""
        out: list[dict] = []
        for sender, q in self._queues.items():
            start = self._since.get(sender)
            if start is None and q.empty():
                continue  # 空闲 lane 不报
            out.append({
                "sender": sender,
                "channel": channel_of_sender(sender),  # 执行指示据此写「飞书任务/微信任务」
                "text": self._current.get(sender, ""),
                "running": start is not None,
                "queued": q.qsize(),
                "sec": round(time.monotonic() - start, 1) if start else 0.0,
            })
        return out
