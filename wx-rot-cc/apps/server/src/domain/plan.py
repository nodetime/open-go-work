"""领域对象:待审批方案(Plan 模式,先请示后动手)。

/plan 任务 → 出方案存 pending → 用户回「批准」resume 同一会话执行;
状态机 pending → approved / cancelled,超过 24 小时惰性置 expired。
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
    status: str  # pending / approved / cancelled / expired
    created_at: str = ""
