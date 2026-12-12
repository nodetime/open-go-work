"""远端执行路由测试共用的假节点:替代 ConnectionRegistry 的 request/notify 出站面。

节点侧 session/fs/pty/git 处理器由并行任务实现;控制面路由只依赖协议形状,
这里按协议应答,并可经 ExecHub 回灌入站帧(session.output / exit、pty.output / exit)。
"""
from __future__ import annotations

from collections.abc import Callable
from typing import Any

from modules.open_workd.application.exec_hub import ExecHub
from modules.open_workd.domain.node import NodeOffline
from modules.open_workd.domain.protocol import SessionExitParams

Responder = Callable[[dict[str, Any]], Any]


class FakeRegistry:
    def __init__(self, hub: ExecHub | None = None) -> None:
        self.hub = hub or ExecHub()
        self.requests: list[tuple[int, str, dict[str, Any]]] = []
        self.notifications: list[tuple[int, str, dict[str, Any]]] = []
        self.responders: dict[str, Responder] = {}
        self.online = True

    def on(self, method: str, responder: Responder) -> None:
        self.responders[method] = responder

    def is_online(self, node_id: int) -> bool:
        return self.online

    def memory_of(self, node_id: int) -> None:
        """节点内存快照:假节点不上报(机器列表会读)。"""
        return None

    async def request(
        self, node_id: int, method: str, params: dict[str, Any], timeout: float
    ) -> Any:
        if not self.online:
            raise NodeOffline(f"node {node_id} is offline")
        self.requests.append((node_id, method, params))
        responder = self.responders.get(method)
        if responder is None:
            return {"ok": True}
        return responder(params)

    async def notify(self, node_id: int, method: str, params: dict[str, Any]) -> None:
        if not self.online:
            raise NodeOffline(f"node {node_id} is offline")
        self.notifications.append((node_id, method, params))

    def methods(self) -> list[str]:
        return [method for _, method, _ in self.requests]

    # ------------------------------------------------ 入站回灌
    def emit_output(self, node_id: int, channel: str, seq: int, line: str) -> None:
        self.hub.session_output(node_id, channel, seq, line)

    def emit_exit(
        self, node_id: int, channel: str, *, code: int | None = 0,
        signal: str | None = None, stderr_tail: str = "",
    ) -> None:
        self.hub.session_exit(node_id, SessionExitParams.model_validate({
            "channel": channel, "code": code, "signal": signal, "stderr_tail": stderr_tail,
        }))
