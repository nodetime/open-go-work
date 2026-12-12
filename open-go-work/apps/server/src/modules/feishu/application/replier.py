"""飞书回复器(实现 Replier 协议):typing 用表情代替,reply 分段发送 markdown。"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable

from domain.message import InboundMessage
from modules.feishu.application.ports import FeishuTransport

logger = logging.getLogger(__name__)

CHANNEL = "feishu"
TYPING_EMOJI = "OnIt"  # 飞书表情 key:「处理中」
SEGMENT_LIMIT = 3500  # 飞书单条 post 上限约 30KB,这里按字符保守分段


def split_text(text: str, limit: int = SEGMENT_LIMIT) -> list[str]:
    """按行边界分段;单行超长才硬切。段间用换行拼回即等于原文。"""
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    buf = ""
    for line in text.split("\n"):
        while len(line) > limit:
            if buf:
                parts.append(buf)
                buf = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = line if not buf else f"{buf}\n{line}"
        if len(candidate) > limit:
            parts.append(buf)
            buf = line
        else:
            buf = candidate
    if buf:
        parts.append(buf)
    return parts


class FeishuReplier:
    channel = CHANNEL  # 交付回执按此落账

    def __init__(self, get_transport: Callable[[], FeishuTransport | None]) -> None:
        self._get = get_transport
        self._reactions: dict[str, str] = {}  # message_id -> reaction_id

    def _require(self) -> FeishuTransport:
        transport = self._get()
        if transport is None:
            raise RuntimeError("飞书未连接(未绑定或连接已断开)")
        return transport

    async def typing(self, msg: InboundMessage) -> None:
        transport = self._require()
        reaction_id = await asyncio.to_thread(
            transport.add_reaction, msg.context_token, TYPING_EMOJI
        )
        if reaction_id:
            self._reactions[msg.context_token] = reaction_id

    async def _clear_reaction(self, msg: InboundMessage) -> None:
        reaction_id = self._reactions.pop(msg.context_token, None)
        transport = self._get()
        if reaction_id and transport is not None:
            with contextlib.suppress(Exception):  # 表情撤不掉不影响回复
                await asyncio.to_thread(transport.remove_reaction, msg.context_token, reaction_id)

    async def reply(self, msg: InboundMessage, text: str) -> None:
        try:
            transport = self._require()
            for part in split_text(text):
                await asyncio.to_thread(transport.reply, msg.context_token, part)
        finally:
            await self._clear_reaction(msg)
