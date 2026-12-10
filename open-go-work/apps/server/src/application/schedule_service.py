"""定时任务用例:CRUD 即时生效(库为真源,APScheduler 跟随装卸)。

执行语义:到点任务 = 给数字员工的一条指令,走 ClaudeRunner(可挂技能包);
超长任务靠 runner 自身 4h 兜底,这里再叠调度侧 10 分钟硬帽——定时任务
不该无限占用,超帽标 failed 并推微信告警。
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from application.ports import (
    ClaudeRunner,
    ProjectStore,
    ScheduleRunner,
    ScheduleStore,
    ScriptRunner,
)
from domain.execution import placement_kwargs
from domain.model_router import session_model_alias
from domain.project import Project
from domain.schedule import CronJob, CronRun, describe_cron, validate_cron, validate_job_kind

logger = logging.getLogger(__name__)
HARD_CAP_SEC = 600  # 调度侧硬帽;早报类任务 2 分钟内完事


class ScheduleAlerter(Protocol):
    async def alert(self, text: str) -> None: ...


# 归属机器可用性闸门:不可用抛 MachineUnavailable(组装根注入,服务器项目恒放行)
MachineGate = Callable[[Project], None]


class ScheduleService:
    def __init__(
        self,
        store: ScheduleStore,
        runner: ScheduleRunner,
        *,
        claude: ClaudeRunner,
        alerter: ScheduleAlerter | None = None,
        scripts: ScriptRunner | None = None,
        models=None,
        env_default_model: str = "",
        projects: ProjectStore | None = None,
        machine_gate: MachineGate | None = None,
    ) -> None:
        self._store = store
        self._projects = projects  # 任务归属项目 -> 工作区与归属机器
        self._machine_gate = machine_gate
        self._runner = runner
        self._claude = claude
        self._alerter = alerter
        self._scripts = scripts
        self._models = models  # 任务轮模型解析(ADR-014 D1:显式别名)
        self._env_default_model = env_default_model
        self._bg: list[asyncio.Task] = []  # 手动触发的后台任务(强引用防 GC)
        runner.bind(self._fire)

    # ---- 生命周期 ----
    def start(self) -> None:
        self._runner.start()  # 调度器先起:add_job 在 STOPPED 态只挂 pending,拿不到 next_run_time
        for job in self._store.list_jobs():
            assert job.id is not None  # 库行必有主键
            nxt = self._runner.install(job)
            self._store.mark_next_run(job.id, nxt)

    def shutdown(self) -> None:
        for t in self._bg:
            t.cancel()
        self._runner.shutdown()

    # ---- CRUD(变更即时反映到调度器) ----
    def list_jobs(self) -> list[dict]:
        return [self._job_view(j) for j in self._store.list_jobs()]

    def create(
        self,
        name: str,
        cron: str,
        prompt: str,
        packs: list[str] | None = None,
        kind: str = "prompt",
        project_id: int | None = None,
    ) -> dict:
        ok, err = validate_cron(cron)
        if not ok:
            raise ValueError(err)
        ok, err = validate_job_kind(kind)
        if not ok:
            raise ValueError(err)
        if kind == "script":
            if self._scripts is None:
                raise ValueError("未装配脚本执行器,无法登记脚本任务")
            self._scripts.resolve(prompt)  # 登记期即校验:脚本必须存在且受控
        self._check_project(project_id)
        job = self._store.create_job(
            name=name, cron=cron, prompt=prompt, packs=tuple(packs or ()), kind=kind,
            **_project_kwargs(project_id),
        )
        assert job.id is not None  # 建库行即有主键
        nxt = self._runner.install(job)
        self._store.mark_next_run(job.id, nxt)
        return self._job_view(self._store.get_job(job.id or 0) or job)

    def get(self, job_id: int) -> dict | None:
        job = self._store.get_job(job_id)
        return self._job_view(job) if job else None

    def update(
        self,
        job_id: int,
        name: str,
        cron: str,
        prompt: str,
        packs: list[str] | None = None,
        kind: str = "prompt",
        project_id: int | None = None,
    ) -> dict | None:
        """编辑任务(prompt 二次修改等):校验同 create,改完重装调度器,
        下次运行即时按新 cron 刷新。不存在返回 None(404 语义)。"""
        ok, err = validate_cron(cron)
        if not ok:
            raise ValueError(err)
        ok, err = validate_job_kind(kind)
        if not ok:
            raise ValueError(err)
        if kind == "script":
            if self._scripts is None:
                raise ValueError("未装配脚本执行器,无法登记脚本任务")
            self._scripts.resolve(prompt)  # 编辑期同样校验:脚本必须存在且受控
        self._check_project(project_id)
        job = self._store.update_job(
            job_id, name=name, cron=cron, prompt=prompt, packs=tuple(packs or ()), kind=kind,
            **_project_kwargs(project_id),
        )
        if job is None:
            return None
        nxt = self._runner.install(job)
        self._store.mark_next_run(job_id, nxt)
        return self._job_view(self._store.get_job(job_id) or job)

    def set_enabled(self, job_id: int, enabled: bool) -> dict | None:
        job = self._store.set_enabled(job_id, enabled)
        if job is None:
            return None
        nxt = self._runner.install(job)
        self._store.mark_next_run(job_id, nxt)
        return self._job_view(self._store.get_job(job_id) or job)

    def delete(self, job_id: int) -> bool:
        if not self._store.delete_job(job_id):
            return False
        self._runner.remove(job_id)
        return True

    def runs(self, job_id: int, limit: int = 10) -> list[CronRun]:
        return self._store.runs_of(job_id, limit)

    def trigger(self, job_id: int) -> bool:
        """手动触发一次(不等完成):与到点同链路,历史照落。"""
        if self._store.get_job(job_id) is None:
            return False
        self._bg.append(asyncio.create_task(self._fire(job_id)))  # 存引用防 GC,也便于收尾
        return True

    # ---- 执行 ----
    async def _fire(self, job_id: int) -> None:
        job = self._store.get_job(job_id)
        if job is None or not job.enabled:
            return
        run_id = self._store.start_run(job_id)
        logger.info("定时任务触发 job=%s(%s kind=%s)", job.name, job.cron, job.kind)
        try:
            if job.kind == "script":
                if self._scripts is None:
                    raise ValueError("未装配脚本执行器,无法运行脚本任务")
                text = await asyncio.wait_for(
                    self._scripts.run(job.prompt), timeout=HARD_CAP_SEC
                )
            else:
                # 无人值守派发:权限提示无处弹,显式全放行(009e5ac 同语义,
                # 权限收口靠任务脚本与提示词约束)。回归教训:此道漏了热修,
                # 11-12~14 三天早报全卡死在全局 auto 模式检查器缺席上。
                # 模型:任务无会话上下文,按目录默认/全局默认解析(ADR-014 D1)
                model = session_model_alias(
                    self._models.list_all() if self._models else [],
                    session_alias=None,
                    env_default=self._env_default_model,
                )
                # 归属项目:复用对话链路的工作区与归属机器(17.4「定时任务复用对话链路」);
                # 无归属 = 全局默认工作区(原行为)
                placement: dict = {}
                project = self._project_of(job)
                if project is not None:
                    if self._machine_gate is not None:
                        self._machine_gate(project)
                    placement = {"cwd": project.cwd, **placement_kwargs(project.node_id)}
                result = await asyncio.wait_for(
                    self._claude.run(
                        job.prompt, packs=job.packs, model=model,
                        permission_mode="bypassPermissions", **placement),
                    timeout=HARD_CAP_SEC,
                )
                text = getattr(result, "text", "") or ""
            self._store.finish_run(run_id, status="ok", output=text)
        except TimeoutError:
            self._store.finish_run(run_id, status="failed", error=f"超过 {HARD_CAP_SEC}s 硬帽")
            cap = HARD_CAP_SEC // 60
            await self._notify(f"⏰ 定时任务「{job.name}」超时({cap} 分钟帽),已标记失败")
        except Exception as e:
            self._store.finish_run(run_id, status="failed", error=str(e)[:400])
            await self._notify(f"⚠️ 定时任务「{job.name}」执行失败:{str(e)[:160]}")
        finally:
            # last_run/next_run 都以 UTC aware 落库(_iso 内统一转北京展示),
            # next 从调度器重取:不刷新会停在装任务时刻的过期值。
            self._store.mark_last_run(job_id, datetime.now(UTC))
            self._store.mark_next_run(job_id, self._runner.next_run_of(job_id))

    def _check_project(self, project_id: int | None) -> None:
        if project_id is None:
            return
        if self._projects is None or self._projects.get(project_id) is None:
            raise ValueError(f"项目 {project_id} 不存在")

    def _project_of(self, job: CronJob) -> Project | None:
        if job.project_id is None or self._projects is None:
            return None
        project = self._projects.get(job.project_id)
        if project is None:
            raise ValueError(f"任务归属的项目 {job.project_id} 已不存在")
        return project

    # ---- 视图 ----
    def _job_view(self, j: CronJob) -> dict:
        return {
            "id": j.id, "name": j.name, "cron": j.cron, "cron_hint": describe_cron(j.cron),
            "prompt": j.prompt, "packs": list(j.packs), "kind": j.kind, "enabled": j.enabled,
            "last_run_at": j.last_run_at, "next_run_at": j.next_run_at,
            "project_id": j.project_id,
        }

    async def _notify(self, text: str) -> None:
        if self._alerter is None:
            return
        try:
            await self._alerter.alert(text)
        except Exception:
            logger.warning("定时任务告警推送失败", exc_info=True)


def _now_local():
    """已废弃:保留占位防止误用;时间统一 datetime.now(UTC) 由 _iso 转北京展示。"""
    raise NotImplementedError("用 datetime.now(UTC);naive 本地时间会被 _iso 二次 +8")


def _project_kwargs(project_id: int | None) -> dict[str, int]:
    """无归属不带该键:既有 ScheduleStore 实现/替身的签名不变。"""
    return {} if project_id is None else {"project_id": project_id}
