"""同步调用方 -> 主事件循环上的异步 IM 传输。

RoutingSender 是同步的(在工作线程里被调),而钉钉传输是异步 httpx:这里把协程投回主循环并等结果。
只能从非事件循环线程调用:在循环线程里同步等待同一个循环,会自己等自己而死锁,所以直接拒绝。
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

SEND_TIMEOUT_SEC = 90


class SyncTransportBridge:
    def __init__(
        self, get_transport: Callable[[], Any], loop: asyncio.AbstractEventLoop, channel_name: str
    ) -> None:
        self._get_transport = get_transport
        self._loop = loop
        self._channel_name = channel_name

    def _run(self, make_call: Callable[[Any], Any]) -> None:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass  # 当前线程没有运行中的循环:正常
        else:
            raise RuntimeError("不能在事件循环线程里同步发送(会死锁),请用 asyncio.to_thread 调用")
        transport = self._get_transport()
        if transport is None:
            raise RuntimeError(f"{self._channel_name}未连接(未绑定或连接已断开),无法主动发送")
        asyncio.run_coroutine_threadsafe(make_call(transport), self._loop).result(
            timeout=SEND_TIMEOUT_SEC
        )

    def send_text(self, target: str, text: str) -> None:
        self._run(lambda t: t.send_text(target, text))

    def send_file(self, target: str, path: Path) -> None:
        self._run(lambda t: t.send_file(target, path))
