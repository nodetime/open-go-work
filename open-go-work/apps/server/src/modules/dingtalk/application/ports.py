"""钉钉域端口:应用层只依赖这些协议,HTTP/SDK 细节留在 infrastructure。全部异步。"""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.policy import GroupScope
from modules.dingtalk.domain.registration import PollResult, RegistrationTicket
from modules.dingtalk.domain.reply_context import ReplyContext


class RegistrationClient(Protocol):
    async def begin(self) -> RegistrationTicket: ...

    async def poll(self, device_code: str) -> PollResult: ...


class DingtalkTransport(Protocol):
    def remember(self, ctx: ReplyContext) -> None:
        """记下这条消息的回复上下文(有界缓存),供之后 reply 使用。"""
        ...

    async def reply(self, message_id: str, text: str) -> None:
        """经该消息的 sessionWebhook 回复(markdown)。上下文缺失/过期抛 ReplyUnavailable。"""
        ...

    async def send_text(self, target: str, text: str) -> None:
        """开放接口主动发送。target:u:<staffId>(单聊)或 g:<openConversationId>(群聊)。"""
        ...

    async def send_file(self, target: str, path: Path) -> None: ...

    async def download(self, download_code: str) -> bytes:
        """downloadCode -> 文件字节。失败抛异常。"""
        ...

    async def add_thinking(self, message_id: str) -> bool:
        """在用户消息上贴「思考中」表情;返回是否贴上(失败静默为 False)。"""
        ...

    async def remove_thinking(self, message_id: str) -> None: ...


class DingtalkStore(Protocol):
    def get(self) -> DingtalkBinding | None: ...

    def save(
        self,
        *,
        client_id: str,
        client_secret: str,
        tenant_id: int | None,
        owner_user_id: int | None,
    ) -> DingtalkBinding: ...

    def update_policy(self, scope: GroupScope, allowlist: list[str]) -> DingtalkBinding | None: ...

    def delete(self) -> bool: ...
