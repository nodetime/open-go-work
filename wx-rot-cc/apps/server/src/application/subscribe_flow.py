"""用例:订阅口令绑定。

消息文本命中 pending 口令 -> 绑定 sender + 回执开通成功,返回 True
(主流程跳过 Claude);不命中返回 False,交给 ProcessMessage。
口令 = 4 位大写字母,页面引导用户原样发给机器人,扫码者与邀请精确配对。
"""
from __future__ import annotations

import contextlib

from application.ports import MessageLedger, Replier, SubscriptionStore
from domain.message import InboundMessage

__all__ = ["SubscriptionFlow"]


class SubscriptionFlow:
    def __init__(
        self,
        *,
        store: SubscriptionStore,
        replier: Replier,
        ledger: MessageLedger,
    ) -> None:
        self._store = store
        self._replier = replier
        self._ledger = ledger

    async def execute(self, msg: InboundMessage) -> bool:
        """尝试按订阅口令处理;返回 True 表示消息已被本用例消费。"""
        code = msg.text.strip().upper()
        if len(code) != 4 or not code.isalpha():
            return False
        if self._store.find_pending(code) is None:
            return False

        in_id = self._ledger.record_inbound(msg)
        self._store.bind(code, sender=msg.sender, display_name=msg.sender_name)
        text = "✅ 开通成功!之后新报告会自动推送到这里。\n(随时发消息也可以直接和我聊)"
        with contextlib.suppress(Exception):  # 回执失败不阻断绑定结果
            await self._replier.reply(msg, text)
        self._ledger.record_outbound(
            in_reply_to=in_id,
            sender=msg.sender,
            text=text,
            status="replied",
            sender_name=msg.sender_name,
        )
        return True
