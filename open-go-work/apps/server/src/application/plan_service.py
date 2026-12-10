"""用例:Web 版 /plan——同步出方案 → 按钮审批(HTTP)→ 异步执行 + 轮询终态。

与微信版(process_message)共享 PlanStore 与 runner,但解耦回复通道:
执行结果落 plan_request.result(Web 轮询取),不经过 iLink。批准即后台
create_task,resume 出方案的同一 CC 会话并切 bypassPermissions 全放行执行。

热审批(create_hot,specs/2026-10-12-hot-approval-design):plan 段直接
挂审批桥——ExitPlanMode 递到 Web 审批卡,批准后同进程续跑(零 resume);
桥内未批(超时/拒绝)自动降级为两段式 pending,approve 按钮老路接住。
"""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from application.ports import ClaudeRunner, PlanStore, ProjectStore
from application.session_issuer import issue_session_id
from domain.execution import placement_kwargs
from domain.model_router import session_model_alias
from domain.plan import PlanRequest
from domain.project import Project

if TYPE_CHECKING:
    from collections.abc import Sequence

EXECUTE_PROMPT = (
    "计划已获用户批准,请按刚才的计划立即开始执行,完成后汇报改动与验证结果。"
)
# glm 在 plan 模式默认走内置计划文件不主动调 ExitPlanMode(2026-10-12 spike
# 实证),热路径必须显式引导,否则桥收不到审批请求
HOT_TAIL = (
    "\n\n(工作方式:先只读调研并制定计划;计划写好后调用 ExitPlanMode 工具"
    "提交计划等待批准——批准通过后立即按计划执行并汇报结果,不要等待口头确认。)"
)


def plan_owner(projects: ProjectStore, cwd: str | None) -> Project | None:
    """方案的归属项目:plan_request 只存了出方案时的工作区,按 cwd 反查(唯一命中才认)。

    批准执行要在同一台机器上 --resume 同一会话,归属机器从这里来;
    多个项目同 cwd(理论上不该有)时不猜,返回 None 由调用方按服务器处理。
    """
    if not cwd:
        return None
    owners = [p for p in projects.list_all() if p.cwd == cwd]
    return owners[0] if len(owners) == 1 else None


class PlanService:
    """create 同步出方案;approve/create_hot 异步执行(RUF006 持任务引用防 GC)。"""

    def __init__(self, *, claude: ClaudeRunner, plans: PlanStore,
                 approvals=None, transcript_exists=None,
                 models=None, env_default_model: str = "") -> None:
        self._claude = claude
        self._plans = plans
        self._approvals = approvals
        self._transcript_exists = transcript_exists  # ADR-007 派 id 防撞预检
        self._models = models  # 执行轮模型解析(ADR-014 D1:显式别名,不裸跑)
        self._env_default_model = env_default_model
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def hot_ok(self) -> bool:
        """热审批可用:桥已接线 + runner 挂得动(approval 参数)。"""
        return (self._approvals is not None
                and bool(getattr(self._claude, "supports_approval", False)))

    async def create(
        self,
        *,
        sender: str,
        prompt: str,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        session_id: str | None = None,
        recorder=None,
        node_id: int | None = None,
    ) -> PlanRequest:
        result = await self._claude.run(
            prompt, session_id=session_id, packs=tuple(packs), cwd=cwd,
            model=model, permission_mode="plan",
            recorder=recorder, **placement_kwargs(node_id),
        )
        pid = self._plans.create_pending(sender, result.text, result.session_id, cwd)
        plan = self._plans.get(pid)
        assert plan is not None  # 刚创建,必在
        return plan

    async def create_hot(
        self,
        *,
        sender: str,
        prompt: str,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        recorder=None,
        node_id: int | None = None,
    ) -> PlanRequest:
        """热审批:独立新会话 + 后台跑,前端轮询终态。

        CC 2.1.296 实测:permission mode 粘滞在会话上——default 老会话
        --resume 时 --permission-mode plan 不生效(ExitPlanMode 不注入,
        桥收不到审批请求)。热路径必须新开会话(plan 模式创建);也因此
        不回写聊天会话锚点(chat 轮 resume 到 plan 会话会被粘滞成只读),
        热任务自成一线,会话锚点只记在 plan_request 上供降级 resume。
        """
        assert self._approvals is not None  # hot_ok 已在路由层把关
        # ADR-007:热审批独立线同样平台派 id(预检防撞,败退 CC 自产)
        new_sid = None
        if (self._transcript_exists is not None
                and getattr(self._claude, "supports_session_id", False)):
            new_sid = issue_session_id(cwd or "", self._transcript_exists)
        pid = self._plans.create_pending(sender, "", new_sid, cwd)
        self._plans.update_status(pid, "running")
        t = asyncio.create_task(self._run_hot(
            pid, prompt, packs=tuple(packs), cwd=cwd, model=model,
            recorder=recorder,
            new_session_id=new_sid, node_id=node_id))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)
        plan = self._plans.get(pid)
        assert plan is not None
        return plan

    async def _run_hot(self, pid: int, prompt: str, *, packs, cwd, model,
                       recorder,
                       new_session_id: str | None = None,
                       node_id: int | None = None) -> None:
        try:
            result = await self._claude.run(
                prompt + HOT_TAIL, session_id=None, packs=packs, cwd=cwd,
                model=model, permission_mode="plan",
                recorder=recorder, approval=True,
                new_session_id=new_session_id, **placement_kwargs(node_id),
            )
        except Exception as e:
            self._plans.update_status(pid, "failed", f"{type(e).__name__}: {e}")
            return
        if result.session_id:
            self._plans.update_session(pid, result.session_id)  # 降级 resume 兜底锚点
        verdict = self._approvals.last_verdict(
            "ExitPlanMode", session_id=result.session_id) or {}
        if verdict.get("behavior") == "allow":
            self._plans.update_status(pid, "done", result.text)
        else:
            # 桥内未批(超时/拒绝):文本收尾即方案,降级两段式待批
            self._plans.update_text(pid, result.text)
            self._plans.update_status(pid, "pending")

    def approve(self, plan_id: int, *, node_id: int | None = None) -> PlanRequest | None:
        """pending → running 并后台执行;非 pending/不存在返回 None(路由转 409/404)。

        node_id:方案归属机器(调用方经 plan_owner 解析并已过可用性闸门)。
        """
        plan = self._plans.get(plan_id)
        if plan is None or plan.status != "pending":
            return None
        self._plans.update_status(plan_id, "running")
        t = asyncio.create_task(self._execute(plan, node_id))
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

    async def _execute(self, plan: PlanRequest, node_id: int | None = None) -> None:
        # 执行轮模型:目录默认(plan_request 无别名列,二期 D5 再随会话;
        # ADR-014 D1:显式别名,漏给 runner 就是裸跑风险)
        model = session_model_alias(
            self._models.list_all() if self._models else [],
            session_alias=None,
            env_default=self._env_default_model,
        )
        try:
            result = await self._claude.run(
                EXECUTE_PROMPT, session_id=plan.session_id,
                packs=(), cwd=plan.cwd, model=model,
                permission_mode="bypassPermissions",
                approval=True,  # 执行轮同样常驻审批桥:交互类可递卡(与微信执行轮同语义)
                **placement_kwargs(node_id),
            )
            self._plans.update_status(plan.id, "done", result.text)
        except Exception as e:
            self._plans.update_status(plan.id, "failed", f"{type(e).__name__}: {e}")
