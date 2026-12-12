"""钉钉入站:事件 dict -> 去重 -> 授权 -> 语音/附件 -> 投递主链路。

运行在主事件循环(Stream 回调里 create_task 调入),SDK 全异步,无需线程。
返回处理结局标签,便于测试与日志,不抛业务异常。
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from domain.message import InboundMessage
from modules.dingtalk.application.ports import DingtalkTransport
from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.message import Parsed, parse_event
from modules.dingtalk.domain.policy import Decision, decide
from modules.dingtalk.domain.reply_context import ReplyContext

logger = logging.getLogger(__name__)

CHANNEL = "dingtalk"
GROUP_PREFIX = "dingtalk:g:"
USER_PREFIX = "dingtalk:u:"
DENY_TEXT = "无权限:当前只有授权成员可以指挥我。请管理员把你的 ID 加入白名单:{sender_id}"
ATTACH_FAIL_TEXT = "附件没有收到(下载失败或超过大小限制),请重发或换个小一点的文件。"
VOICE_EMPTY_TEXT = "没听清这段语音说了什么,请再说一次,或直接发文字。"
UNSUPPORTED_TEXT = "暂不支持「{kind}」类型的消息,请改发文字、图片、文件或语音。"
ATTACH_RETENTION_SEC = 7 * 24 * 3600  # 同一会话目录里超过这个年龄的旧附件顺手清掉
DENIED_TABLE_CAPACITY = 1024
VOICE_ECHO_TEXT = "🎤 听到的是:{text}"
DEDUP_CAPACITY = 2048
_SAFE_NAME = re.compile(r"[^\w.\-一-鿿]")


def sender_key(parsed: Parsed) -> str:
    """单聊按 staffId、群聊按会话 ID:开放接口主动发送正好要这两种 ID。"""
    return (
        f"{GROUP_PREFIX}{parsed.conversation_id}"
        if parsed.is_group
        else f"{USER_PREFIX}{parsed.sender_id}"
    )


class DingtalkInboundService:
    def __init__(
        self,
        *,
        get_binding: Callable[[], DingtalkBinding | None],
        get_transport: Callable[[], DingtalkTransport | None],
        emit: Callable[[InboundMessage], None],
        claim_ownership: Callable[[str, int | None, int | None], None],
        upload_root: Path,
        clock: Callable[[], float],
        deny_cooldown_sec: float = 600.0,
        max_attachment_bytes: int = 20 * 1024 * 1024,
    ) -> None:
        self._get_binding = get_binding
        self._get_transport = get_transport
        self._emit = emit
        self._claim = claim_ownership
        self._upload_root = upload_root
        self._clock = clock
        self._deny_cooldown = deny_cooldown_sec
        self._max_attachment = max_attachment_bytes
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._denied_at: dict[str, float] = {}
        self._max_denied_entries = DENIED_TABLE_CAPACITY

    def _duplicate(self, message_id: str) -> bool:
        if message_id in self._seen:
            return True
        self._seen[message_id] = None
        while len(self._seen) > DEDUP_CAPACITY:
            self._seen.popitem(last=False)
        return False

    async def _say(self, message_id: str, text: str) -> None:
        transport = self._get_transport()
        if transport is None:
            return
        try:
            await transport.reply(message_id, text)
        except Exception:
            logger.warning("dingtalk notice reply failed: message=%s", message_id, exc_info=True)

    async def handle(self, data: dict[str, Any]) -> str:
        binding = self._get_binding()
        if binding is None:
            return "unbound"
        parsed = parse_event(data)
        if parsed is None:
            return "invalid"
        if self._duplicate(parsed.message_id):
            return "duplicate"
        transport = self._get_transport()
        if transport is not None:
            transport.remember(
                ReplyContext(
                    message_id=parsed.message_id,
                    conversation_id=parsed.conversation_id,
                    robot_code=parsed.robot_code or binding.client_id,
                    session_webhook=parsed.session_webhook,
                    session_webhook_expires_ms=parsed.session_webhook_expires_ms,
                )
            )
        decision = decide(parsed, binding.policy())
        if decision is Decision.ignore:
            return "ignored"
        if decision is Decision.deny:
            await self._notify_denied(parsed)
            return "denied"
        return await self._deliver(parsed, binding)

    async def _notify_denied(self, parsed: Parsed) -> None:
        now = self._clock()
        last = self._denied_at.get(parsed.conversation_id)
        if last is not None and now - last < self._deny_cooldown:
            return
        if len(self._denied_at) >= self._max_denied_entries:  # 陌生会话持续涌入时别无界增长
            self._denied_at = {
                k: v for k, v in self._denied_at.items() if now - v < self._deny_cooldown
            }
            if len(self._denied_at) >= self._max_denied_entries:
                self._denied_at.clear()
        self._denied_at[parsed.conversation_id] = now
        await self._say(parsed.message_id, DENY_TEXT.format(sender_id=parsed.sender_id))

    async def _deliver(self, parsed: Parsed, binding: DingtalkBinding) -> str:
        if parsed.unsupported_kind:
            await self._say(
                parsed.message_id, UNSUPPORTED_TEXT.format(kind=parsed.unsupported_kind)
            )
            return "unsupported"
        if parsed.voice:
            if not parsed.text:
                await self._say(parsed.message_id, VOICE_EMPTY_TEXT)
                return "voice_empty"
            await self._say(
                parsed.message_id, VOICE_ECHO_TEXT.format(text=parsed.text)
            )  # 听错了用户能立刻发现
        attachments: list[str] = []
        for kind, code, name in parsed.resources:
            saved = await self._save_attachment(parsed, kind, code, name)
            if saved:
                attachments.append(saved)
        if parsed.resources and not attachments and not parsed.text:
            await self._say(parsed.message_id, ATTACH_FAIL_TEXT)
            return "attachment_failed"
        sender = sender_key(parsed)
        self._claim(sender, binding.tenant_id, binding.owner_user_id)
        self._emit(
            InboundMessage(
                sender=sender,
                text=parsed.text,
                context_token=parsed.message_id,
                channel=CHANNEL,
                sender_name=parsed.sender_nick,
                chat_title=parsed.conversation_title,
                is_group=parsed.is_group,
                group_id=parsed.conversation_id if parsed.is_group else None,
                attachments=tuple(attachments),
                is_voice=parsed.voice,
            )
        )
        return "emitted"

    def _prune_old(self, directory: Path) -> None:
        """清掉该会话目录里过期的附件:不做全局定时任务,借落盘时顺手清,目录只含这一个会话的文件。"""
        cutoff = self._clock() - ATTACH_RETENTION_SEC
        for stale in directory.iterdir():
            try:
                if stale.is_file() and stale.stat().st_mtime < cutoff:
                    stale.unlink()
            except OSError:
                logger.warning("dingtalk attachment prune failed: %s", stale.name, exc_info=True)

    async def _save_attachment(self, parsed: Parsed, kind: str, code: str, name: str) -> str | None:
        transport = self._get_transport()
        if transport is None:
            return None
        try:
            data = await transport.download(code)
        except Exception:
            logger.warning("dingtalk attachment download failed: kind=%s", kind, exc_info=True)
            return None
        if not data or len(data) > self._max_attachment:
            return None
        base = _SAFE_NAME.sub("_", Path(name).name)[:60] or ("image" if kind == "image" else "file")
        if kind == "image" and "." not in base:
            base += ".png" if data[:4] == b"\x89PNG" else ".jpg"
        owner_dir = hashlib.md5(parsed.conversation_id.encode()).hexdigest()[:12]
        dest = (self._upload_root / owner_dir / f"{int(self._clock() * 1000)}_{base}").resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        self._prune_old(dest.parent)
        dest.write_bytes(data)
        return str(dest)
