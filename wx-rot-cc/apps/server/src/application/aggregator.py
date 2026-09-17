"""用例:消息聚合(附件开窗 / 文本收口 / 静默超时)。

用户习惯「先甩图再补字」:每条消息立即执行会把意图打成两半。
规则:
  - 纯文本且无聚合窗 → 零延迟直通(聊天体验不降级)
  - 带附件 → 开聚合窗(立即回执"思考中",不暴露窗口机制);
    窗内新消息并入并滑动续窗,硬上限保证必收口
  - 窗口开着时来文本 → 立即收口合并下发(文字通常就是最后一句)
占位文案(纯附件消息的默认引导语)在合并时剔除,附件统一交给
ProcessMessage 的 _compose_prompt 组装。
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace

from domain.message import InboundMessage

__all__ = ["ATTACHMENT_PLACEHOLDERS", "MessageAggregator"]

ATTACHMENT_PLACEHOLDERS = {
    "[图片] 请用 Read 工具查看我发来的附件后处理",
    "[文件] 请用 Read 工具查看我发来的附件后处理",
}

Emit = Callable[[InboundMessage], Awaitable[None]]
Ack = Callable[[InboundMessage, str], Awaitable[None]]


@dataclass
class _Pending:
    msgs: list[InboundMessage] = field(default_factory=list)
    timer: asyncio.Task[None] | None = None
    first_at: float = 0.0
    acked: bool = False


class MessageAggregator:
    def __init__(
        self,
        *,
        emit: Emit,
        ack: Ack,
        window_sec: float = 10.0,
        max_window_sec: float = 30.0,
        ack_text: str = "🤔 思考中…",
    ) -> None:
        self._emit = emit
        self._ack = ack
        self._window = window_sec
        self._max = max_window_sec
        self._ack_text = ack_text
        self._pending: dict[str, _Pending] = {}

    async def feed(self, msg: InboundMessage) -> None:
        if self._window <= 0:  # 聚合关闭:直通
            await self._emit(msg)
            return

        pending = self._pending.get(msg.sender)
        if msg.attachments:
            if pending is None:
                pending = _Pending(first_at=time.monotonic())
                self._pending[msg.sender] = pending
                if not pending.acked:  # 开窗回执:与执行回执同文案,不暴露机制
                    with contextlib.suppress(Exception):
                        await self._ack(msg, self._ack_text)
                    pending.acked = True
            pending.msgs.append(msg)
            self._rearm(msg.sender, hard_flush=False)
            return

        if pending is not None:  # 文本收口:立即合并下发
            pending.msgs.append(msg)
            await self._flush(msg.sender)
            return

        await self._emit(msg)  # 纯文本零延迟直通

    def _rearm(self, sender: str, *, hard_flush: bool) -> None:
        p = self._pending[sender]
        if p.timer:
            p.timer.cancel()
        waited = time.monotonic() - p.first_at
        if hard_flush or waited >= self._max:
            p.timer = asyncio.create_task(self._sleep_flush(sender, 0))
        else:
            remain = min(self._window, self._max - waited)
            p.timer = asyncio.create_task(self._sleep_flush(sender, remain))

    async def _sleep_flush(self, sender: str, delay: float) -> None:
        try:
            if delay > 0:
                await asyncio.sleep(delay)
            await self._flush(sender)
        except asyncio.CancelledError:
            pass

    async def _flush(self, sender: str) -> None:
        p = self._pending.pop(sender, None)
        if p is None or not p.msgs:
            return
        if p.timer:
            p.timer.cancel()
        merged_atts = tuple(a for m in p.msgs for a in m.attachments)
        texts = [
            m.text for m in p.msgs if m.text and m.text not in ATTACHMENT_PLACEHOLDERS
        ]
        last = p.msgs[-1]
        merged = replace(
            last,
            text="\n".join(texts) if texts else last.text,
            attachments=merged_atts,
            acked=True,  # 开窗时已回执"思考中",ProcessMessage 不再重复 ack
        )
        await self._emit(merged)
