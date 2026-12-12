"""主动发送按会话键前缀路由到多个渠道:feishu:<chat> / dingtalk:<u|g>:<id> / 其余微信。"""

from pathlib import Path

import pytest

from application.routing_sender import RoutingSender
from domain.message import channel_of_sender


class Rec:
    def __init__(self) -> None:
        self.texts: list[tuple[str, str]] = []
        self.files: list[tuple[str, Path]] = []

    def send_text(self, target: str, text: str) -> None:
        self.texts.append((target, text))

    def send_file(self, target: str, path: Path) -> None:
        self.files.append((target, path))


def rig(fs: Rec | None, dt: Rec | None):
    wx_t: list = []
    wx_f: list = []
    router = RoutingSender(
        wechat_text=lambda to, text: wx_t.append((to, text)),
        wechat_file=lambda to, path: wx_f.append((to, path)),
        transports={"feishu": lambda: fs, "dingtalk": lambda: dt},
    )
    return router, wx_t, wx_f


def test_should_classify_three_channels() -> None:
    assert channel_of_sender("feishu:oc_1") == "feishu"
    assert channel_of_sender("dingtalk:g:cidX") == "dingtalk"
    assert channel_of_sender("dingtalk:u:staff1") == "dingtalk"
    assert channel_of_sender("wxid_abc") == "ilink"


def test_should_route_each_channel_to_its_own_transport_with_the_right_target(
    tmp_path: Path,
) -> None:
    fs, dt = Rec(), Rec()
    router, wx_t, wx_f = rig(fs, dt)
    f = tmp_path / "a.pdf"
    router.send_text("feishu:oc_9", "飞书")
    router.send_text("dingtalk:g:cidX", "钉钉群")
    router.send_text("dingtalk:u:staff1", "钉钉私聊")
    router.send_text("wx_1", "微信")
    router.send_file("dingtalk:g:cidX", f)
    router.send_file("feishu:oc_9", f)
    router.send_file("wx_1", f)
    assert fs.texts == [("oc_9", "飞书")] and fs.files == [("oc_9", f)]
    assert dt.texts == [("g:cidX", "钉钉群"), ("u:staff1", "钉钉私聊")] and dt.files == [
        ("g:cidX", f)
    ]
    assert wx_t == [("wx_1", "微信")] and wx_f == [("wx_1", f)]


def test_should_fail_clearly_when_a_channel_is_not_connected_and_never_misroute_to_wechat() -> None:
    router, wx_t, _ = rig(None, None)
    with pytest.raises(RuntimeError, match="钉钉"):
        router.send_text("dingtalk:u:staff1", "x")
    with pytest.raises(RuntimeError, match="飞书"):
        router.send_text("feishu:oc_1", "x")
    assert wx_t == []
