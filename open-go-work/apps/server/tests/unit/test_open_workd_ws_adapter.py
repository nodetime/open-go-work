"""WebSocket 适配器:对端已经走了的各种形态,都要归一成「已关闭」而不是抛到调用方。"""
from __future__ import annotations

from typing import Any

import pytest
from starlette.websockets import WebSocketDisconnect

from modules.open_workd.api.routes import _StarletteConnection


class _GoneWebSocket:
    """对端已断开的 WebSocket:send / close 都按 Starlette 的真实行为抛 WebSocketDisconnect。"""

    async def send_text(self, text: str) -> None:
        raise WebSocketDisconnect(code=1006)

    async def close(self, code: int = 1000, reason: str | None = None) -> None:
        raise WebSocketDisconnect(code=1006)


async def test_should_treat_close_on_already_disconnected_peer_as_closed() -> None:
    """吊销在线节点时,节点收到指令会自毁凭据并断开;控制面随后再 close 时对端已经走了。
    这在真实联调里偶发 WebSocketDisconnect 冒泡,把吊销(及一键重装)打成 500。"""
    connection = _StarletteConnection(_gone())
    await connection.close(4001)  # 不应抛出


def _gone() -> Any:
    return _GoneWebSocket()  # 满足适配器对 WebSocket 的鸭子类型


async def test_should_still_map_send_on_disconnected_peer_to_connection_closed() -> None:
    from modules.open_workd.domain.ports import ConnectionClosed

    connection = _StarletteConnection(_gone())
    with pytest.raises(ConnectionClosed):
        await connection.send_text("x")
