"""发送出口的交付回执装饰器:实现同一 Replier 协议,包装任意渠道。

核心机制:contextvars 传递出站流水 id——主路径 record_outbound(sending)
占位后 set,本装饰器在发送出口 get 到即落强关联回执;取不到(心跳/
回执类轻量出站)记孤儿交付(record_id=None),事实照样留痕。

模型的物理隔离:本模块只在 replier 调用链上,claude 子进程链
(process_message → runner)不引用它,AI 无从自报送达。
"""
from __future__ import annotations

import logging
from contextvars import ContextVar

from application.ports import MessageLedger, Replier
from domain.message import InboundMessage

logger = logging.getLogger(__name__)

current_outbound_id: ContextVar[int | None] = ContextVar(
    "current_outbound_id", default=None
)


class LedgeredReplier:
    """包装渠道 Replier:成功/失败的 IM 投递自动落 delivery 回执。

    异常语义与 inner 完全一致(失败照样上抛),只是多记一行事实。
    channel 从 inner 自报(IlinkReplier.channel="ilink"),缺省 ilink。
    """

    def __init__(self, inner: Replier, ledger: MessageLedger) -> None:
        self._inner = inner
        self._ledger = ledger
        self.channel = getattr(inner, "channel", "ilink")

    async def typing(self, msg: InboundMessage) -> None:
        await self._inner.typing(msg)  # 打字提示不是消息,不落回执

    async def reply(self, msg: InboundMessage, text: str) -> None:
        out_id = current_outbound_id.get()
        source = "reply" if out_id is not None else "ack"
        try:
            await self._inner.reply(msg, text)
        except Exception as e:
            self._ledger.add_delivery(
                out_id, channel=self.channel, status="failed",
                detail=str(e)[:200], source=source,
            )
            logger.warning("delivery failed: channel=%s record=%s err=%s",
                           self.channel, out_id, str(e)[:120])
            raise
        self._ledger.add_delivery(
            out_id, channel=self.channel, status="sent", source=source
        )
