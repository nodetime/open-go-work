"""失败告警:微信可用走微信;微信没接/没起时退到最近接入的飞书/钉钉会话,不再静默丢弃。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from application.alerter import ImAlerter


class Bridge:
    def __init__(self, up: bool = True) -> None:
        self.bot: object | None = object() if up else None
        self.sent: list[tuple[str, str]] = []

    def send_text(self, to: str, text: str) -> None:
        self.sent.append((to, text))


class Router:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    def send_text(self, to: str, text: str) -> None:
        self.sent.append((to, text))


def contacts(*senders: str) -> Any:
    return SimpleNamespace(list_all=lambda: [SimpleNamespace(sender=s) for s in senders])


def projects(latest: str | None) -> Any:
    return SimpleNamespace(latest_im_sender=lambda: latest)


async def test_should_alert_the_wechat_owner_when_wechat_is_up() -> None:
    bridge, router = Bridge(), Router()
    await ImAlerter(bridge, contacts("wx_owner"), projects("feishu:oc_1"), router).alert("挂了")
    assert bridge.sent == [("wx_owner", "挂了")] and router.sent == []


async def test_should_fall_back_to_the_latest_im_session_when_wechat_is_down() -> None:
    bridge, router = Bridge(up=False), Router()
    await ImAlerter(bridge, contacts("wx_owner"), projects("dingtalk:g:c1"), router).alert("挂了")
    assert bridge.sent == [] and router.sent == [("dingtalk:g:c1", "挂了")]


async def test_should_fall_back_when_wechat_has_no_contact() -> None:
    bridge, router = Bridge(), Router()
    await ImAlerter(bridge, contacts(), projects("feishu:oc_1"), router).alert("挂了")
    assert router.sent == [("feishu:oc_1", "挂了")]


async def test_should_drop_silently_when_no_channel_is_available() -> None:
    bridge, router = Bridge(up=False), Router()
    await ImAlerter(bridge, contacts(), projects(None), router).alert("挂了")
    assert bridge.sent == [] and router.sent == []


async def test_should_not_raise_when_the_fallback_channel_fails() -> None:
    class Broken(Router):
        def send_text(self, to: str, text: str) -> None:
            raise RuntimeError("钉钉未连接")

    await ImAlerter(Bridge(up=False), contacts(), projects("dingtalk:g:c1"), Broken()).alert("挂了")
