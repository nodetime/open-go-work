"""渠道抽象:入站消息带 channel(缺省 ilink),回复器按它分发。"""

import pytest

from application.routing_replier import RoutingReplier, UnknownChannelError
from domain.message import InboundMessage


class _Spy:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    async def typing(self, msg: InboundMessage) -> None:
        self.calls.append(("typing", msg.sender))

    async def reply(self, msg: InboundMessage, text: str) -> None:
        self.calls.append(("reply", f"{msg.sender}:{text}"))


def _msg(channel: str | None = None) -> InboundMessage:
    if channel is None:
        return InboundMessage(sender="wx1", text="hi", context_token="t")
    return InboundMessage(sender="feishu:oc_1", text="hi", context_token="om_1", channel=channel)


def test_should_default_to_ilink_channel_so_legacy_callers_are_unchanged() -> None:
    assert _msg().channel == "ilink"


async def test_should_dispatch_reply_and_typing_by_message_channel() -> None:
    wx, fs = _Spy(), _Spy()
    router = RoutingReplier({"ilink": wx, "feishu": fs})
    await router.reply(_msg(), "a")
    await router.reply(_msg("feishu"), "b")
    await router.typing(_msg("feishu"))
    assert wx.calls == [("reply", "wx1:a")]
    assert fs.calls == [("reply", "feishu:oc_1:b"), ("typing", "feishu:oc_1")]


async def test_should_raise_clear_error_when_channel_has_no_replier() -> None:
    router = RoutingReplier({"ilink": _Spy()})
    with pytest.raises(UnknownChannelError, match="feishu"):
        await router.reply(_msg("feishu"), "x")


def test_should_allow_registering_a_channel_after_construction() -> None:
    """飞书绑定是运行期才发生的事:渠道回复器可晚于路由器注册。"""
    router = RoutingReplier({"ilink": _Spy()})
    router.register("feishu", _Spy())
    assert router.channels() == ("feishu", "ilink")
