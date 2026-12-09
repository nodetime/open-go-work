"""session.output 去重与 ack 节奏(本分支只收不存:持久化在后续分支)。

ChannelAckState 是单条连接内的状态;StreamCursorBook 是进程级游标,跨重连存活,
新连接据它续上连续前缀与重放起点。
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ChannelAckState:
    """单通道:按 seq 去重,维护已收最大连续 seq。

    ack 的 seq 必须是连续前缀,否则节点会据此裁掉尚未被控制面收到的段。
    """

    contiguous: int = 0
    received_total: int = 0
    unacked_count: int = 0
    acked: int = 0
    last_ack_at: float | None = None
    _ahead: set[int] = field(default_factory=set)

    @classmethod
    def resumed_from(cls, cursor: int) -> ChannelAckState:
        """从进程级游标续接。

        acked 故意留 0:上一条连接可能已收到 cursor 但没来得及 ack 就断了,
        新连接要把 cursor 重新确认一次,否则节点游标停在旧值、已结束通道永远无法清理。
        节点端 ack 取 MAX,重复确认无害。
        """
        return cls(contiguous=cursor)

    def accept(self, seq: int) -> bool:
        """返回是否为新数据;重复(含重发)返回 False 且不计数。"""
        if seq <= self.contiguous or seq in self._ahead:
            return False
        self._ahead.add(seq)
        while self.contiguous + 1 in self._ahead:
            self.contiguous += 1
            self._ahead.discard(self.contiguous)
        self.received_total += 1
        self.unacked_count += 1
        return True

    def should_ack(self, now: float, batch: int, interval: float) -> bool:
        if self.contiguous == 0:
            return False
        if self.last_ack_at is None:
            # 首条到达时起算间隔,避免通道一开始就为 1 条数据发 ack
            self.last_ack_at = now
        return self.unacked_count >= batch or now - self.last_ack_at > interval

    def has_pending_ack(self) -> bool:
        return self.contiguous > self.acked

    def mark_acked(self, now: float) -> int:
        self.unacked_count = 0
        self.last_ack_at = now
        self.acked = self.contiguous
        return self.contiguous


class StreamCursorBook:
    """进程级(内存)游标:node_id + channel -> 控制面已收到的最大连续 seq。

    只在同一服务进程内跨重连存活;进程重启后为空,由 node.hello 上报的通道触发从 0 重放。
    """

    def __init__(self) -> None:
        self._cursors: dict[tuple[int, str], int] = {}

    def get(self, node_id: int, channel: str) -> int | None:
        return self._cursors.get((node_id, channel))

    def record(self, node_id: int, channel: str, contiguous: int) -> None:
        key = (node_id, channel)
        self._cursors[key] = max(self._cursors.get(key, 0), contiguous)

    def forget(self, node_id: int, channel: str) -> None:
        self._cursors.pop((node_id, channel), None)
