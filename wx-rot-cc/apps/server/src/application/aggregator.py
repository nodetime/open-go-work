"""用例:消息聚合(ADR-008 全消息合并窗口:固定 20s / 上限 3 封轮 / 控制流直通)。

用户习惯把一句话拆成多条连发(先甩图再补字、一句一个回车):逐条执行会把意图
打成两半。规则:
  - 任何消息(文本/附件/语音)首条到达即开窗,首条轻回执一次(告知在等)
  - 窗口从首条起算固定时长,不因后续消息滑动续期
  - 窗内消息并入;满 max_messages(默认 3)条立即封轮合并下发
  - 静默超时 / 满条数 → 收口下发(收口提示退役:开工确认归执行层,
    真正调 CC 的时点才报「收齐 N 条,开始处理」——聚合器只负责窗口语义)
  - 控制流(斜杠指令/纯数字/审批词,谓词由组装根注入)先冲刷同 sender 窗口
    保序,再零延迟直通——控制信号不能被窗口拖延,更不能被合并埋进拼接文本
窗口关闭(window_sec<=0)时全部直通。占位文案(纯附件消息的默认引导语)在
合并时剔除,附件统一交给 ProcessMessage 的 _compose_prompt 组装。
"""
from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from domain.message import InboundMessage

__all__ = ["ATTACHMENT_PLACEHOLDERS", "MessageAggregator"]

ATTACHMENT_PLACEHOLDERS = {
    "[图片] 请用 Read 工具查看我发来的附件后处理",
    "[文件] 请用 Read 工具查看我发来的附件后处理",
}

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}

Emit = Callable[[InboundMessage], Awaitable[None]]
Ack = Callable[[InboundMessage, str], Awaitable[None]]
IsControl = Callable[[InboundMessage], bool]


def _kind_of(msg: InboundMessage) -> str:
    """首条回执里的输入类型称呼。"""
    if msg.is_voice:
        return "语音"
    kinds = [Path(a).suffix.lower() in IMAGE_EXTS for a in msg.attachments]
    if not kinds:
        return "消息"
    if all(kinds):
        return "图片"
    if not any(kinds):
        return "文件"
    return "附件"


@dataclass
class _Pending:
    msgs: list[InboundMessage] = field(default_factory=list)
    timer: asyncio.Task[None] | None = None
    first_at: float = 0.0


class MessageAggregator:
    def __init__(
        self,
        *,
        emit: Emit,
        ack: Ack,
        window_sec: float = 20.0,
        max_messages: int = 3,
        is_control: IsControl | None = None,
        ack_text: str = "✓ 收到{kind},等你说完\n({window} 秒内连发的消息会合并成一条处理)",
    ) -> None:
        self._emit = emit
        self._ack = ack
        self._window = window_sec
        self._max_messages = max(1, max_messages)
        self._is_control = is_control or (lambda _msg: False)
        self._ack_text = ack_text
        self._pending: dict[str, _Pending] = {}

    async def feed(self, msg: InboundMessage) -> None:
        if self._window <= 0:  # 聚合关闭:直通
            await self._emit(msg)
            return

        if self._is_control(msg):  # 控制信号:冲刷保序 + 零延迟直通
            await self._flush(msg.sender)
            await self._emit(msg)
            return

        pending = self._pending.get(msg.sender)
        if pending is None:  # 首条:开窗 + 轻回执一次
            pending = _Pending(first_at=time.monotonic())
            self._pending[msg.sender] = pending
            with contextlib.suppress(Exception):
                await self._ack(
                    msg,
                    self._ack_text.format(
                        window=f"{self._window:g}", kind=_kind_of(msg)
                    ),
                )
        pending.msgs.append(msg)
        if len(pending.msgs) >= self._max_messages:  # 满 N 封轮,不等超时
            await self._flush(msg.sender)
            return
        self._rearm_fixed(msg.sender)

    def _rearm_fixed(self, sender: str) -> None:
        """固定窗口:定时器剩余 = window - 已等待(首条起算,绝不整体后移)。"""
        p = self._pending[sender]
        if p.timer:
            p.timer.cancel()
        remain = max(0.0, self._window - (time.monotonic() - p.first_at))
        p.timer = asyncio.create_task(self._sleep_flush(sender, remain))

    async def _sleep_flush(self, sender: str, delay: float) -> None:
        try:
            if delay > 0:
                await asyncio.sleep(delay)
            # 收口提示退役(开工确认归执行层,真正调 CC 的时点才报"开始处理")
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
            merged_count=len(p.msgs),  # 执行层开工回执按此报"收齐 N 条"
        )
        await self._emit(merged)
