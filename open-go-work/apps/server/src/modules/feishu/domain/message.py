"""飞书 im.message.receive_v1 事件 -> 领域消息(纯函数,不认识 SDK 对象)。

网关线程先把 SDK 事件对象转成普通 dict(`lark.JSON.marshal` 再 loads),这里只吃 dict:
测试不需要 SDK,SDK 字段名变化也只影响网关一处。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

SENDER_TYPE_USER = "user"
UNSUPPORTED_TEXT = "[暂不支持的消息类型:{kind}]"
_MENTION_PLACEHOLDER = re.compile(r"@_user_\d+")


@dataclass(frozen=True, slots=True)
class Parsed:
    message_id: str
    chat_id: str
    chat_type: str  # p2p | group
    sender_open_id: str
    text: str
    mentioned_bot: bool
    #: 待下载资源:(类型 image|file, key, 文件名)
    resources: tuple[tuple[str, str, str], ...]
    #: 语音消息:飞书事件不带转写文字,需下载后识别
    voice: bool = False


def _mention_names(mentions: list[dict[str, Any]], bot_open_id: str) -> tuple[dict[str, str], bool]:
    """占位 key -> 替换文本;机器人自己的 @ 替换为空(它是指令的收件人,不是内容)。"""
    replace: dict[str, str] = {}
    mentioned_bot = False
    for m in mentions:
        key = str(m.get("key", ""))
        open_id = str((m.get("id") or {}).get("open_id", ""))
        if open_id == bot_open_id:
            mentioned_bot = True
            replace[key] = ""
        else:
            replace[key] = f"@{m.get('name', '')}"
    return replace, mentioned_bot


def _apply(text: str, replace: dict[str, str]) -> str:
    for key, value in replace.items():
        text = text.replace(key, value)
    return _MENTION_PLACEHOLDER.sub("", text)


LOCALE_PRIORITY = ("zh_cn", "en_us", "ja_jp")


def _unwrap_locale(content: dict[str, Any]) -> dict[str, Any]:
    """post 内容可能是扁平 {title, content},也可能按语言包一层 {zh_cn: {...}}(参照官方插件)。"""
    if "content" in content or "title" in content:
        return content
    for locale in LOCALE_PRIORITY:
        inner = content.get(locale)
        if isinstance(inner, dict):
            return inner
    for inner in content.values():
        if isinstance(inner, dict):
            return inner
    return {}


def _flatten_post(
    content: dict[str, Any], replace: dict[str, str]
) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    """富文本 -> (纯文本, 内嵌图片资源)。"""
    body = _unwrap_locale(content)
    lines: list[str] = []
    images: list[tuple[str, str, str]] = []
    if body.get("title"):
        lines.append(str(body["title"]))
    for row in body.get("content", []):
        parts: list[str] = []
        for node in row:
            tag = node.get("tag")
            if tag in ("text", "a"):
                parts.append(str(node.get("text", "")))
            elif tag == "at":
                key = str(node.get("user_id", ""))
                parts.append(replace.get(key, f"@{node.get('user_name', '')}"))
            elif tag == "img" and node.get("image_key"):
                images.append(("image", str(node["image_key"]), ""))
        lines.append("".join(parts))
    return "\n".join(lines), tuple(images)


def parse_event(event: dict[str, Any], bot_open_id: str) -> Parsed | None:
    """畸形事件、机器人自发消息返回 None(调用方静默丢弃)。"""
    try:
        sender = event["sender"]
        message = event["message"]
        sender_open_id = str(sender["sender_id"]["open_id"])
        if sender.get("sender_type") != SENDER_TYPE_USER or sender_open_id == bot_open_id:
            return None
        content = json.loads(message["content"])
        replace, mentioned_bot = _mention_names(message.get("mentions") or [], bot_open_id)
        kind = str(message["message_type"])
        text = ""
        resources: tuple[tuple[str, str, str], ...] = ()
        if kind == "text":
            text = _apply(str(content.get("text", "")), replace).strip()
        elif kind == "post":
            flat, resources = _flatten_post(content, replace)
            text = _apply(flat, replace).strip()
        elif kind == "image":
            resources = (("image", str(content["image_key"]), ""),)
        elif kind == "file":
            resources = (("file", str(content["file_key"]), str(content.get("file_name", ""))),)
        elif kind == "audio":
            resources = (("audio", str(content["file_key"]), ""),)
        else:
            text = UNSUPPORTED_TEXT.format(kind=kind)
        return Parsed(
            message_id=str(message["message_id"]),
            chat_id=str(message["chat_id"]),
            chat_type=str(message["chat_type"]),
            sender_open_id=sender_open_id,
            text=text,
            mentioned_bot=mentioned_bot,
            resources=resources,
            voice=kind == "audio",
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
