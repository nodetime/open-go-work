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
    # P1 失败闸门(S2)的会话级状态标记:error 终态后排队消息暂停自动喂入
    # (queue_paused 落在结算轮)、resume 端点恢复(queue_resumed 落在最近轮)。
    # 只作状态依据(黄条/已并入),不进步骤条渲染。
    "queue_paused", "queue_resumed",
    # 每轮更改(参照 Orca):CC 工具结果自带的补丁(封顶、脱敏),按 ref 配对出文件增删行数;
    # 只作数据源,不进步骤条渲染
    "edit_patch",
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
    # P0 uuid 对账:prompt 行存调用方生成的消息 uuid(随 stdin 顶层进 CC),
    # result 行存 CC 回显的 user_message_uuids(JSON 数组字符串,按吸收顺序)。
    # 两列均可空:旧数据/无对账场景(None)语义不变。
    msg_uuid: str | None = None
    absorbed_uuids: str | None = None
    outbound_id: int | None = None
    id: int | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        assert self.kind in TURN_KINDS, f"未知事件类型: {self.kind}"
