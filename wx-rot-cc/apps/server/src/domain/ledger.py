"""领域值对象:消息流水记录(入站/出站)。纯 Python。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class MessageRecord:
    """一条消息流水的投影:方向、发送者、全文、终态、与入站的关联。"""

    direction: str  # "in" | "out"
    sender: str
    text: str
    status: str  # "replied" | "failed"
    sender_name: str = ""  # 发送者备注名(in 记录来自通讯录,out 跟随触发消息)
    duration_sec: float = 0.0
    detail: str = ""
    in_reply_to: int | None = None  # out 记录指向触发它的 in 记录 id
    record_id: int | None = None  # 仓储填充
    created_at: datetime | None = None  # 仓储填充

    def __post_init__(self) -> None:
        assert self.direction in ("in", "out"), f"未知方向: {self.direction}"
