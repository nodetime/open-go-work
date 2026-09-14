"""应用层端口:外部能力的抽象,基础设施层提供实现(依赖倒置)。

application 只认识这里的 Protocol 与领域对象,不认识 claude CLI、
weixin-ilink SDK、oss-share、SQLAlchemy —— 那些都是 infrastructure 的事。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from domain.ledger import MessageRecord
from domain.message import InboundMessage


class ClaudeExecutionError(RuntimeError):
    """Claude 执行器失败(超时/退出码非零/找不到命令)。"""


class ClaudeTimeoutError(ClaudeExecutionError):
    """执行超时:重跑只会双倍耗时,调用方不应重试。"""


@dataclass(frozen=True, slots=True)
class ClaudeResult:
    """一次 claude 执行的产出:回复文本 + 会话 id(用于后续 --resume 接续)。"""

    text: str
    session_id: str | None = None


class ClaudeRunner(Protocol):
    async def run(self, prompt: str, session_id: str | None = None) -> ClaudeResult: ...


class Replier(Protocol):
    async def typing(self, msg: InboundMessage) -> None: ...
    async def reply(self, msg: InboundMessage, text: str) -> None: ...


class Sharer(Protocol):
    """长文转公网链接;不可用返回 None(调用方截断兜底)。"""

    async def share(self, text: str) -> str | None: ...


class ConversationStore(Protocol):
    """会话接续:每个微信 sender 独立的 claude 会话。"""

    def get_session(self, sender: str) -> str | None: ...
    def save_session(self, sender: str, session_id: str) -> None: ...
    def clear(self, sender: str | None = None) -> None: ...


@dataclass(frozen=True, slots=True)
class Contact:
    """通讯录条目:sender id -> 备注名。"""

    sender: str
    display_name: str
    updated_at: str = ""


class ContactStore(Protocol):
    """微信备注 + 发送凭证:iLink 只给匿名 user_id,名字由管理台标注;
    context_token 随每条入站消息刷新落库,主动发送时取用。"""

    def get_name(self, sender: str) -> str: ...
    def set_name(self, sender: str, display_name: str) -> None: ...
    def get_token(self, sender: str) -> str: ...
    def save_token(self, sender: str, token: str) -> None: ...
    def list_all(self) -> list[Contact]: ...


@dataclass(frozen=True, slots=True)
class Subscription:
    """订阅邀请:口令 pending -> 用户发口令绑定 sender 后 active。"""

    code: str
    sender: str | None
    display_name: str
    state: str  # pending | active
    created_at: str = ""
    bound_at: str = ""


class SubscriptionStore(Protocol):
    """订阅推送:口令绑定(二维码是机器人同一个,靠口令精确配对扫码者)。"""

    def create(self) -> Subscription: ...
    def get(self, code: str) -> Subscription | None: ...
    def bind(self, code: str, *, sender: str, display_name: str) -> bool: ...
    def find_pending(self, code: str) -> Subscription | None: ...
    def list_all(self) -> list[Subscription]: ...


class SettingStore(Protocol):
    """运营配置(机器人二维码 URL 等),管理台可改。"""

    def get(self, key: str) -> str: ...
    def set(self, key: str, value: str) -> None: ...


class MessageLedger(Protocol):
    """消息流水:入站发号、出站关联、供管理界面读取。"""

    def record_inbound(self, msg: InboundMessage) -> int: ...
    def record_outbound(
        self,
        *,
        in_reply_to: int,
        sender: str,
        text: str,
        status: str,
        sender_name: str = "",
        duration_sec: float = 0.0,
        detail: str = "",
    ) -> None: ...
    def list_recent(
        self, limit: int = 50, direction: str | None = None
    ) -> list[MessageRecord]: ...
