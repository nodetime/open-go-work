"""技能包与方案仓储。

自 repositories.py 拆出(原文件超出 500 行规范);对外仍从 infrastructure.repositories 导入。
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session

from domain.plan import PlanRequest
from domain.skill_router import SkillPack
from infrastructure.db_base import (
    Base,  # Base 已抽 db_base(2026-11-23 解环);re-export 保旧
)
from infrastructure.orm_rows import (
    PlanRequestRow,
    ProjectPackRow,
    SkillPackRow,
)


class SqliteSkillPackStore:
    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def pack_counts(self, project_ids: Sequence[int]) -> dict[int, int]:
        """一批项目各自开通的包数(一条 GROUP BY),没有包的项目不出现。列表接口用,避免逐项目查。
        与 packs_of 同口径:只数目录里仍存在的包。"""
        if not project_ids:
            return {}
        stmt = (
            select(ProjectPackRow.project_id, func.count())
            .join(SkillPackRow, ProjectPackRow.name == SkillPackRow.name)
            .where(ProjectPackRow.project_id.in_(list(project_ids)))
            .group_by(ProjectPackRow.project_id)
        )
        with Session(self._engine) as session:
            return {pid: int(n) for pid, n in session.execute(stmt).all()}

    def packs_of(self, project_id: int) -> list[SkillPack]:
        stmt = (
            select(SkillPackRow, ProjectPackRow)
            .join(ProjectPackRow, ProjectPackRow.name == SkillPackRow.name)
            .where(ProjectPackRow.project_id == project_id)
        )
        with Session(self._engine) as session:
            rows = session.execute(stmt).all()
        return [
            self._to_pack(p, u.always_on)
            for p, u in sorted(rows, key=lambda r: r[0].name)
        ]

    def grant(self, project_id: int, pack: str, *, always_on: bool = False) -> bool:
        with Session(self._engine) as session:
            if session.get(SkillPackRow, pack) is None:
                return False
            key = (project_id, pack)
            if session.get(ProjectPackRow, key) is not None:
                return False
            session.add(ProjectPackRow(project_id=project_id, name=pack, always_on=always_on))
            session.commit()
            return True

    def revoke(self, project_id: int, pack: str) -> bool:
        with Session(self._engine) as session:
            row = session.get(ProjectPackRow, (project_id, pack))
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    def upsert_pack(
        self, name: str, title: str, *, alias: str = "", keywords: Sequence[str] = ()
    ) -> None:
        with Session(self._engine) as session:
            row = session.get(SkillPackRow, name)
            if row:
                row.title = title
                row.alias = alias
                row.keywords = ",".join(keywords)
                row.updated_at = datetime.now(UTC)
            else:
                session.add(
                    SkillPackRow(
                        name=name, title=title, alias=alias, keywords=",".join(keywords)
                    )
                )
            session.commit()

    def delete_pack(self, name: str) -> bool:
        with Session(self._engine) as session:
            if session.get(SkillPackRow, name) is None:
                return False
            session.query(ProjectPackRow).where(ProjectPackRow.name == name).delete()
            session.delete(session.get(SkillPackRow, name))
            session.commit()
            return True

    def list_packs(self) -> list[SkillPack]:
        with Session(self._engine) as session:
            rows = session.scalars(
                select(SkillPackRow).order_by(SkillPackRow.name)
            ).all()
        return [self._to_pack(r, False) for r in rows]

    @staticmethod
    def _to_pack(r: SkillPackRow, always_on: bool) -> SkillPack:
        kws = tuple(k for k in r.keywords.split(",") if k)
        return SkillPack(
            name=r.name, title=r.title, alias=r.alias, keywords=kws, always_on=always_on
        )


PLAN_TTL_HOURS = 24


class SqlitePlanStore:
    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def create_pending(
        self, sender: str, plan_text: str, session_id: str | None, cwd: str | None
    ) -> int:
        with Session(self._engine) as session:
            # 一人同时只留一个待审:新方案把旧的顶掉
            session.query(PlanRequestRow).where(
                PlanRequestRow.sender == sender, PlanRequestRow.status == "pending"
            ).update({"status": "superseded"})
            row = PlanRequestRow(
                sender=sender, plan_text=plan_text, session_id=session_id, cwd=cwd
            )
            session.add(row)
            session.commit()
            return row.id

    def active_of(self, sender: str) -> PlanRequest | None:
        # SQLite 读回 naive datetime:统一转无时区再比较
        cutoff = (datetime.now(UTC) - timedelta(hours=PLAN_TTL_HOURS)).replace(tzinfo=None)
        with Session(self._engine) as session:
            row = session.scalars(
                select(PlanRequestRow)
                .where(PlanRequestRow.sender == sender, PlanRequestRow.status == "pending")
                .order_by(PlanRequestRow.id.desc())
            ).first()
            if row is None:
                return None
            if row.created_at < cutoff:  # 惰性过期:读到才置,免定时任务
                row.status = "expired"
                session.commit()
                return None
            return SqlitePlanStore._to_domain(row)

    def complete(self, plan_id: int, status: str) -> None:
        with Session(self._engine) as session:
            row = session.get(PlanRequestRow, plan_id)
            if row:
                row.status = status
                session.commit()

    def get(self, plan_id: int) -> PlanRequest | None:
        with Session(self._engine) as session:
            row = session.get(PlanRequestRow, plan_id)
            return None if row is None else SqlitePlanStore._to_domain(row)

    def update_status(
        self, plan_id: int, status: str, result: str | None = None
    ) -> bool:
        """状态迁移 + 可选结果落库(Web 版 running→done/failed 用);命中返回 True。"""
        with Session(self._engine) as session:
            row = session.get(PlanRequestRow, plan_id)
            if row is None:
                return False
            row.status = status
            if result is not None:
                row.result = result
            session.commit()
            return True

    def update_text(self, plan_id: int, plan_text: str) -> bool:
        """方案文本回填(热审批降级两段式时,plan_text 从空占位填成方案)。"""
        with Session(self._engine) as session:
            row = session.get(PlanRequestRow, plan_id)
            if row is None:
                return False
            row.plan_text = plan_text
            session.commit()
            return True

    def update_session(self, plan_id: int, session_id: str) -> bool:
        """CC 会话锚点回写(热路径后台拿到新 sid 时补,降级 resume 用)。"""
        with Session(self._engine) as session:
            row = session.get(PlanRequestRow, plan_id)
            if row is None:
                return False
            row.session_id = session_id
            session.commit()
            return True

    @staticmethod
    def _to_domain(r: PlanRequestRow) -> PlanRequest:
        return PlanRequest(
            id=r.id,
            sender=r.sender,
            plan_text=r.plan_text,
            session_id=r.session_id,
            cwd=r.cwd,
            status=r.status,
            result=r.result or "",
            created_at=str(r.created_at),
        )
