"""领域值对象:一轮工作的事件流条目(ADR-001)。

一轮 = 一次 user 触发到最终回复之间的全部动作:text/thinking/tool_use/
tool_result 逐条落账,result 是终态全文,error 是失败留痕(断头轮可追因);
seq 由仓储原子分配(单写者),turn_no 一次 run 一个。
outbound_id 是回执闭环的外键——写入时刻由 runner 上下文回填,零推断。
prompt 只说明消息已收到(排队中);start 是轮真正交给 CC 开始执行的时刻
(池路径写 stdin 成功后、one-shot 进程登记后)——二者之间就是排队。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

TURN_KINDS = (
    "prompt", "start", "text", "thinking", "tool_use", "tool_result", "result", "error", "rewind",
)


@dataclass(frozen=True, slots=True)
class TurnEvent:
    """事件流条目:kind/tool/text 是热字段(渲染不碰 JSON),payload 全量保真。"""

    session_id: int
    turn_no: int
    seq: int
    kind: str  # TURN_KINDS
    tool: str = ""  # 工具名(tool_use 时)
    text: str = ""  # 显示正文(摘要/截断)
    payload: str = ""  # 原始事件 JSON
    outbound_id: int | None = None
    id: int | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        assert self.kind in TURN_KINDS, f"未知事件类型: {self.kind}"
