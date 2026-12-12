"""飞书域端口:应用层只依赖这些协议,SDK 细节留在 infrastructure。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Protocol

from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.policy import GroupScope
from modules.feishu.domain.registration import RegistrationResult


class RegistrationRunner(Protocol):
    def run(
        self,
        on_qr: Callable[[str, int], None],
        cancel: threading.Event,
        create_only: bool = True,
        app_id: str | None = None,
    ) -> RegistrationResult:
        """阻塞到扫码完成/失败/取消。on_qr(url, expire_in) 在拿到二维码时回调。
        create_only=True:落地页只允许创建新机器人;False:同时允许选择已有机器人。
        app_id 给定:二维码直达「更新该已有应用」的确认页(此时 create_only 无效)。
        失败抛 RegistrationDenied / RegistrationExpired / RegistrationFailed。"""
        ...


class FeishuTransport(Protocol):
    """出站与资源下载(同步 SDK 调用,调用方负责放线程)。"""

    def bot_open_id(self) -> str: ...
    def reply(self, message_id: str, text: str) -> None: ...
    def add_reaction(self, message_id: str, emoji: str) -> str | None: ...
    def remove_reaction(self, message_id: str, reaction_id: str) -> None: ...
    def download(self, message_id: str, kind: str, key: str) -> bytes | None:
        """失败抛 RuntimeError(带飞书原话);空内容返回 None。"""
        ...

    def transcribe(self, audio: bytes) -> str: ...


class FeishuStore(Protocol):
    """绑定仓储端口(一期单机器人)。"""

    def get(self) -> FeishuBinding | None: ...

    def save(
        self,
        *,
        app_id: str,
        app_secret: str,
        brand: str,
        owner_open_id: str,
        tenant_id: int | None,
        owner_user_id: int | None,
    ) -> FeishuBinding: ...

    def update_policy(self, scope: GroupScope, allowlist: list[str]) -> FeishuBinding | None: ...

    def set_bot_open_id(self, open_id: str) -> None: ...

    def delete(self) -> bool: ...
