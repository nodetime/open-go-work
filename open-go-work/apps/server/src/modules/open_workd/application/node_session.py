"""节点长连接会话:握手(challenge/auth/ready)+ JSON-RPC 循环。

日志纪律:只记 node_id / 方法名 / 错误码;不记 nonce、签名、公钥、session.output 数据。
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from domain.timeutil import now_utc
from modules.open_workd.application.connection_registry import ConnectionRegistry, NodeLink
from modules.open_workd.application.rpc import (
    ERROR_INVALID_PARAMS,
    ERROR_INVALID_REQUEST,
    ERROR_METHOD_NOT_FOUND,
    ERROR_PARSE,
    RpcFailure,
    encode_error,
    encode_notification,
    encode_success,
)
from modules.open_workd.application.stream_ack import ChannelAckState
from modules.open_workd.domain.handshake import MS_PER_SECOND, HandshakeRejected, verify_auth
from modules.open_workd.domain.node import (
    NODE_REPORTABLE_STATES,
    assessment_items_json,
    cap_reported_state,
    compute_verdict,
    has_doctor_fake_item,
)
from modules.open_workd.domain.ports import ConnectionClosed, NodeConnection, OpenWorkdStore
from modules.open_workd.domain.protocol import (
    DOCTOR_FAKE_CAPABILITY,
    ERROR_ASSESSMENT_NOT_PASSED,
    ERROR_UNAUTHENTICATED,
    ERROR_VERSION_INCOMPATIBLE,
    HANDSHAKE_TIMEOUT_SECONDS,
    PROTOCOL_VERSION,
    SIGNATURE_WINDOW_SECONDS,
    Auth,
    Challenge,
    NodeHeartbeatParams,
    NodeHelloParams,
    NodeHelloResult,
    Ready,
    Rejected,
    SessionOutputParams,
    StreamAckParams,
)
from modules.open_workd.domain.protocol_gen import (
    ErrorResponse,
    Notification,
    Request,
    SuccessResponse,
    Verdict,
)

logger = logging.getLogger(__name__)

CLOSE_POLICY_VIOLATION = 1008
NONCE_BYTES = 32
ACK_BATCH_SIZE = 64
ACK_INTERVAL_SECONDS = 1.0
METHOD_STREAM_RESUME = "stream.resume"
METHOD_NODE_HELLO = "node.hello"
STATE_RUNNING = "running"
STATE_WAITING = "waiting"
REJECT_MESSAGE = "authentication failed"


@dataclass(frozen=True)
class SessionConfig:
    """可注入的时间参数:测试用小值替代长等待。"""

    handshake_timeout: float = HANDSHAKE_TIMEOUT_SECONDS
    signature_window: int = SIGNATURE_WINDOW_SECONDS
    ack_batch_size: int = ACK_BATCH_SIZE
    ack_interval: float = ACK_INTERVAL_SECONDS


@dataclass
class _Context:
    link: NodeLink
    channels: dict[str, ChannelAckState]
    # 本连接是否已完成 node.hello:之前的任何方法都拒绝,版本与伪造评估闸门不可绕过
    hello_done: bool = False


Handler = Callable[["NodeSessionHandler", _Context, dict[str, Any]], Awaitable[dict[str, Any]]]


def _parse_params[M: BaseModel](model: type[M], params: dict[str, Any]) -> M:
    try:
        return model.model_validate(params)
    except ValidationError as exc:
        raise RpcFailure(
            ERROR_INVALID_PARAMS, f"invalid params: {exc.error_count()} error(s)"
        ) from exc


class NodeSessionHandler:
    def __init__(
        self,
        store: OpenWorkdStore,
        registry: ConnectionRegistry,
        config: SessionConfig | None = None,
        clock: Callable[[], datetime] = now_utc,
        monotonic: Callable[[], float] = time.monotonic,
        *,
        allow_doctor_fake: bool = False,
    ) -> None:
        self._store = store
        self._registry = registry
        self._config = config or SessionConfig()
        self._clock = clock
        self._monotonic = monotonic
        self._allow_doctor_fake = allow_doctor_fake
        self._handlers: dict[str, Handler] = {
            METHOD_NODE_HELLO: NodeSessionHandler._on_hello,
            "node.heartbeat": NodeSessionHandler._on_heartbeat,
            "session.output": NodeSessionHandler._on_session_output,
        }

    async def serve(self, conn: NodeConnection) -> None:
        try:
            link = await self._handshake(conn)
            if link is None:
                return
            # 注册推迟到 hello 成功:未通过版本/评估闸门的连接不对外可见,也收不到控制面请求
            ctx = _Context(link, {})
            flusher = asyncio.create_task(self._ack_flusher(ctx))
            try:
                await self._rpc_loop(ctx)
            finally:
                # 先停 flusher 再摘注册:断线后不得再向已关闭的连接发 ack
                flusher.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await flusher
                self._registry.unregister(link)
        except ConnectionClosed:
            logger.debug("open-workd connection closed by peer")

    # ---------------------------------------------------------------- 握手
    async def _handshake(self, conn: NodeConnection) -> NodeLink | None:
        nonce = base64.b64encode(secrets.token_bytes(NONCE_BYTES)).decode()
        challenge = Challenge(type="challenge", nonce=nonce, server_time=self._now_ms())
        await conn.send_text(challenge.model_dump_json())
        try:
            raw = await asyncio.wait_for(conn.receive_text(), self._config.handshake_timeout)
            auth = Auth.model_validate_json(raw)
            node = verify_auth(
                auth,
                node=self._store.get_node(auth.node_id),
                expected_nonce=nonce,
                now_ms=self._now_ms(),
                window_seconds=self._config.signature_window,
            )
        except (TimeoutError, ValidationError, HandshakeRejected) as exc:
            # 具体原因只进日志;对端一律收到同一条 Rejected
            logger.warning(
                "open-workd handshake rejected: %s", type(exc).__name__ + ": " + _reason(exc)
            )
            await self._reject(conn)
            return None
        await conn.send_text(Ready(type="ready", node_id=node.id).model_dump_json())
        return NodeLink(node.id, conn)

    async def _reject(self, conn: NodeConnection) -> None:
        rejected = Rejected(type="rejected", code=ERROR_UNAUTHENTICATED, message=REJECT_MESSAGE)
        try:
            await conn.send_text(rejected.model_dump_json())
        finally:
            await conn.close(CLOSE_POLICY_VIOLATION)

    # ------------------------------------------------------------ RPC 循环
    async def _rpc_loop(self, ctx: _Context) -> None:
        while True:
            raw = await ctx.link.receive_text()
            if not await self._dispatch(ctx, raw):
                return

    async def _dispatch(self, ctx: _Context, raw: str) -> bool:
        """处理一条入站消息;返回 False 表示应结束会话。"""
        try:
            message = _decode_message(raw)
        except RpcFailure as failure:
            await ctx.link.send_text(encode_error(None, failure.code, failure.message))
            return True
        if isinstance(message, SuccessResponse):
            was_resume = ctx.link.pending_method(message.id) == METHOD_STREAM_RESUME
            ctx.link.resolve(message.id, message.result)
            if was_resume:
                # 重放完成:把重放期间收到的数据立刻确认,节点据此裁剪
                await self._flush_acks(ctx)
            return True
        if isinstance(message, ErrorResponse):
            if message.id is not None:
                ctx.link.reject(message.id.root, message.error.code, message.error.message)
            return True
        return await self._handle_call(ctx, message)

    async def _handle_call(self, ctx: _Context, message: Request | Notification) -> bool:
        request_id = message.id if isinstance(message, Request) else None
        handler = self._handlers.get(message.method)
        try:
            if not ctx.hello_done and message.method != METHOD_NODE_HELLO:
                raise RpcFailure(
                    ERROR_INVALID_REQUEST, "node.hello required before other methods", close=True
                )
            if handler is None:
                raise RpcFailure(ERROR_METHOD_NOT_FOUND, f"method not found: {message.method}")
            result = await handler(self, ctx, message.params)
        except RpcFailure as failure:
            logger.info(
                "open-workd node %s %s failed: code=%s",
                ctx.link.node_id,
                message.method,
                failure.code,
            )
            if request_id is not None:
                await ctx.link.send_text(encode_error(request_id, failure.code, failure.message))
            if failure.close:
                await ctx.link.close(CLOSE_POLICY_VIOLATION)
                return False
            return True
        if request_id is not None:
            await ctx.link.send_text(encode_success(request_id, result))
        return True

    # ------------------------------------------------------------ 方法处理
    async def _on_hello(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        # 版本先于结构校验:未来版本的参数形状可能已变,不能先被 -32602 掩盖
        if params.get("protocol_version") != PROTOCOL_VERSION:
            raise RpcFailure(
                ERROR_VERSION_INCOMPATIBLE,
                f"unsupported protocol_version, server speaks {PROTOCOL_VERSION}",
                close=True,
            )
        hello = _parse_params(NodeHelloParams, params)
        if not self._allow_doctor_fake and (
            DOCTOR_FAKE_CAPABILITY in hello.capabilities
            or has_doctor_fake_item(hello.assessment.items)
        ):
            raise RpcFailure(
                ERROR_ASSESSMENT_NOT_PASSED,
                "test-only doctor-fake node not allowed",
                close=True,
            )
        verdict = compute_verdict(hello.assessment.items)
        state = STATE_WAITING if verdict is Verdict.blocked else STATE_RUNNING
        self._store.mark_hello(
            ctx.link.node_id,
            open_workd_version=hello.open_workd_version,
            os=hello.os,
            arch=hello.arch,
            node_runtime=hello.node_runtime,
            state=state,
            now=self._clock(),
        )
        self._store.save_assessment(
            ctx.link.node_id,
            hello.assessment.checked_at,
            verdict.value,
            assessment_items_json(hello.assessment.items),
        )
        if not ctx.hello_done:
            ctx.hello_done = True
            await self._registry.register(ctx.link)
        result = NodeHelloResult(accepted=True, server_time=self._now_ms())
        return result.model_dump(mode="json")

    async def _on_heartbeat(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        heartbeat = _parse_params(NodeHeartbeatParams, params)
        reported = heartbeat.state.value
        if reported not in NODE_REPORTABLE_STATES:
            raise RpcFailure(ERROR_INVALID_PARAMS, f"state not reportable by node: {reported}")
        state = cap_reported_state(reported, self._store.latest_verdict(ctx.link.node_id))
        self._store.mark_heartbeat(ctx.link.node_id, state=state, now=self._clock())
        return {"ok": True}

    async def _on_session_output(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        output = _parse_params(SessionOutputParams, params)
        channel = ctx.channels.setdefault(output.channel, ChannelAckState())
        if channel.accept(output.seq):
            now = self._monotonic()
            if channel.should_ack(now, self._config.ack_batch_size, self._config.ack_interval):
                ack = StreamAckParams(channel=output.channel, seq=channel.mark_acked(now))
                await ctx.link.send_text(
                    encode_notification("stream.ack", ack.model_dump(mode="json"))
                )
        return {}

    async def _ack_flusher(self, ctx: _Context) -> None:
        """周期兜底:不足批量的通道尾部也必须被确认,否则节点永远等不到 ack。"""
        try:
            while True:
                await asyncio.sleep(self._config.ack_interval)
                await self._flush_acks(ctx)
        except ConnectionClosed:
            logger.debug(
                "open-workd node %s ack flusher stopped: connection closed", ctx.link.node_id
            )

    async def _flush_acks(self, ctx: _Context) -> None:
        for channel_name, state in list(ctx.channels.items()):
            if state.has_pending_ack():
                ack = StreamAckParams(channel=channel_name, seq=state.mark_acked(self._monotonic()))
                await ctx.link.send_text(
                    encode_notification("stream.ack", ack.model_dump(mode="json"))
                )

    def _now_ms(self) -> int:
        return int(self._clock().timestamp() * MS_PER_SECOND)


def _reason(exc: Exception) -> str:
    # ValidationError 的文本会回显入参(含签名),只取条数
    if isinstance(exc, ValidationError):
        return f"{exc.error_count()} validation error(s)"
    return str(exc)


def _decode_message(raw: str) -> Request | Notification | SuccessResponse | ErrorResponse:
    try:
        payload = json.loads(raw)
    except ValueError as exc:
        raise RpcFailure(ERROR_PARSE, "parse error") from exc
    if not isinstance(payload, dict):
        raise RpcFailure(ERROR_INVALID_REQUEST, "invalid request")
    try:
        if "method" in payload:
            model = Request if "id" in payload else Notification
            return model.model_validate(payload)
        if "result" in payload:
            return SuccessResponse.model_validate(payload)
        if "error" in payload:
            return ErrorResponse.model_validate(payload)
    except ValidationError as exc:
        raise RpcFailure(ERROR_INVALID_REQUEST, "invalid request") from exc
    raise RpcFailure(ERROR_INVALID_REQUEST, "invalid request")
