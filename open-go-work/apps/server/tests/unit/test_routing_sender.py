"""主动发送(文本/文件)按接收者所属渠道路由:feishu:<chat_id> 走飞书,其余走微信。"""

from pathlib import Path

import pytest

from application.routing_sender import RoutingSender
from domain.message import channel_of_sender


class _Feishu:
    def __init__(self) -> None:
        self.texts: list[tuple[str, str]] = []
        self.files: list[tuple[str, Path]] = []

    def send_text(self, chat_id: str, text: str) -> None:
        self.texts.append((chat_id, text))

    def send_file(self, chat_id: str, path: Path) -> None:
        self.files.append((chat_id, path))


def _rig(feishu: _Feishu | None):
    wx_t: list[tuple[str, str]] = []
    wx_f: list[tuple[str, Path]] = []
    sender = RoutingSender(
        wechat_text=lambda to, text: wx_t.append((to, text)),
        wechat_file=lambda to, path: wx_f.append((to, path)),
        transports={"feishu": lambda: feishu},
    )
    return sender, wx_t, wx_f


def test_should_classify_sender_channel() -> None:
    assert channel_of_sender("feishu:oc_1") == "feishu"
    assert channel_of_sender("wxid_abc@im.wechat") == "ilink"


def test_should_route_text_by_sender_prefix() -> None:
    fs = _Feishu()
    sender, wx_t, _ = _rig(fs)
    sender.send_text("feishu:oc_9", "你好")
    sender.send_text("wx_1", "hi")
    assert fs.texts == [("oc_9", "你好")] and wx_t == [("wx_1", "hi")]


def test_should_route_files_by_sender_prefix(tmp_path: Path) -> None:
    fs = _Feishu()
    sender, _, wx_f = _rig(fs)
    f = tmp_path / "a.pdf"
    sender.send_file("feishu:oc_9", f)
    sender.send_file("wx_1", f)
    assert fs.files == [("oc_9", f)] and wx_f == [("wx_1", f)]


def test_should_fail_clearly_when_feishu_is_not_connected() -> None:
    sender, wx_t, _ = _rig(None)
    with pytest.raises(RuntimeError, match="飞书"):
        sender.send_text("feishu:oc_9", "x")
    assert wx_t == []  # 绝不能把飞书会话号误投给微信
