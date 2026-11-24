"""领域对象:待审批方案(Plan 模式,先请示后动手)。

/plan 任务 → 出方案存 pending → 批准后 resume 同一会话执行;微信版回数字
菜单,Web 版走按钮 + 轮询。状态机:pending → cancelled / expired / superseded;
批准 → running → done / failed(Web 版执行结果落 result,微信版走回复不落)。
超过 24 小时惰性置 expired。
"""
from __future__ import annotations

from dataclasses import dataclass

__all__ = ["PlanRequest"]


@dataclass(frozen=True, slots=True)
class PlanRequest:
    """一条待审批的执行方案。"""

    id: int
    sender: str
    plan_text: str
    session_id: str | None  # plan 会话 id,批准后 --resume 接续执行
    cwd: str | None  # 出方案时的工作区,执行轮沿用
    status: str  # pending / running / done / failed / cancelled / expired / superseded
    result: str = ""  # 执行结果文本(done/failed 时有值;微信版不用)
    created_at: str = ""
