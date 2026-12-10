"""定时任务持久化:SQLite 真源 + APScheduler 内存调度。

库是任务的唯一事实(APScheduler jobstore 不落盘):启动时从库装载,
增删改/启停后重装对应 job。执行历史只追加,不更新历史行。
"""
from __future__ import annotations

import contextlib
import logging
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import Engine, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from domain.schedule import CronJob, CronRun

logger = logging.getLogger(__name__)


class _Base(DeclarativeBase):  # 独立 Base:调度表自成一族,不掺业务表
    pass


class CronJobRow(_Base):
    __tablename__ = "schedule_job"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64))
    cron: Mapped[str] = mapped_column(String(64))
    prompt: Mapped[str] = mapped_column(Text)  # 指令任务=指令文本;脚本任务=脚本名
    packs: Mapped[str] = mapped_column(String(256), default="")  # 逗号分隔
    kind: Mapped[str] = mapped_column(String(16), default="prompt")  # prompt / script
    project_id: Mapped[int | None] = mapped_column(Integer, default=None)  # 归属项目
    enabled: Mapped[bool] = mapped_column(default=True)
    last_run_at: Mapped[str | None] = mapped_column(String(32), default=None)
    next_run_at: Mapped[str | None] = mapped_column(String(32), default=None)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class CronRunRow(_Base):
    __tablename__ = "schedule_run"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(Integer, index=True)
    status: Mapped[str] = mapped_column(String(16), default="running")
    started_at: Mapped[datetime] = mapped_column()
    finished_at: Mapped[datetime | None] = mapped_column(default=None)
    output: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str] = mapped_column(Text, default="")


_CN = timezone(timedelta(hours=8))


def _iso(dt: datetime | None) -> str | None:
    """展示统一北京时区:库里 naive 即 UTC(建库写入口径),转 +8 再格式化。"""
    if not dt:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(_CN).strftime("%Y-%m-%d %H:%M:%S")


class SqliteScheduleStore:
    def __init__(self, engine: Engine) -> None:
        _Base.metadata.create_all(engine)
        # create_all 只建新表不改旧表:老库补 kind 列(幂等)
        with engine.begin() as conn:
            cols = [r[1] for r in conn.exec_driver_sql("PRAGMA table_info(schedule_job)")]
            if "kind" not in cols:
                conn.exec_driver_sql(
                    "ALTER TABLE schedule_job ADD COLUMN kind VARCHAR(16) DEFAULT 'prompt' NOT NULL"
                )
            if "project_id" not in cols:
                conn.exec_driver_sql("ALTER TABLE schedule_job ADD COLUMN project_id INTEGER")
        self._engine = engine

    # ---- 任务 CRUD ----
    def list_jobs(self) -> list[CronJob]:
        with Session(self._engine) as s:
            rows = s.scalars(select(CronJobRow).order_by(CronJobRow.id)).all()
            return [self._to_domain(r) for r in rows]

    def get_job(self, job_id: int) -> CronJob | None:
        with Session(self._engine) as s:
            r = s.get(CronJobRow, job_id)
            return self._to_domain(r) if r else None

    def create_job(
        self, name: str, cron: str, prompt: str, packs: tuple[str, ...], kind: str = "prompt",
        project_id: int | None = None,
    ) -> CronJob:
        with Session(self._engine) as s:
            r = CronJobRow(name=name, cron=cron, prompt=prompt, packs=",".join(packs),
                           kind=kind, project_id=project_id, created_at=datetime.now(UTC))
            s.add(r)
            s.commit()
            return self._to_domain(r)

    def update_job(
        self, job_id: int, name: str, cron: str, prompt: str,
        packs: tuple[str, ...], kind: str = "prompt", project_id: int | None = None,
    ) -> CronJob | None:
        """编辑任务(含 prompt 二次修改):整行覆写业务字段,历史/启停不动。"""
        with Session(self._engine) as s:
            r = s.get(CronJobRow, job_id)
            if not r:
                return None
            r.name, r.cron, r.prompt = name, cron, prompt
            r.packs, r.kind, r.project_id = ",".join(packs), kind, project_id
            s.commit()
            return self._to_domain(r)

    def set_enabled(self, job_id: int, enabled: bool) -> CronJob | None:
        with Session(self._engine) as s:
            r = s.get(CronJobRow, job_id)
            if not r:
                return None
            r.enabled = enabled
            s.commit()
            return self._to_domain(r)

    def delete_job(self, job_id: int) -> bool:
        with Session(self._engine) as s:
            r = s.get(CronJobRow, job_id)
            if not r:
                return False
            s.delete(r)
            s.query(CronRunRow).filter(CronRunRow.job_id == job_id).delete()
            s.commit()
            return True

    def mark_last_run(self, job_id: int, when: datetime) -> None:
        with Session(self._engine) as s:
            r = s.get(CronJobRow, job_id)
            if r:
                r.last_run_at = _iso(when)
                s.commit()

    def mark_next_run(self, job_id: int, when: datetime | None) -> None:
        with Session(self._engine) as s:
            r = s.get(CronJobRow, job_id)
            if r:
                r.next_run_at = _iso(when)
                s.commit()

    # ---- 执行历史 ----
    def start_run(self, job_id: int) -> int:
        with Session(self._engine) as s:
            r = CronRunRow(job_id=job_id, started_at=datetime.now(UTC))
            s.add(r)
            s.commit()
            return r.id

    def finish_run(self, run_id: int, *, status: str, output: str = "", error: str = "") -> None:
        with Session(self._engine) as s:
            r = s.get(CronRunRow, run_id)
            if not r:
                return
            r.status = status
            r.finished_at = datetime.now(UTC)
            r.output = output[:800]
            r.error = error[:500]
            s.commit()

    def runs_of(self, job_id: int, limit: int = 10) -> list[CronRun]:
        with Session(self._engine) as s:
            rows = (
                s.scalars(
                    select(CronRunRow)
                    .where(CronRunRow.job_id == job_id)
                    .order_by(CronRunRow.id.desc())
                    .limit(limit)
                )
                .all()
            )
            return [
                CronRun(
                    id=r.id, job_id=r.job_id, status=r.status,
                    started_at=_iso(r.started_at) or "", finished_at=_iso(r.finished_at),
                    output=r.output, error=r.error,
                )
                for r in rows
            ]

    @staticmethod
    def _to_domain(r: CronJobRow) -> CronJob:
        return CronJob(
            id=r.id, name=r.name, cron=r.cron, prompt=r.prompt,
            packs=tuple(p for p in (r.packs or "").split(",") if p),
            kind=r.kind or "prompt", enabled=r.enabled,
            last_run_at=r.last_run_at, next_run_at=r.next_run_at,
            project_id=r.project_id,
        )


class SchedulerRunner:
    """APScheduler 封装:装载/重装 job;到点回调由服务层注入(不认识 Claude)。"""

    def __init__(self) -> None:
        self._sched = AsyncIOScheduler(timezone="Asia/Shanghai")
        self._fire = None  # async (job_id: int) -> None,服务层注入

    def bind(self, fire) -> None:  # 服务层注入执行回调
        self._fire = fire

    def start(self) -> None:
        self._sched.start()

    def shutdown(self) -> None:
        if self._sched.running:
            self._sched.shutdown(wait=False)

    def install(self, job: CronJob) -> datetime | None:
        """装(或重装)一个任务;返回下次运行时间。禁用任务等于卸载。"""
        self.remove(job.id)
        if not job.enabled or job.id is None:
            return None
        trigger = CronTrigger.from_crontab(job.cron, timezone="Asia/Shanghai")
        aj = self._sched.add_job(
            self._on_fire, trigger=trigger,
            args=[job.id], id=f"cron-{job.id}", coalesce=True, max_instances=1,
            misfire_grace_time=300,
        )
        return aj.next_run_time

    def remove(self, job_id: int | None) -> None:
        if job_id is None:
            return
        with contextlib.suppress(Exception):  # 不存在=目标态,删除幂等
            self._sched.remove_job(f"cron-{job_id}")

    def next_run_of(self, job_id: int) -> datetime | None:
        """调度器视角的下次运行;未装/已禁用返回 None(服务层据此刷库)。"""
        aj = self._sched.get_job(f"cron-{job_id}")
        return aj.next_run_time if aj else None

    async def _on_fire(self, job_id: int) -> None:
        if self._fire is not None:
            await self._fire(job_id)


def next_run_hint(cron: str) -> str | None:
    """给 API 用:算一次下次运行(不装 job)。"""
    try:
        trigger = CronTrigger.from_crontab(cron, timezone="Asia/Shanghai")
        now = datetime.now(UTC) + timedelta(seconds=1)
        nxt = trigger.get_next_fire_time(None, now)
        return _iso(nxt.astimezone(timezone(timedelta(hours=8)))) if nxt else None
    except Exception:
        return None


def engine_for(db_path: Path) -> Engine:
    """调度库独立文件:不挤业务库,备份/清空互不影响。"""
    return create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
