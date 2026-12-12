"""钉钉域纯函数:事件解析(文本/语音转写/图片/文件/富文本/群@)与群内授权策略。"""

from __future__ import annotations

from typing import Any

import pytest

from modules.dingtalk.domain.message import Parsed, parse_event
from modules.dingtalk.domain.policy import Decision, GroupScope, Policy, decide


def event(
    *,
    msgtype: str = "text",
    conv: str = "2",
    text: str = "你好",
    content: dict[str, Any] | None = None,
    sender: str = "staff1",
    at: bool | None = True,
    mid: str = "msg1",
    cid: str = "cidABC",
) -> dict[str, Any]:
    d: dict[str, Any] = {
        "msgId": mid,
        "conversationId": cid,
        "conversationType": conv,
        "msgtype": msgtype,
        "senderStaffId": sender,
        "senderId": "$:LWCP_v1:$enc",
        "senderNick": "小王",
        "robotCode": "dingbot",
        "sessionWebhook": "https://oapi.dingtalk.com/robot/sendBySession?session=abc",
        "sessionWebhookExpiredTime": 1893456000000,
        "chatbotUserId": "$:bot",
    }
    if at is not None:
        d["isInAtList"] = at
    if msgtype == "text":
        d["text"] = {"content": text}
    if content is not None:
        d["content"] = content
    return d


# ---------------------------------------------------------------- 解析
def test_should_parse_group_text_and_strip_the_leading_bot_mention() -> None:
    p = parse_event(event(text="@机器人 帮我看下日志"))
    assert p is not None
    assert (p.text, p.is_group, p.in_at_list) == ("帮我看下日志", True, True)
    assert (p.message_id, p.conversation_id, p.sender_id, p.sender_nick) == (
        "msg1",
        "cidABC",
        "staff1",
        "小王",
    )


def test_should_keep_single_chat_text_untouched() -> None:
    p = parse_event(event(conv="1", text="  @某人 的事  ", at=None))
    assert (
        p is not None and p.is_group is False and p.text == "@某人 的事"
    )  # 单聊不是对机器人的 @,不剥


def test_should_prefer_staff_id_and_fall_back_to_sender_id() -> None:
    e = event()
    del e["senderStaffId"]
    p = parse_event(e)
    assert p is not None and p.sender_id == "$:LWCP_v1:$enc"


def test_should_keep_reply_context() -> None:
    p = parse_event(event())
    assert p is not None
    assert p.session_webhook.startswith("https://oapi.dingtalk.com/")
    assert (p.session_webhook_expires_ms, p.robot_code) == (1893456000000, "dingbot")


def test_should_use_recognition_as_text_for_voice_and_flag_it() -> None:
    p = parse_event(
        event(
            conv="1",
            msgtype="audio",
            content={"recognition": "帮我查下订单", "duration": 3000, "downloadCode": "dc"},
        )
    )
    assert p is not None
    assert (p.text, p.voice, p.resources) == ("帮我查下订单", True, ())


def test_should_mark_voice_without_recognition_so_caller_can_ask_to_resend() -> None:
    p = parse_event(
        event(conv="1", msgtype="audio", content={"duration": 3000, "downloadCode": "dc"})
    )
    assert p is not None and p.voice is True and p.text == ""


def test_should_expose_picture_as_image_resource() -> None:
    p = parse_event(event(conv="1", msgtype="picture", content={"downloadCode": "dc_img"}))
    assert p is not None and p.resources == (("image", "dc_img", ""),)


def test_should_expose_file_with_name() -> None:
    p = parse_event(
        event(
            conv="1",
            msgtype="file",
            content={"downloadCode": "dc_f", "fileName": "报告.pdf", "fileId": "x"},
        )
    )
    assert p is not None and p.resources == (("file", "dc_f", "报告.pdf"),)


def test_should_flatten_rich_text_and_collect_embedded_pictures() -> None:
    content = {
        "richText": [
            {"text": "看这张图 "},
            {"type": "picture", "downloadCode": "dc_p"},
            {"text": "怎么样"},
        ]
    }
    p = parse_event(event(conv="1", msgtype="richText", content=content))
    assert p is not None
    assert p.text == "看这张图 怎么样"
    assert p.resources == (("image", "dc_p", ""),)


def test_should_say_unsupported_for_other_message_types() -> None:
    p = parse_event(event(conv="1", msgtype="video", content={"downloadCode": "v"}))
    assert (
        p is not None and p.unsupported_kind == "video" and p.text == ""
    )  # 不把占位串当指令投给 CC


@pytest.mark.parametrize("bad", [{}, {"msgId": "m"}, {"msgtype": "text"}])
def test_should_return_none_for_malformed_events(bad: dict[str, Any]) -> None:
    assert parse_event(bad) is None


# ---------------------------------------------------------------- 授权
def parsed(group: bool, sender: str, at: bool = True) -> Parsed:
    return Parsed(
        message_id="m",
        conversation_id="c",
        is_group=group,
        sender_id=sender,
        sender_nick="n",
        text="x",
        in_at_list=at,
        resources=(),
        voice=False,
        session_webhook="",
        session_webhook_expires_ms=0,
        robot_code="r",
    )


EVERYONE = Policy(group_scope=GroupScope.everyone, allowlist=())
ALLOW = Policy(group_scope=GroupScope.allowlist, allowlist=("staff_ok",))


@pytest.mark.parametrize(
    ("policy", "group", "sender", "at", "expected"),
    [
        (EVERYONE, True, "any", True, Decision.allow),
        (EVERYONE, True, "any", False, Decision.ignore),  # 群里没 @ 机器人一律忽略
        (EVERYONE, False, "any", True, Decision.allow),  # 单聊无需 @
        (ALLOW, True, "staff_ok", True, Decision.allow),
        (ALLOW, True, "stranger", True, Decision.deny),
        (ALLOW, True, "stranger", False, Decision.ignore),
        (ALLOW, False, "stranger", True, Decision.deny),
        (ALLOW, False, "staff_ok", True, Decision.allow),
    ],
)
def test_should_decide_by_scope_chat_type_and_mention(
    policy: Policy, group: bool, sender: str, at: bool, expected: Decision
) -> None:
    assert decide(parsed(group, sender, at), policy) is expected
