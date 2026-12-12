"""主动发送路由(文本/文件):按接收者会话号所属渠道分发。

场景:重启补告、交付文件推送、/api/send 这类「没有可回复的原消息」的主动出站。
非微信渠道的会话键带前缀(feishu:<chat_id>、dingtalk:<u|g>:<id>);绝不能把它当微信号投给 iLink。
各渠道传输统一成同步的 send_text(target, text) / send_file(target, path),
target 是去掉渠道前缀后的部分。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from domain.message import CHANNEL_PREFIXES, channel_of_sender

CHANNEL_NAME = {"feishu": "飞书", "dingtalk": "钉钉"}


class RoutingSender:
    def __init__(
        self,
        *,
        wechat_text: Callable[[str, str], None],
        wechat_file: Callable[[str, Path], None],
        transports: Mapping[str, Callable[[], Any]],
    ) -> None:
        self._wechat_text = wechat_text
        self._wechat_file = wechat_file
        self._transports = transports

    def _target(self, channel: str, to: str) -> tuple[Any, str]:
        getter = self._transports.get(channel)
        transport = getter() if getter else None
        if transport is None:
            raise RuntimeError(
                f"{CHANNEL_NAME.get(channel, channel)}未连接(未绑定或连接已断开),无法主动发送"
            )
        return transport, to.removeprefix(CHANNEL_PREFIXES[channel])

    def send_text(self, to: str, text: str) -> None:
        channel = channel_of_sender(to)
        if channel == "ilink":
            self._wechat_text(to, text)
            return
        transport, target = self._target(channel, to)
        transport.send_text(target, text)

    def send_file(self, to: str, path: Path) -> None:
        channel = channel_of_sender(to)
        if channel == "ilink":
            self._wechat_file(to, path)
            return
        transport, target = self._target(channel, to)
        transport.send_file(target, path)
