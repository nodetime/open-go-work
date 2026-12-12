"""一条入站消息的回复上下文:回复时按它找 sessionWebhook,贴「思考中」表情时要会话与机器人编码。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReplyContext:
    message_id: str
    conversation_id: str
    robot_code: str
    session_webhook: str
    session_webhook_expires_ms: int
