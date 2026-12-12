"""多渠道回复路由:实现 Replier 协议,按入站消息的 channel 分发到各渠道回复器。

各渠道回复器应已包了交付回执装饰器(LedgeredReplier),所以回执的 channel 字段
天然正确——路由层不碰账本。飞书绑定在运行期才发生,故支持晚注册。
"""

from __future__ import annotations

from application.ports import Replier
from domain.message import InboundMessage


class UnknownChannelError(RuntimeError):
    """消息来自没有回复器的渠道(例如飞书已解绑但在途消息还在跑)。"""


class RoutingReplier:
    def __init__(self, repliers: dict[str, Replier]) -> None:
        self._repliers = dict(repliers)

    def register(self, channel: str, replier: Replier) -> None:
        self._repliers[channel] = replier

    def unregister(self, channel: str) -> None:
        self._repliers.pop(channel, None)

    def channels(self) -> tuple[str, ...]:
        return tuple(sorted(self._repliers))

    def _pick(self, msg: InboundMessage) -> Replier:
        replier = self._repliers.get(msg.channel)
        if replier is None:
            raise UnknownChannelError(f"渠道 {msg.channel} 当前不可用(未接入或已解绑)")
        return replier

    async def typing(self, msg: InboundMessage) -> None:
        await self._pick(msg).typing(msg)

    async def reply(self, msg: InboundMessage, text: str) -> None:
        await self._pick(msg).reply(msg, text)
