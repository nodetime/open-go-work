"""飞书入站:事件 dict -> 去重 -> 授权 -> 附件落盘 -> 投递主链路。

运行在主事件循环(网关线程经 run_coroutine_threadsafe 调入);SDK 的同步调用一律 to_thread。
返回处理结局标签,便于测试与日志,不抛业务异常。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from domain.message import InboundMessage
from modules.feishu.application.ports import FeishuTransport
from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.message import Parsed, parse_event
from modules.feishu.domain.policy import CHAT_P2P, Decision, decide
from modules.feishu.domain.speech import classify_stt_failure, user_hint

logger = logging.getLogger(__name__)

SENDER_PREFIX = "feishu:"
DENY_TEXT = "无权限:当前只有机器人所有者和授权成员可以指挥我,请联系管理员添加。"
ATTACH_FAIL_TEXT = "附件没有收到(下载失败或超过大小限制),请重发或换个小一点的文件。"
VOICE_FAIL_TEXT = "语音暂时没能转成文字(可能是识别服务不可用或音频过长),请改发文字,或稍后再试。"
VOICE_EMPTY_TEXT = "没听清这段语音说了什么,请再说一次,或直接发文字。"
VOICE_ECHO_TEXT = "🎤 听到的是:{text}"
DEDUP_CAPACITY = 2048
CHANNEL = "feishu"
_SAFE_NAME = re.compile(r"[^\w.\-一-鿿]")


def sender_key(chat_id: str) -> str:
    return f"{SENDER_PREFIX}{chat_id}"


class FeishuInboundService:
    def __init__(
        self,
        *,
        get_binding: Callable[[], FeishuBinding | None],
        get_transport: Callable[[], FeishuTransport | None],
        emit: Callable[[InboundMessage], None],
        claim_ownership: Callable[[str, int | None, int | None], None],
        upload_root: Path,
        clock: Callable[[], float],
        transcriber: Callable[[bytes], str] | None = None,
        deny_cooldown_sec: float = 600.0,
        max_attachment_bytes: int = 20 * 1024 * 1024,
    ) -> None:
        self._get_binding = get_binding
        self._get_transport = get_transport
        self._emit = emit
        self._claim = claim_ownership
        self._upload_root = upload_root
        self._clock = clock
        self._transcriber = transcriber
        self._deny_cooldown = deny_cooldown_sec
        self._max_attachment = max_attachment_bytes
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._denied_at: dict[str, float] = {}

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
            await asyncio.to_thread(transport.reply, message_id, text)
        except Exception:
            logger.warning("feishu notice reply failed: message=%s", message_id, exc_info=True)

    async def handle(self, event: dict[str, Any]) -> str:
        binding = self._get_binding()
        if binding is None:
            return "unbound"
        parsed = parse_event(event, binding.bot_open_id or "")
        if parsed is None:
            return "invalid"
        if self._duplicate(parsed.message_id):
            return "duplicate"
        decision = decide(parsed, binding.policy())
        if decision is Decision.ignore:
            return "ignored"
        if decision is Decision.deny:
            await self._notify_denied(parsed)
            return "denied"
        return await self._deliver(parsed, binding)

    async def _notify_denied(self, parsed: Parsed) -> None:
        now = self._clock()
        last = self._denied_at.get(parsed.chat_id)
        if last is not None and now - last < self._deny_cooldown:
            return
        self._denied_at[parsed.chat_id] = now
        await self._say(parsed.message_id, DENY_TEXT)

    @staticmethod
    def _failure_hint(exc: BaseException, *, voice: bool) -> str:
        """按失败原因给管理员可执行的提示(缺权限带开通链接);其他情况不编造。
        「额度为 0」只对语音识别成立:附件下载撞到同一个错误码是普通限流,不能套这句。"""
        failure = classify_stt_failure(str(exc))
        if not voice and failure.kind != "permission":
            return ""
        hint = user_hint(failure)
        return f"\n\n{hint}" if hint else ""

    async def _transcribe(self, parsed: Parsed) -> tuple[str | None, str]:
        """语音 -> 文字。返回 (文字, 失败结局);成功时失败结局为空串。
        飞书事件不带转写,需下载音频后调识别接口;失败一律对用户说人话、不暴露内部错误码。"""
        transport = self._get_transport()
        if transport is None:
            return None, "voice_failed"
        _, key, _ = parsed.resources[0]
        try:
            audio = await asyncio.to_thread(transport.download, parsed.message_id, "audio", key)
            if not audio:
                raise RuntimeError("语音下载为空")
            text = (
                await asyncio.to_thread(self._transcriber or transport.transcribe, audio)
            ).strip()
        except Exception as exc:
            # 原话进 msg:日志里的 exc 会被截断,排障靠这一行
            logger.warning(
                "feishu voice transcription failed: message=%s err=%s",
                parsed.message_id,
                str(exc)[:300],
                exc_info=True,
            )
            await self._say(
                parsed.message_id, VOICE_FAIL_TEXT + self._failure_hint(exc, voice=True)
            )
            return None, "voice_failed"
        if not text:
            await self._say(parsed.message_id, VOICE_EMPTY_TEXT)
            return None, "voice_empty"
        await self._say(parsed.message_id, VOICE_ECHO_TEXT.format(text=text))
        return text, ""

    async def _deliver(self, parsed: Parsed, binding: FeishuBinding) -> str:
        if parsed.voice:
            text, outcome = await self._transcribe(parsed)
            if text is None:
                return outcome
            parsed = replace(parsed, text=text, resources=())
        attachments: list[str] = []
        hint = ""
        for kind, key, name in parsed.resources:
            saved, failure_hint = await self._save_attachment(parsed, kind, key, name)
            if saved:
                attachments.append(saved)
            hint = hint or failure_hint
        if parsed.resources and not attachments and not parsed.text:
            await self._say(parsed.message_id, ATTACH_FAIL_TEXT + hint)
            return "attachment_failed"
        sender = sender_key(parsed.chat_id)
        is_group = parsed.chat_type != CHAT_P2P
        self._claim(sender, binding.tenant_id, binding.owner_user_id)
        self._emit(
            InboundMessage(
                sender=sender,
                text=parsed.text,
                context_token=parsed.message_id,
                channel=CHANNEL,
                is_group=is_group,
                group_id=parsed.chat_id if is_group else None,
                attachments=tuple(attachments),
                is_voice=parsed.voice,
            )
        )
        return "emitted"

    async def _save_attachment(
        self, parsed: Parsed, kind: str, key: str, name: str
    ) -> tuple[str | None, str]:
        """返回 (落盘路径, 失败提示)。缺权限时提示里带飞书的开通链接。"""
        transport = self._get_transport()
        if transport is None:
            return None, ""
        try:
            data = await asyncio.to_thread(transport.download, parsed.message_id, kind, key)
        except Exception as exc:
            logger.warning("feishu attachment download failed: key=%s", key, exc_info=True)
            return None, self._failure_hint(exc, voice=False)
        if not data or len(data) > self._max_attachment:
            return None, ""
        suffix = (
            ".png"
            if kind == "image" and data[:4] == b"\x89PNG"
            else (
                ".jpg"
                if kind == "image" and data[:3] == b"\xff\xd8\xff"
                else (".png" if kind == "image" else "")
            )
        )
        base = _SAFE_NAME.sub("_", Path(name).name)[:60] or ("image" if kind == "image" else "file")
        if kind == "image" and not base.endswith(suffix):
            base = f"{base}{suffix}"
        owner_dir = hashlib.md5(parsed.chat_id.encode()).hexdigest()[:12]
        dest = (self._upload_root / owner_dir / f"{int(self._clock() * 1000)}_{base}").resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return str(dest), ""
