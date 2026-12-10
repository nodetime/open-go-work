"""控制面能力隧道:把节点经 WS 发来的受限 HTTP 请求转给模型网关 / 内部审批接口。

日志纪律:只记 node_id / target / 状态码;不记请求与响应体、路径查询串、密钥与桥令牌。
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Final

from modules.open_workd.domain.ports import (
    OpenWorkdStore,
    TunnelUpstream,
    TunnelUpstreamError,
    UpstreamResponse,
)
from modules.open_workd.domain.protocol_gen import TunnelRequestParams
from modules.open_workd.domain.tunnel import (
    STATUS_BAD_GATEWAY,
    STATUS_CONFLICT,
    STATUS_FORBIDDEN,
    STATUS_TOO_MANY,
    TARGET_GATEWAY,
    TUNNEL_BLOCKED_NODE_STATES,
    TUNNEL_MAX_CONCURRENT_STREAMS,
    inbound_headers,
    is_allowed,
    outbound_headers,
)

logger = logging.getLogger(__name__)

STATUS_BAD_REQUEST: Final = 400
JSON_CONTENT_TYPE: Final = {"content-type": "application/json"}


@dataclass(frozen=True)
class TunnelTargets:
    """上游地址与真实凭据;取值延迟到每次请求:网关重启/换 key 后无需重建服务。"""

    gateway_base_url: Callable[[], str]
    gateway_key: Callable[[], str]
    approvals_base_url: Callable[[], str]
    bridge_token: Callable[[], str]


class TunnelStream:
    """一次隧道请求的结果:状态 + 头 + 按序的响应体块;close 释放并发名额与上游连接。"""

    def __init__(
        self,
        status: int,
        headers: dict[str, str],
        chunks: AsyncIterator[bytes],
        close: Callable[[], None] | None = None,
        aclose: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self.status = status
        self.headers = headers
        self.chunks = chunks
        self._release = close
        self._aclose = aclose
        self._closed = False

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._aclose is not None:
                await self._aclose()
        finally:
            if self._release is not None:
                self._release()


async def _single(body: bytes) -> AsyncIterator[bytes]:
    yield body


def _denied(status: int, code: str) -> TunnelStream:
    body = json.dumps({"error": {"type": "tunnel_denied", "message": code}}).encode()
    return TunnelStream(status, dict(JSON_CONTENT_TYPE), _single(body))


class TunnelService:
    def __init__(
        self, store: OpenWorkdStore, upstream: TunnelUpstream, targets: TunnelTargets
    ) -> None:
        self._store = store
        self._upstream = upstream
        self._targets = targets
        self._active: dict[int, set[str]] = {}

    def active_count(self, node_id: int) -> int:
        return len(self._active.get(node_id, ()))

    async def open(self, node_id: int, params: TunnelRequestParams) -> TunnelStream:
        """永不抛业务异常:拒绝/上游失败都表达为带状态码的流,节点原样转给 HTTP 客户端。"""
        target = params.target.value
        if not self._node_usable(node_id):
            logger.info("open-workd tunnel denied node=%s reason=node_state", node_id)
            return _denied(STATUS_FORBIDDEN, "node_not_allowed")
        if not is_allowed(target, params.method, params.path):
            logger.info("open-workd tunnel denied node=%s target=%s reason=path", node_id, target)
            return _denied(STATUS_FORBIDDEN, "path_not_allowed")
        try:
            body = base64.b64decode(params.body_base64, validate=True)
        except (binascii.Error, ValueError):
            return _denied(STATUS_BAD_REQUEST, "invalid_body")
        slots = self._active.setdefault(node_id, set())
        if params.stream_id in slots:
            return _denied(STATUS_CONFLICT, "duplicate_stream")
        if len(slots) >= TUNNEL_MAX_CONCURRENT_STREAMS:
            logger.info("open-workd tunnel denied node=%s reason=concurrency", node_id)
            return _denied(STATUS_TOO_MANY, "too_many_streams")
        slots.add(params.stream_id)

        def release() -> None:
            slots.discard(params.stream_id)
            if not slots:
                self._active.pop(node_id, None)

        try:
            upstream = await self._upstream.send(
                params.method.upper(),
                self._url(target, params.path),
                self._headers(target, params.headers),
                body,
            )
        except TunnelUpstreamError as exc:
            release()
            logger.warning("open-workd tunnel node=%s target=%s upstream failed: %s",
                           node_id, target, exc)
            return _denied(STATUS_BAD_GATEWAY, "upstream_unreachable")
        except BaseException:
            release()
            raise
        logger.info("open-workd tunnel node=%s target=%s status=%s", node_id, target,
                    upstream.status)
        return self._stream_of(upstream, release)

    def _stream_of(self, upstream: UpstreamResponse, release: Callable[[], None]) -> TunnelStream:
        return TunnelStream(
            upstream.status,
            inbound_headers(upstream.headers),
            upstream.chunks(),
            close=release,
            aclose=upstream.aclose,
        )

    def _node_usable(self, node_id: int) -> bool:
        node = self._store.get_node(node_id)
        if node is None or node.revoked_at is not None:
            return False
        return node.state not in TUNNEL_BLOCKED_NODE_STATES

    def _url(self, target: str, raw_path: str) -> str:
        base = (
            self._targets.gateway_base_url()
            if target == TARGET_GATEWAY
            else self._targets.approvals_base_url()
        )
        return base.rstrip("/") + raw_path

    def _headers(self, target: str, node_headers: dict[str, str]) -> dict[str, str]:
        headers = outbound_headers(node_headers)
        if target == TARGET_GATEWAY:
            key = self._targets.gateway_key()
            # CC 可能以 Bearer 或 x-api-key 形态访问;两种形态都由控制面给出真实值
            headers["authorization"] = f"Bearer {key}"
            headers["x-api-key"] = key
        else:
            headers["x-bridge-token"] = self._targets.bridge_token()
        return headers
