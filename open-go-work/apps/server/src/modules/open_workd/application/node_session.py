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
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError

from domain.timeutil import now_utc
from modules.open_workd.application.connection_registry import ConnectionRegistry, NodeLink
from modules.open_workd.application.exec_hub import ExecHub, lost_session_exit
from modules.open_workd.application.pack_sync import PackSyncService
from modules.open_workd.application.remote_process import (
    METHOD_SESSION_SIGNAL,
    SIGNAL_TIMEOUT_SECONDS,
)
from modules.open_workd.application.rpc import (
    ERROR_INTERNAL,
    ERROR_INVALID_PARAMS,
    ERROR_INVALID_REQUEST,
    ERROR_METHOD_NOT_FOUND,
    ERROR_PARSE,
    RpcFailure,
    encode_error,
    encode_notification,
    encode_success,
)
from modules.open_workd.application.stream_ack import ChannelAckState, StreamCursorBook
from modules.open_workd.application.tunnel_service import TunnelService
from modules.open_workd.domain.handshake import MS_PER_SECOND, HandshakeRejected, verify_auth
from modules.open_workd.domain.machine import NodeMemory
from modules.open_workd.domain.node import (
    NODE_REPORTABLE_STATES,
    OpenWorkdError,
    assessment_items_json,
    cap_reported_state,
    compute_verdict,
    has_doctor_fake_item,
)
from modules.open_workd.domain.ports import (
    ConnectionClosed,
    NodeConnection,
    OpenWorkdStore,
    TunnelUpstreamError,
)
from modules.open_workd.domain.protocol import (
    DOCTOR_FAKE_CAPABILITY,
    ERROR_ASSESSMENT_NOT_PASSED,
    ERROR_UNAUTHENTICATED,
    ERROR_VERSION_INCOMPATIBLE,
    HANDSHAKE_TIMEOUT_SECONDS,
    PROTOCOL_VERSION,
    SIGNATURE_WINDOW_SECONDS,
    STALE_AFTER_SECONDS,
    Auth,
    Challenge,
    NodeHeartbeatParams,
    NodeHelloParams,
    NodeHelloResult,
    PtyExitParams,
    PtyOutputParams,
    Ready,
    Rejected,
    SessionExitParams,
    SessionOutputParams,
    StreamAckParams,
    StreamResumeParams,
    StreamResumeResult,
    TunnelCancelParams,
    TunnelChunkParams,
    TunnelEndParams,
    TunnelRequestParams,
    TunnelRequestResult,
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
# 重放受节点磁盘读与链路背压约束,远比普通请求慢
RESUME_TIMEOUT_SECONDS = 300.0
METHOD_STREAM_RESUME = "stream.resume"
METHOD_NODE_HELLO = "node.hello"
METHOD_TUNNEL_REQUEST = "tunnel.request"
METHOD_TUNNEL_CHUNK = "tunnel.chunk"
METHOD_TUNNEL_END = "tunnel.end"
METHOD_TUNNEL_CANCEL = "tunnel.cancel"
TUNNEL_UPSTREAM_ERROR = "upstream_error"
STATE_RUNNING = "running"
STATE_WAITING = "waiting"
REJECT_MESSAGE = "authentication failed"
# 无主会话回收:SIGTERM 宽限后仍不退就 SIGKILL,宽限与池会话关闭进程的节奏一致
ORPHAN_GRACE_SECONDS = 15.0
ORPHAN_TERM_SIGNAL = "SIGTERM"
ORPHAN_KILL_SIGNAL = "SIGKILL"


@dataclass(frozen=True)
class SessionConfig:
    """可注入的时间参数:测试用小值替代长等待。"""

    handshake_timeout: float = HANDSHAKE_TIMEOUT_SECONDS
    signature_window: int = SIGNATURE_WINDOW_SECONDS
    ack_batch_size: int = ACK_BATCH_SIZE
    ack_interval: float = ACK_INTERVAL_SECONDS
    resume_timeout: float = RESUME_TIMEOUT_SECONDS
    # 断线后等节点重连的宽限(= 失联判定):超过仍未回来,在等的远端会话按丢失收尾
    session_lost_grace: float = STALE_AFTER_SECONDS
    # 回收无主会话时,SIGTERM 之后等多久升级 SIGKILL
    orphan_grace: float = ORPHAN_GRACE_SECONDS


@dataclass
class _Context:
    link: NodeLink
    channels: dict[str, ChannelAckState]
    # 本连接是否已完成 node.hello:之前的任何方法都拒绝,版本与伪造评估闸门不可绕过
    hello_done: bool = False
    # hello 应答发出后才下发的重放:(channel, after_seq);节点在拿到 hello 结果前不处理请求
    pending_resumes: list[tuple[str, int]] = field(default_factory=list)
    # hello 应答发出后才回收的无主会话通道,同理
    pending_reaps: list[str] = field(default_factory=list)
    # 重放中的通道先缓存退出帧,不能让 stdout 在最后几行交付前读到 EOF。
    replay_exits: dict[str, SessionExitParams | None] = field(default_factory=dict)
    background: set[asyncio.Task[None]] = field(default_factory=set)
    # 本连接上活跃的隧道流 -> 承载任务:tunnel.cancel 只能取消本连接自己的流
    tunnel_tasks: dict[str, asyncio.Task[None]] = field(default_factory=dict)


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
        cursors: StreamCursorBook | None = None,
        tunnel: TunnelService | None = None,
        packs: PackSyncService | None = None,
        hub: ExecHub | None = None,
    ) -> None:
        self._store = store
        self._hub = hub or ExecHub()
        self._registry = registry
        self._cursors = cursors or StreamCursorBook()
        self._config = config or SessionConfig()
        self._clock = clock
        self._monotonic = monotonic
        self._allow_doctor_fake = allow_doctor_fake
        self._tunnel = tunnel
        self._packs = packs
        self._handlers: dict[str, Handler] = {
            METHOD_NODE_HELLO: NodeSessionHandler._on_hello,
            "node.heartbeat": NodeSessionHandler._on_heartbeat,
            "session.output": NodeSessionHandler._on_session_output,
            METHOD_TUNNEL_CANCEL: NodeSessionHandler._on_tunnel_cancel,
            "session.exit": NodeSessionHandler._on_session_exit,
            "pty.output": NodeSessionHandler._on_pty_output,
            "pty.exit": NodeSessionHandler._on_pty_exit,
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
                # 先停 flusher 与重放再摘注册:断线后不得再向已关闭的连接发 ack/请求
                for task in (flusher, *ctx.background):
                    task.cancel()
                for task in (flusher, *ctx.background):
                    with contextlib.suppress(asyncio.CancelledError):
                        await task
                self._registry.unregister(link)
                if ctx.hello_done and not self._registry.is_online(link.node_id):
                    # 被新连接顶替时不算断线;真断线才起失联宽限
                    self._hub.link_lost(link.node_id, self._config.session_lost_grace)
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
            if (
                isinstance(message, Request)
                and message.method == METHOD_TUNNEL_REQUEST
                and self._tunnel is not None
            ):
                # 隧道请求会长时间占用(SSE/long-poll),必须脱离 RPC 循环,否则阻塞心跳与其他请求
                self._spawn(ctx, self._serve_tunnel(ctx, message))
                return True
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
        self._start_pending_resumes(ctx)
        self._start_pending_reaps(ctx)
        if message.method == METHOD_NODE_HELLO and self._packs is not None:
            # hello 应答已发出且连接已登记:下发要等节点应答,必须脱离 RPC 循环
            self._spawn(ctx, self._sync_packs(ctx))
        return True

    async def _sync_packs(self, ctx: _Context) -> None:
        assert self._packs is not None
        try:
            await self._packs.sync(ctx.link.node_id)
        except Exception:
            # 同步失败不能影响连接本身;下次 hello 会重试
            logger.exception("open-workd node %s pack sync failed", ctx.link.node_id)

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
            work_dirs=None if hello.work_dirs is None else [d.root for d in hello.work_dirs],
        )
        self._store.save_assessment(
            ctx.link.node_id,
            hello.assessment.checked_at,
            verdict.value,
            assessment_items_json(hello.assessment.items),
        )
        self._plan_resumes(ctx, hello)
        inventory = hello.session_inventory
        # 老节点没有进程清单:不能拿留存日志证明任务还活着。
        owned = set(inventory.running + inventory.pending_exit) if inventory else set()
        ctx.replay_exits = {
            channel: None if channel in owned else lost_session_exit(channel)
            for channel, _ in ctx.pending_resumes
        }
        self._hub.link_restored(ctx.link.node_id, owned.union(ctx.replay_exits))
        if inventory is not None:
            # 在跑、但本控制面没有任何对象在等它的通道 = 无主会话,留给应答发出后回收
            ctx.pending_reaps = [
                channel for channel in inventory.running
                if not self._hub.has_session(ctx.link.node_id, channel)
            ]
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
        if heartbeat.memory is not None:
            ctx.link.memory = NodeMemory(
                total_bytes=heartbeat.memory.total_bytes,
                available_bytes=heartbeat.memory.available_bytes,
                process_rss_bytes=heartbeat.memory.process_rss_bytes,
            )
        return {"ok": True}

    async def _on_session_output(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        output = _parse_params(SessionOutputParams, params)
        channel = self._channel_state(ctx, output.channel)
        if channel.accept(output.seq):
            self._cursors.record(ctx.link.node_id, output.channel, channel.contiguous)
            self._hub.session_output(ctx.link.node_id, output.channel, output.seq, output.data)
            now = self._monotonic()
            if channel.should_ack(now, self._config.ack_batch_size, self._config.ack_interval):
                ack = StreamAckParams(channel=output.channel, seq=channel.mark_acked(now))
                await ctx.link.send_text(
                    encode_notification("stream.ack", ack.model_dump(mode="json"))
                )
        return {}

    async def _on_session_exit(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        exit_frame = _parse_params(SessionExitParams, params)
        if exit_frame.channel in ctx.replay_exits:
            ctx.replay_exits[exit_frame.channel] = exit_frame
        else:
            self._hub.session_exit(ctx.link.node_id, exit_frame)
        return {}

    async def _on_pty_output(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        output = _parse_params(PtyOutputParams, params)
        try:
            data = base64.b64decode(output.data_base64, validate=True)
        except ValueError as exc:
            raise RpcFailure(ERROR_INVALID_PARAMS, "pty.output data_base64 is not base64") from exc
        self._hub.pty_output(ctx.link.node_id, output.pty_id, data)
        return {}

    async def _on_pty_exit(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        self._hub.pty_exit(ctx.link.node_id, _parse_params(PtyExitParams, params))
        return {}

    def _channel_state(self, ctx: _Context, channel: str) -> ChannelAckState:
        """本连接的通道状态从进程级游标续接:否则重连后连续前缀从 0 起,永远等不到 1..cursor。"""
        state = ctx.channels.get(channel)
        if state is None:
            cursor = self._cursors.get(ctx.link.node_id, channel) or 0
            state = ChannelAckState.resumed_from(cursor)
            ctx.channels[channel] = state
        return state

    def _plan_resumes(self, ctx: _Context, hello: NodeHelloParams) -> None:
        """按 hello 上报的通道决定重放起点:有游标从游标续,无游标(进程重启)从 0 重放。"""
        node_id = ctx.link.node_id
        for reported in hello.channels:
            cursor = self._cursors.get(node_id, reported.channel)
            if cursor is not None and cursor > reported.max_seq:
                # 节点流比控制面记得的还短(节点库被重建):旧游标会吞掉新 seq,作废后从 0 重放
                logger.warning(
                    "open-workd node %s channel %s cursor %s ahead of node max_seq %s, reset",
                    node_id, reported.channel, cursor, reported.max_seq,
                )
                self._cursors.forget(node_id, reported.channel)
                ctx.channels.pop(reported.channel, None)
                cursor = None
            after_seq = cursor or 0
            self._channel_state(ctx, reported.channel)
            if reported.max_seq > after_seq:
                ctx.pending_resumes.append((reported.channel, after_seq))

    async def _on_tunnel_cancel(self, ctx: _Context, params: dict[str, Any]) -> dict[str, Any]:
        cancel = _parse_params(TunnelCancelParams, params)
        task = ctx.tunnel_tasks.get(cancel.stream_id)
        if task is None:
            return {}  # 已结束或从未存在:幂等忽略
        task.cancel()
        # 等任务收尾:上游连接已关、并发名额已释放后才返回,调用方随后即可复用名额
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return {}

    @staticmethod
    def _spawn(ctx: _Context, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(coro)
        ctx.background.add(task)
        task.add_done_callback(ctx.background.discard)

    async def _serve_tunnel(self, ctx: _Context, request: Request) -> None:
        """应答 -> 逐块 tunnel.chunk -> tunnel.end;连接断开时本任务被取消,finally 关闭上游。"""
        assert self._tunnel is not None
        link = ctx.link
        try:
            params = TunnelRequestParams.model_validate(request.params)
        except ValidationError as exc:
            await self._send_quietly(
                link,
                encode_error(
                    request.id,
                    ERROR_INVALID_PARAMS,
                    f"invalid params: {exc.error_count()} error(s)",
                ),
            )
            return
        current = asyncio.current_task()
        # 重复 stream_id 的第二个请求会被 409 拒绝,不得顶掉仍在跑的那条的登记
        if current is not None and params.stream_id not in ctx.tunnel_tasks:
            ctx.tunnel_tasks[params.stream_id] = current
        try:
            await self._run_tunnel_stream(ctx, request, params)
        finally:
            if ctx.tunnel_tasks.get(params.stream_id) is current:
                del ctx.tunnel_tasks[params.stream_id]

    async def _run_tunnel_stream(
        self, ctx: _Context, request: Request, params: TunnelRequestParams
    ) -> None:
        assert self._tunnel is not None
        link = ctx.link
        try:
            stream = await self._tunnel.open(link.node_id, params)
        except Exception:
            # 兜底:任何未预期失败都要让节点尽快得到应答,而不是挂到超时
            logger.exception("open-workd node %s tunnel open failed", link.node_id)
            await self._send_quietly(
                link, encode_error(request.id, ERROR_INTERNAL, "tunnel internal error")
            )
            return
        try:
            result = TunnelRequestResult(status=stream.status, headers=stream.headers)
            await link.send_text(encode_success(request.id, result.model_dump(mode="json")))
            seq = 0
            error: str | None = None
            try:
                async for data in stream.chunks:
                    chunk = TunnelChunkParams(
                        stream_id=params.stream_id,
                        seq=seq,
                        data_base64=base64.b64encode(data).decode(),
                    )
                    await link.send_text(
                        encode_notification(METHOD_TUNNEL_CHUNK, chunk.model_dump(mode="json"))
                    )
                    seq += 1
            except TunnelUpstreamError:
                error = TUNNEL_UPSTREAM_ERROR
            end = TunnelEndParams(stream_id=params.stream_id, error=error)
            end_params = end.model_dump(mode="json", exclude_none=True)
            await link.send_text(encode_notification(METHOD_TUNNEL_END, end_params))
        except ConnectionClosed:
            logger.debug("open-workd node %s tunnel dropped: connection closed", link.node_id)
        finally:
            await stream.close()

    @staticmethod
    async def _send_quietly(link: NodeLink, text: str) -> None:
        try:
            await link.send_text(text)
        except ConnectionClosed:
            logger.debug("open-workd node %s reply dropped: connection closed", link.node_id)

    def _start_pending_resumes(self, ctx: _Context) -> None:
        # 必须在独立任务里等应答:应答由本连接的 RPC 循环分发,在循环里 await 会死锁
        while ctx.pending_resumes:
            channel, after_seq = ctx.pending_resumes.pop(0)
            task = asyncio.create_task(self._resume(ctx, channel, after_seq))
            ctx.background.add(task)
            task.add_done_callback(ctx.background.discard)

    async def _resume(self, ctx: _Context, channel: str, after_seq: int) -> None:
        node_id = ctx.link.node_id
        params = StreamResumeParams(channel=channel, after_seq=after_seq)
        try:
            raw = await self._registry.request(
                node_id,
                METHOD_STREAM_RESUME,
                params.model_dump(mode="json"),
                self._config.resume_timeout,
            )
            replayed = StreamResumeResult.model_validate(raw).replayed
        except (OpenWorkdError, ValidationError) as exc:
            # 不重试:下次重连的 hello 会按同一游标再发起;数据仍在节点盘上,不会丢
            logger.warning(
                "open-workd node %s stream.resume channel=%s after_seq=%s failed: %s",
                node_id, channel, after_seq, type(exc).__name__,
            )
            # 不把缺少输出的回合报为成功。
            ctx.replay_exits[channel] = lost_session_exit(channel)
        else:
            logger.info(
                "open-workd node %s stream.resume channel=%s after_seq=%s replayed=%s",
                node_id, channel, after_seq, replayed,
            )
        exit_frame = ctx.replay_exits.pop(channel, None)
        if exit_frame is not None and self._registry.get(node_id) is ctx.link:
            self._hub.session_exit(node_id, exit_frame)

    def _start_pending_reaps(self, ctx: _Context) -> None:
        while ctx.pending_reaps:
            self._spawn(ctx, self.reap_unowned(ctx.link.node_id, ctx.pending_reaps.pop(0)))

    async def reap_unowned(self, node_id: int, channel: str) -> None:
        """回收节点上的无主会话:控制面重启、启动请求超时、断线期间被关闭,都会在节点上
        留下没人等的进程——没人再读它的输出,它还会和重发的任务改同一份工作目录。

        先礼后兵,与节点自身关停同一套:SIGTERM 宽限后 SIGKILL(节点把信号打到进程组)。
        中途链路又断就停:下一次 hello 会按同一份清单再回收。
        """
        logger.warning("open-workd node %s reaping unowned session channel=%s", node_id, channel)
        if not await self._signal_session(node_id, channel, ORPHAN_TERM_SIGNAL):
            return
        await asyncio.sleep(self._config.orphan_grace)
        await self._signal_session(node_id, channel, ORPHAN_KILL_SIGNAL)

    async def _signal_session(self, node_id: int, channel: str, name: str) -> bool:
        try:
            await self._registry.request(
                node_id,
                METHOD_SESSION_SIGNAL,
                {"channel": channel, "signal": name},
                SIGNAL_TIMEOUT_SECONDS,
            )
        except (OpenWorkdError, TimeoutError) as exc:
            logger.warning(
                "open-workd node %s session.signal %s channel=%s not delivered: %s",
                node_id, name, channel, type(exc).__name__,
            )
            return False
        return True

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
