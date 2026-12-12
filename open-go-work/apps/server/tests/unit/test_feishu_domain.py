"""飞书域纯函数:事件适配(文本/富文本/图片/文件/@解析)与群内授权策略。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from modules.feishu.domain.message import Parsed, parse_event
from modules.feishu.domain.policy import Decision, GroupScope, Policy, decide

BOT = "ou_bot"
OWNER = "ou_owner"


def event(
    *,
    chat_type: str = "group",
    msg_type: str = "text",
    content: dict[str, Any] | None = None,
    mentions: list[dict[str, Any]] | None = None,
    sender: str = "ou_u1",
    sender_type: str = "user",
    mid: str = "om_1",
    chat: str = "oc_1",
) -> dict[str, Any]:
    return {
        "sender": {"sender_id": {"open_id": sender}, "sender_type": sender_type},
        "message": {
            "message_id": mid,
            "chat_id": chat,
            "chat_type": chat_type,
            "message_type": msg_type,
            "content": json.dumps(
                content if content is not None else {"text": "hi"}, ensure_ascii=False
            ),
            "mentions": mentions or [],
        },
    }


def at(key: str, open_id: str, name: str) -> dict[str, Any]:
    return {"key": key, "id": {"open_id": open_id}, "name": name}


# ---------------------------------------------------------------- 事件适配
def test_should_strip_bot_mention_and_detect_it_when_group_text_mentions_bot() -> None:
    p = parse_event(
        event(
            content={"text": "@_user_1 帮我看下 @_user_2"},
            mentions=[at("@_user_1", BOT, "机器人"), at("@_user_2", "ou_x", "小王")],
        ),
        BOT,
    )
    assert p is not None
    assert (p.text, p.mentioned_bot) == ("帮我看下 @小王", True)


def test_should_not_flag_mention_when_only_other_people_are_mentioned() -> None:
    p = parse_event(
        event(content={"text": "@_user_1 你看下"}, mentions=[at("@_user_1", "ou_x", "小王")]), BOT
    )
    assert p is not None and p.mentioned_bot is False


def test_should_keep_sender_and_chat_identity() -> None:
    p = parse_event(event(sender="ou_u9", chat="oc_77", mid="om_5", chat_type="p2p"), BOT)
    assert p is not None
    assert (p.sender_open_id, p.chat_id, p.message_id, p.chat_type) == (
        "ou_u9",
        "oc_77",
        "om_5",
        "p2p",
    )


def test_should_ignore_messages_sent_by_bots_to_avoid_loops() -> None:
    assert parse_event(event(sender_type="app"), BOT) is None
    assert parse_event(event(sender=BOT), BOT) is None


def test_should_flatten_post_content_into_text() -> None:
    content = {
        "title": "周报",
        "content": [
            [{"tag": "text", "text": "第一行"}, {"tag": "a", "text": "链接", "href": "https://x"}],
            [
                {"tag": "at", "user_name": "小王", "user_id": "@_user_1"},
                {"tag": "text", "text": " 请看"},
            ],
        ],
    }
    p = parse_event(
        event(msg_type="post", content=content, mentions=[at("@_user_1", "ou_x", "小王")]), BOT
    )
    assert p is not None
    assert p.text == "周报\n第一行链接\n@小王 请看"


def test_should_expose_image_key_as_attachment_request() -> None:
    p = parse_event(event(msg_type="image", content={"image_key": "img_v3_abc"}), BOT)
    assert p is not None
    assert p.text == ""
    assert p.resources == (("image", "img_v3_abc", ""),)


def test_should_expose_file_key_with_file_name() -> None:
    p = parse_event(
        event(msg_type="file", content={"file_key": "file_v3_x", "file_name": "报告.pdf"}), BOT
    )
    assert p is not None
    assert p.resources == (("file", "file_v3_x", "报告.pdf"),)


def test_should_tell_user_when_message_type_is_unsupported() -> None:
    p = parse_event(event(msg_type="sticker", content={"file_key": "f"}), BOT)
    assert p is not None
    assert "暂不支持" in p.text and "sticker" in p.text


def test_should_return_none_when_payload_is_malformed() -> None:
    assert parse_event({}, BOT) is None
    bad = event()
    bad["message"]["content"] = "not json"
    assert parse_event(bad, BOT) is None


# ---------------------------------------------------------------- 授权策略
def parsed(chat_type: str, sender: str, mentioned: bool) -> Parsed:
    return Parsed(
        message_id="m",
        chat_id="c",
        chat_type=chat_type,
        sender_open_id=sender,
        text="x",
        mentioned_bot=mentioned,
        resources=(),
    )


EVERYONE = Policy(group_scope=GroupScope.everyone, owner_open_id=OWNER, allowlist=())
ALLOWLIST = Policy(group_scope=GroupScope.allowlist, owner_open_id=OWNER, allowlist=("ou_ok",))


@pytest.mark.parametrize(
    ("policy", "chat_type", "sender", "mentioned", "expected"),
    [
        (EVERYONE, "group", "ou_any", True, Decision.allow),
        (EVERYONE, "group", "ou_any", False, Decision.ignore),  # 群里没 @ 一律忽略
        (EVERYONE, "p2p", "ou_any", False, Decision.allow),  # 单聊无需 @
        (ALLOWLIST, "group", OWNER, True, Decision.allow),
        (ALLOWLIST, "group", "ou_ok", True, Decision.allow),
        (ALLOWLIST, "group", "ou_stranger", True, Decision.deny),
        (ALLOWLIST, "group", "ou_stranger", False, Decision.ignore),  # 没 @ 不打扰,也不提示无权限
        (ALLOWLIST, "p2p", "ou_stranger", False, Decision.deny),
        (ALLOWLIST, "p2p", "ou_ok", False, Decision.allow),
    ],
)
def test_should_decide_by_scope_chat_type_and_mention(
    policy: Policy, chat_type: str, sender: str, mentioned: bool, expected: Decision
) -> None:
    assert decide(parsed(chat_type, sender, mentioned), policy) is expected


def test_should_always_allow_owner_even_when_allowlist_is_empty() -> None:
    policy = Policy(group_scope=GroupScope.allowlist, owner_open_id=OWNER, allowlist=())
    assert decide(parsed("group", OWNER, True), policy) is Decision.allow


# ------------------------------------------------ post 兼容(参照官方 openclaw-lark)
def test_should_unwrap_locale_wrapped_post_content() -> None:
    content = {"zh_cn": {"title": "", "content": [[{"tag": "text", "text": "你好"}]]}}
    p = parse_event(event(msg_type="post", content=content), BOT)
    assert p is not None and p.text == "你好"


def test_should_collect_images_embedded_in_post_as_resources() -> None:
    content = {
        "title": "",
        "content": [[{"tag": "text", "text": "看图"}], [{"tag": "img", "image_key": "img_v3_1"}]],
    }
    p = parse_event(event(msg_type="post", content=content), BOT)
    assert p is not None
    assert p.text == "看图"
    assert p.resources == (("image", "img_v3_1", ""),)


def test_should_prefer_zh_cn_then_any_locale_for_post() -> None:
    content = {"en_us": {"title": "", "content": [[{"tag": "text", "text": "hello"}]]}}
    p = parse_event(event(msg_type="post", content=content), BOT)
    assert p is not None and p.text == "hello"


# ------------------------------------------------ 语音消息
def test_should_expose_audio_as_voice_with_downloadable_resource() -> None:
    p = parse_event(
        event(
            chat_type="p2p", msg_type="audio", content={"file_key": "file_v3_a", "duration": 3200}
        ),
        BOT,
    )
    assert p is not None
    assert p.voice is True
    assert p.resources == (("audio", "file_v3_a", ""),)
    assert p.text == ""


def test_should_not_flag_ordinary_messages_as_voice() -> None:
    p = parse_event(event(), BOT)
    assert p is not None and p.voice is False
