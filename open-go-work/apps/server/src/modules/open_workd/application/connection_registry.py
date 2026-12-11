"""连接注册表(内存):node_id -> 活动连接,并负责请求/响应 id 关联。"""
from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Final

from modules.open_workd.application.rpc import encode_notification, encode_request
from modules.open_workd.domain.machine import NodeMemory
from modules.open_workd.domain.node import NodeOffline, RpcRemoteError, RpcTimeout
from modules.open_workd.domain.ports import ConnectionClosed, NodeConnection

logger = logging.getLogger(__name__)

CLOSE_REPLACED: Final = 4000


class NodeLink:
    """一条已通过握手的节点连接。发送加锁:会话循环与 request() 来自不同任务。"""

    def __init__(self, node_id: int, conn: NodeConnection) -> None:
        self.node_id = node_id
        self._conn = conn
        self._send_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future[Any]] = {}
        self._pending_methods: dict[str, str] = {}
        # 最近一次心跳的内存快照:随连接生灭,离线即无(不展示过期数据)
        self.memory: NodeMemory | None = None

    async def send_text(self, text: str) -> None:
        async with self._send_lock:
            await self._conn.send_text(text)

    async def receive_text(self) -> str:
        return await self._conn.receive_text()

    async def close(self, code: int) -> None:
        await self._conn.close(code)

    @staticmethod
    def next_request_id() -> str:
        # 全局唯一而非每连接计数:节点的命令回执按 id 持久化、跨重连/重启存活,
        # 每连接从 s1 重来的 id 会撞上旧回执,被当作重放而不执行
        return uuid.uuid4().hex

    def add_pending(self, request_id: str, method: str) -> asyncio.Future[Any]:
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        self._pending_methods[request_id] = method
        return future

    def pending_method(self, request_id: str) -> str | None:
        return self._pending_methods.get(request_id)

    def drop_pending(self, request_id: str) -> None:
        self._pending.pop(request_id, None)
        self._pending_methods.pop(request_id, None)

    def resolve(self, request_id: str, result: Any) -> None:
        future = self._pending.get(request_id)
        if future is not None and not future.done():
            future.set_result(result)

    def reject(self, request_id: str, code: int, message: str) -> None:
        future = self._pending.get(request_id)
        if future is not None and not future.done():
            future.set_exception(RpcRemoteError(code, message))

    def fail_all_pending(self) -> None:
        """连接结束:未决请求立即以离线失败,不让调用方干等到超时。"""
        for future in self._pending.values():
            if not future.done():
                future.set_exception(NodeOffline(f"node {self.node_id} disconnected"))
        self._pending.clear()
        self._pending_methods.clear()


class ConnectionRegistry:
    def __init__(self) -> None:
        self._links: dict[int, NodeLink] = {}

    def get(self, node_id: int) -> NodeLink | None:
        return self._links.get(node_id)

    def is_online(self, node_id: int) -> bool:
        return node_id in self._links

    def memory_of(self, node_id: int) -> NodeMemory | None:
        link = self._links.get(node_id)
        return None if link is None else link.memory

    def online_ids(self) -> tuple[int, ...]:
        """当前有活动连接的节点 id(升序)。全内存读,供全局推送指纹用。"""
        return tuple(sorted(self._links))

    async def register(self, link: NodeLink) -> None:
        """同一节点新连接顶替旧连接:旧连接 close(4000),其未决请求立即失败。"""
        previous = self._links.get(link.node_id)
        self._links[link.node_id] = link
        if previous is None:
            return
        logger.info("open-workd node %s connection replaced", link.node_id)
        previous.fail_all_pending()
        try:
            await previous.close(CLOSE_REPLACED)
        except ConnectionClosed:
            logger.debug("open-workd node %s old connection already closed", link.node_id)

    def unregister(self, link: NodeLink) -> None:
        # 仅当仍是自己时才摘除:被顶替的旧连接收尾不能误删新连接
        if self._links.get(link.node_id) is link:
            del self._links[link.node_id]
        link.fail_all_pending()

    async def request(
        self, node_id: int, method: str, params: dict[str, Any], timeout: float
    ) -> Any:
        link = self._links.get(node_id)
        if link is None:
            raise NodeOffline(f"node {node_id} is offline")
        request_id = link.next_request_id()
        future = link.add_pending(request_id, method)
        try:
            try:
                await link.send_text(encode_request(request_id, method, params))
            except ConnectionClosed as exc:
                raise NodeOffline(f"node {node_id} disconnected") from exc
            try:
                return await asyncio.wait_for(future, timeout)
            except TimeoutError as exc:
                raise RpcTimeout(f"node {node_id} did not answer {method} in {timeout}s") from exc
        finally:
            link.drop_pending(request_id)

    async def notify(self, node_id: int, method: str, params: dict[str, Any]) -> None:
        """控制面 -> 节点通知(无应答):stdin、终端输入/改尺寸、关 stdin。"""
        link = self._links.get(node_id)
        if link is None:
            raise NodeOffline(f"node {node_id} is offline")
        try:
            await link.send_text(encode_notification(method, params))
        except ConnectionClosed as exc:
            raise NodeOffline(f"node {node_id} disconnected") from exc
