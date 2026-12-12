"""钉钉回复器(实现 Replier 协议):typing 用「思考中」表情,reply 分段发 markdown。"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable

from domain.message import InboundMessage
from modules.dingtalk.application.ports import DingtalkTransport
from modules.dingtalk.domain.errors import ReplyUnavailable

logger = logging.getLogger(__name__)

CHANNEL = "dingtalk"
SENDER_PREFIX = "dingtalk:"
SEGMENT_LIMIT = 3000  # 钉钉 markdown 单条上限约 5000 字符,留余量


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


def target_of(sender: str) -> str:
    """会话键 dingtalk:u:<staffId> / dingtalk:g:<cid> -> 开放接口的目标 u:… / g:…"""
    return sender.removeprefix(SENDER_PREFIX)


class DingtalkReplier:
    channel = CHANNEL  # 交付回执按此落账

    def __init__(self, get_transport: Callable[[], DingtalkTransport | None]) -> None:
        self._get = get_transport
        self._thinking: set[str] = set()

    def _require(self) -> DingtalkTransport:
        transport = self._get()
        if transport is None:
            raise RuntimeError("钉钉未连接(未绑定或连接已断开)")
        return transport

    async def typing(self, msg: InboundMessage) -> None:
        transport = self._require()
        if await transport.add_thinking(msg.context_token):
            self._thinking.add(msg.context_token)

    async def _clear_thinking(self, msg: InboundMessage) -> None:
        if msg.context_token not in self._thinking:
            return
        self._thinking.discard(msg.context_token)
        transport = self._get()
        if transport is not None:
            with contextlib.suppress(Exception):  # 表情撤不掉不影响回复
                await transport.remove_thinking(msg.context_token)

    async def reply(self, msg: InboundMessage, text: str) -> None:
        try:
            transport = self._require()
            for part in split_text(text):
                try:
                    await transport.reply(msg.context_token, part)
                except ReplyUnavailable:
                    # webhook 过期或服务重启过:退回开放接口按会话键主动发
                    await transport.send_text(target_of(msg.sender), part)
        finally:
            await self._clear_thinking(msg)
