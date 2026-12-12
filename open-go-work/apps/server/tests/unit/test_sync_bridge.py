"""同步线程 -> 主循环异步传输的桥:在事件循环线程里调用会自己等自己,必须明确拒绝。"""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

import pytest

from application.sync_bridge import SyncTransportBridge


class AsyncTransport:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []

    async def send_text(self, target: str, text: str) -> None:
        self.sent.append((target, text))

    async def send_file(self, target: str, path: Path) -> None:
        self.sent.append((target, path.name))


async def test_should_run_async_transport_from_a_worker_thread() -> None:
    transport = AsyncTransport()
    bridge = SyncTransportBridge(lambda: transport, asyncio.get_running_loop(), "钉钉")
    await asyncio.to_thread(bridge.send_text, "g:c1", "hi")
    await asyncio.to_thread(bridge.send_file, "u:s1", Path("/x/a.txt"))
    assert transport.sent == [("g:c1", "hi"), ("u:s1", "a.txt")]


async def test_should_refuse_when_called_on_the_event_loop_thread() -> None:
    bridge = SyncTransportBridge(lambda: AsyncTransport(), asyncio.get_running_loop(), "钉钉")
    with pytest.raises(RuntimeError, match="事件循环"):
        bridge.send_text("g:c1", "hi")  # 在循环线程里同步等循环 = 死锁


async def test_should_fail_clearly_when_not_connected() -> None:
    bridge = SyncTransportBridge(lambda: None, asyncio.get_running_loop(), "钉钉")
    with pytest.raises(RuntimeError, match="钉钉未连接"):
        await asyncio.to_thread(bridge.send_text, "g:c1", "hi")


def test_should_not_depend_on_which_thread_made_the_bridge() -> None:
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    transport = AsyncTransport()
    bridge = SyncTransportBridge(lambda: transport, loop, "钉钉")
    bridge.send_text("g:c1", "hi")  # 普通线程直接可用
    assert transport.sent == [("g:c1", "hi")]
    loop.call_soon_threadsafe(loop.stop)
