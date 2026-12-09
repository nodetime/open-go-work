"""session.output 去重与 ack 节奏(本分支只收不存:持久化在后续分支)。"""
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
