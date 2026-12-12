"""钉钉机器人回调(/v1.0/im/bot/messages/get)-> 领域消息(纯函数,只吃 dict)。

字段出处:官方 Python Stream SDK 的 ChatbotMessage + 官方生态连接器 message-handler.ts 的真实解析。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

CONVERSATION_GROUP = "2"
_LEADING_MENTION = re.compile(r"^\s*@\S+\s*")


@dataclass(frozen=True, slots=True)
class Parsed:
    message_id: str
    conversation_id: str  # 群聊即 openConversationId
    is_group: bool
    sender_id: str  # 优先 senderStaffId(开放接口单聊主动发送要它),退回加密的 senderId
    sender_nick: str
    text: str
    in_at_list: bool
    #: 待下载资源:(类型 image|file, downloadCode, 文件名)
    resources: tuple[tuple[str, str, str], ...]
    #: 语音消息:text 为钉钉自带转写;为空表示没转出来
    voice: bool
    session_webhook: str
    session_webhook_expires_ms: int
    robot_code: str
    #: 不支持的消息类型名(video 等);非空时不应投给 CC,由入站服务回一句提示
    unsupported_kind: str = ""
    conversation_title: str = ""  # 群名;单聊为空


def _rich_text(items: list[dict[str, Any]]) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    texts: list[str] = []
    resources: list[tuple[str, str, str]] = []
    for item in items:
        if item.get("text"):
            texts.append(str(item["text"]))
        code = item.get("downloadCode")
        if not code:
            continue
        kind = str(item.get("type") or "picture")
        if kind == "picture":
            resources.append(("image", str(code), ""))
        elif kind == "file":
            resources.append(("file", str(code), str(item.get("fileName") or "")))
    return "".join(texts).strip(), tuple(resources)


def parse_event(data: dict[str, Any]) -> Parsed | None:
    """畸形事件返回 None(调用方静默丢弃)。"""
    try:
        message_id = str(data["msgId"])
        conversation_id = str(data["conversationId"])
        kind = str(data["msgtype"])
        is_group = str(data.get("conversationType", "")) == CONVERSATION_GROUP
        sender_id = str(data.get("senderStaffId") or data["senderId"])
        content = data.get("content") or {}
        text = ""
        resources: tuple[tuple[str, str, str], ...] = ()
        voice = False
        unsupported_kind = ""
        if kind == "text":
            text = str(data["text"]["content"]).strip()
            if is_group:  # 群里文本以 @机器人 开头:这个 @ 是收件人不是内容
                text = _LEADING_MENTION.sub("", text, count=1).strip()
        elif kind == "audio":
            voice = True
            text = str(content.get("recognition") or "").strip()
        elif kind == "picture":
            resources = (("image", str(content["downloadCode"]), ""),)
        elif kind == "file":
            resources = (
                ("file", str(content["downloadCode"]), str(content.get("fileName") or "")),
            )
        elif kind == "richText":
            text, resources = _rich_text(list(content.get("richText") or []))
        else:
            unsupported_kind = kind
        return Parsed(
            message_id=message_id,
            conversation_id=conversation_id,
            is_group=is_group,
            sender_id=sender_id,
            sender_nick=str(data.get("senderNick") or ""),
            text=text,
            in_at_list=bool(
                data.get("isInAtList", True)
            ),  # 缺省视为 @ 了:钉钉只推送 @机器人 的群消息
            resources=resources,
            voice=voice,
            session_webhook=str(data.get("sessionWebhook") or ""),
            session_webhook_expires_ms=int(data.get("sessionWebhookExpiredTime") or 0),
            robot_code=str(data.get("robotCode") or ""),
            unsupported_kind=unsupported_kind,
            conversation_title=str(data.get("conversationTitle") or ""),
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
