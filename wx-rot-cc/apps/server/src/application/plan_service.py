"""用例:Web 版 /plan——同步出方案 → 按钮审批(HTTP)→ 异步执行 + 轮询终态。

与微信版(process_message)共享 PlanStore 与 runner,但解耦回复通道:
执行结果落 plan_request.result(Web 轮询取),不经过 iLink。批准即后台
create_task,resume 出方案的同一 CC 会话并切 acceptEdits 可写执行。
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from application.ports import ClaudeRunner, PlanStore
from domain.plan import PlanRequest

if TYPE_CHECKING:
    from collections.abc import Sequence

EXECUTE_PROMPT = (
    "计划已获用户批准,请按刚才的计划立即开始执行,完成后汇报改动与验证结果。"
)


class PlanService:
    """create 同步出方案;approve 异步执行(RUF006 持任务引用防 GC)。"""

    def __init__(self, *, claude: ClaudeRunner, plans: PlanStore) -> None:
        self._claude = claude
        self._plans = plans
        self._tasks: set[asyncio.Task[None]] = set()

    async def create(
        self,
        *,
        sender: str,
        prompt: str,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        direct_model: str | None = None,
        session_id: str | None = None,
        recorder=None,
    ) -> PlanRequest:
        result = await self._claude.run(
            prompt, session_id=session_id, packs=tuple(packs), cwd=cwd,
            model=model, direct_model=direct_model, permission_mode="plan",
            recorder=recorder,
        )
        pid = self._plans.create_pending(sender, result.text, result.session_id, cwd)
        plan = self._plans.get(pid)
        assert plan is not None  # 刚创建,必在
        return plan

    def approve(self, plan_id: int) -> PlanRequest | None:
        """pending → running 并后台执行;非 pending/不存在返回 None(路由转 409/404)。"""
        plan = self._plans.get(plan_id)
        if plan is None or plan.status != "pending":
            return None
        self._plans.update_status(plan_id, "running")
        t = asyncio.create_task(self._execute(plan))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        running = self._plans.get(plan_id)
        assert running is not None
        return running

    def cancel(self, plan_id: int) -> PlanRequest | None:
        """仅 pending 可取消;running/不存在返回 None(路由转 409/404)。"""
        plan = self._plans.get(plan_id)
        if plan is None or plan.status != "pending":
            return None
        self._plans.update_status(plan_id, "cancelled")
        cancelled = self._plans.get(plan_id)
        assert cancelled is not None
        return cancelled

    def get(self, plan_id: int) -> PlanRequest | None:
        return self._plans.get(plan_id)

    async def _execute(self, plan: PlanRequest) -> None:
        try:
            result = await self._claude.run(
                EXECUTE_PROMPT, session_id=plan.session_id,
                packs=(), cwd=plan.cwd, permission_mode="acceptEdits",
            )
            self._plans.update_status(plan.id, "done", result.text)
        except Exception as e:
            self._plans.update_status(plan.id, "failed", f"{type(e).__name__}: {e}")
