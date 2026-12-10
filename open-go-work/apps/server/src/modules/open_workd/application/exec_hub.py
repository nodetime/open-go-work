"""远端执行的入站分发:节点上送的 session.output / session.exit / pty.output / pty.exit
按 (node_id, channel|pty_id) 交给等待中的控制面对象(RemoteProcess / RemotePtyTerminal)。

session.output 由会话层先去重(ChannelAckState)再交到这里;这里再按 seq 排序交付:
重连后重放与新帧可能交错,stream-json 行乱序会让解析错位。无人订阅的帧直接丢弃
(控制面重启后旧通道的重放:进程对象已不在,数据仍已被 ack,与此前「只收不存」一致)。
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Final, Protocol

from modules.open_workd.domain.protocol import PtyExitParams, SessionExitParams

logger = logging.getLogger(__name__)

# 合成退出:session.exit 丢失(断线恰在发送时)或节点失联/吊销时,让 wait() 有终点
LOST_STDERR_TAIL: Final = "remote session lost"
# 节点 PTY 随连接断开即关闭(节点侧行为):控制面对浏览器报的退出码
PTY_LINK_LOST_CODE: Final = -1


def lost_session_exit(channel: str) -> SessionExitParams:
    return SessionExitParams.model_validate({
        "channel": channel, "code": None, "signal": None, "stderr_tail": LOST_STDERR_TAIL,
    })


class SessionSink(Protocol):
    def on_output(self, data: str) -> None: ...

    def on_exit(self, exit_params: SessionExitParams) -> None: ...


class PtySink(Protocol):
    def on_output(self, data: bytes) -> None: ...

    def on_exit(self, code: int) -> None: ...


@dataclass
class _OrderedChannel:
    sink: SessionSink
    next_seq: int = 1
    ahead: dict[int, str] = field(default_factory=dict)

    def push(self, seq: int, data: str) -> None:
        if seq < self.next_seq:
            return
        self.ahead[seq] = data
        while self.next_seq in self.ahead:
            self.sink.on_output(self.ahead.pop(self.next_seq))
            self.next_seq += 1


class ExecHub:
    def __init__(self) -> None:
        self._sessions: dict[tuple[int, str], _OrderedChannel] = {}
        self._ptys: dict[tuple[int, str], PtySink] = {}
        self._lost_timers: dict[int, asyncio.TimerHandle] = {}

    # ---------------------------------------------------------------- 连接生命周期
    def link_lost(self, node_id: int, grace_seconds: float) -> None:
        """连接断开:节点已关掉它的 PTY,立刻对浏览器报退出;CC 会话按 D18 等重连,
        宽限期(失联判定)内没回来就按丢失收尾,不让 wait() 永远挂着。"""
        for key in [k for k in self._ptys if k[0] == node_id]:
            self._ptys.pop(key).on_exit(PTY_LINK_LOST_CODE)
        self._cancel_timer(node_id)
        loop = asyncio.get_running_loop()
        self._lost_timers[node_id] = loop.call_later(grace_seconds, self.fail_node, node_id)

    def link_restored(self, node_id: int, reported_channels: Iterable[str]) -> None:
        """node.hello 后对账:节点不再报告的通道 = 进程已没了且退出通知丢了,合成退出。"""
        self._cancel_timer(node_id)
        alive = set(reported_channels)
        for key in [k for k in self._sessions if k[0] == node_id and k[1] not in alive]:
            self._lose(key)

    def fail_node(self, node_id: int) -> None:
        """节点失联超时或被吊销:该节点上所有在等的会话与终端一律收尾。"""
        self._cancel_timer(node_id)
        for key in [k for k in self._sessions if k[0] == node_id]:
            self._lose(key)
        for key in [k for k in self._ptys if k[0] == node_id]:
            self._ptys.pop(key).on_exit(PTY_LINK_LOST_CODE)

    def _lose(self, key: tuple[int, str]) -> None:
        subscription = self._sessions.pop(key)
        logger.warning("open-workd node %s channel %s lost without session.exit", *key)
        subscription.sink.on_exit(lost_session_exit(key[1]))

    def _cancel_timer(self, node_id: int) -> None:
        timer = self._lost_timers.pop(node_id, None)
        if timer is not None:
            timer.cancel()

    # ---------------------------------------------------------------- 会话
    def subscribe_session(self, node_id: int, channel: str, sink: SessionSink) -> None:
        self._sessions[(node_id, channel)] = _OrderedChannel(sink)

    def unsubscribe_session(self, node_id: int, channel: str) -> None:
        self._sessions.pop((node_id, channel), None)

    def has_session(self, node_id: int, channel: str) -> bool:
        """本控制面是否还有对象在等这条通道:没有的就是节点上的无主会话。"""
        return (node_id, channel) in self._sessions

    def session_output(self, node_id: int, channel: str, seq: int, data: str) -> None:
        subscription = self._sessions.get((node_id, channel))
        if subscription is not None:
            subscription.push(seq, data)

    def session_exit(self, node_id: int, exit_params: SessionExitParams) -> None:
        subscription = self._sessions.pop((node_id, exit_params.channel), None)
        if subscription is None:
            logger.debug(
                "open-workd node %s session.exit for unknown channel %s",
                node_id, exit_params.channel,
            )
            return
        subscription.sink.on_exit(exit_params)

    # ---------------------------------------------------------------- 终端
    def subscribe_pty(self, node_id: int, pty_id: str, sink: PtySink) -> None:
        self._ptys[(node_id, pty_id)] = sink

    def unsubscribe_pty(self, node_id: int, pty_id: str) -> None:
        self._ptys.pop((node_id, pty_id), None)

    def pty_output(self, node_id: int, pty_id: str, data: bytes) -> None:
        sink = self._ptys.get((node_id, pty_id))
        if sink is not None:
            sink.on_output(data)

    def pty_exit(self, node_id: int, exit_params: PtyExitParams) -> None:
        sink = self._ptys.pop((node_id, exit_params.pty_id), None)
        if sink is not None:
            sink.on_exit(exit_params.code)
