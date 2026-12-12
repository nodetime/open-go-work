"""项目仓储:项目归属、IM 端点所有者、当前项目指针。

自 repositories.py 拆出(原文件超出 500 行规范);对外仍从 infrastructure.repositories 导入。
"""
from __future__ import annotations

import re
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from sqlalchemy import Engine, select
from sqlalchemy import delete as sa_delete
from sqlalchemy import update as sa_update
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Session

from domain.im_endpoint import ImEndpoint
from domain.message import channel_of_sender
from domain.project import Project
from infrastructure.db_base import (
    Base,  # Base 已抽 db_base(2026-11-23 解环);re-export 保旧
)
from infrastructure.orm_rows import (
    ApprovalDecisionRow,
    ImEndpointRow,
    MessageRecordRow,
    ProjectPackRow,
    ProjectRow,
    SenderStateRow,
)

_SLUG_OK = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


DEFAULT_PROJECT_NAME = "默认"


class SqliteProjectStore:
    def __init__(self, engine: Engine, *, work_root: Path) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine
        self._work_root = work_root  # 所有新建项目的工作区根:data/work/
        # 端点 -> 所有者范围的进程内缓存:每条 IM 消息都要查,而它只在 bind_endpoint/回填时变化
        self._scope_cache: dict[str, tuple[int, int] | None] = {}
        self._default_lock = threading.Lock()  # 多端点同时首次来信时,别各建一个共享默认项目

    @staticmethod
    def _default_slug(session: Session, name: str, pid: int, own_id: int) -> str:
        """调用方没给英文名时的缺省:名字本身合法且未被别的项目占用就沿用,否则 p-{id}。
        不查重会在 Git 导入等入口撞唯一索引(仓库名恰是别人的英文名)直接 500。"""
        if not _SLUG_OK.match(name or ""):
            return f"p-{pid}"
        taken = session.scalar(
            select(ProjectRow.id).where(ProjectRow.slug == name, ProjectRow.id != own_id))
        return f"p-{pid}" if taken is not None else name

    def bind_endpoint(
        self,
        sender: str,
        channel: str,
        *,
        tenant_id: int | None,
        owner_user_id: int | None,
        kind: str = "",
        display_name: str = "",
    ) -> None:
        """登记 IM 端点及其所有者(upsert)。有所有者的端点按所有者共用项目池。"""
        with Session(self._engine) as session:
            row = session.get(ImEndpointRow, sender)
            if row is None:
                session.add(
                    ImEndpointRow(
                        sender=sender,
                        channel=channel,
                        tenant_id=tenant_id,
                        owner_user_id=owner_user_id,
                        kind=kind,
                        display_name=display_name,
                    )
                )
            else:
                row.tenant_id, row.owner_user_id = tenant_id, owner_user_id
                row.last_seen_at = datetime.now(UTC)
                row.kind = kind or row.kind  # 空值不覆盖已采集的资料
                row.display_name = display_name or row.display_name
            session.commit()
        self._scope_cache.pop(sender, None)  # 所有者可能变了:下次重新读

    def latest_im_sender(self) -> str | None:
        """最近绑定/换绑过的 IM 会话键(告警等「没有可回复的原消息」时的兜底收件人)。"""
        with Session(self._engine) as session:
            return session.scalars(
                select(ImEndpointRow.sender).order_by(ImEndpointRow.last_seen_at.desc()).limit(1)
            ).first()

    def backfill_endpoints(self) -> int:
        """给 e029 之前就存在的 IM 会话补登记端点:所有者取它当前项目的归属。

        只补飞书/钉钉(会话键带渠道前缀)且归属完整、尚未登记的;微信 sender 不动。
        幂等,返回新登记数。"""
        added = 0
        with Session(self._engine) as session:
            known = set(session.scalars(select(ImEndpointRow.sender)))
            for state in session.scalars(select(SenderStateRow)).all():
                channel = channel_of_sender(state.sender)
                if channel == "ilink" or state.sender in known:
                    continue
                project = session.get(ProjectRow, state.current_project_id)
                if project is None or project.tenant_id is None or project.owner_user_id is None:
                    continue
                session.add(ImEndpointRow(
                    sender=state.sender, channel=channel,
                    tenant_id=project.tenant_id, owner_user_id=project.owner_user_id))
                added += 1
            session.commit()
        self._scope_cache.clear()
        return added

    def update_endpoint_profile(self, sender: str, kind: str, display_name: str) -> bool:
        """入站消息带来的会话类型/名称。端点不存在返回 False(未登记的会话不凭空创建)。"""
        with Session(self._engine) as session:
            row = session.get(ImEndpointRow, sender)
            if row is None:
                return False
            row.kind = kind or row.kind
            row.display_name = display_name or row.display_name
            session.commit()
        return True

    def list_endpoints(self) -> list[ImEndpoint]:
        with Session(self._engine) as session:
            rows = session.scalars(select(ImEndpointRow)).all()
        return [
            ImEndpoint(
                sender=r.sender, channel=r.channel, kind=r.kind, display_name=r.display_name,
                tenant_id=r.tenant_id, owner_user_id=r.owner_user_id, last_seen_at=r.last_seen_at)
            for r in rows
        ]

    def _scope_of(self, sender: str) -> tuple[int, int] | None:
        """端点的所有者范围;未登记或没有完整所有者 = None(沿用按 sender 的旧行为)。"""
        if not sender:
            return None
        if sender in self._scope_cache:
            return self._scope_cache[sender]
        with Session(self._engine) as session:
            row = session.get(ImEndpointRow, sender)
        scope = (
            (row.tenant_id, row.owner_user_id)
            if row is not None and row.tenant_id is not None and row.owner_user_id is not None
            else None
        )
        if row is not None:  # 未登记的 sender 不缓存:稍后登记要立刻生效
            self._scope_cache[sender] = scope
        return scope

    def _projects_in_scope(self, scope: tuple[int, int]) -> list[Project]:
        with Session(self._engine) as session:
            rows = session.scalars(
                select(ProjectRow)
                .where(ProjectRow.tenant_id == scope[0], ProjectRow.owner_user_id == scope[1])
                .order_by(ProjectRow.id)
            ).all()
        return [self._to_domain(r) for r in rows]

    def projects_of(self, sender: str) -> list[Project]:
        scope = self._scope_of(sender)
        if scope is not None:
            return self._projects_in_scope(scope)
        with Session(self._engine) as session:
            # 空 sender(Web 新建、不带微信回信地址)落库为 NULL:== '' 匹配不到它们
            cond = (ProjectRow.sender.is_(None) | (ProjectRow.sender == "")
                    if not sender else ProjectRow.sender == sender)
            rows = session.scalars(select(ProjectRow).where(cond).order_by(ProjectRow.id)).all()
        return [self._to_domain(r) for r in rows]

    def list_all(self) -> list[Project]:
        with Session(self._engine) as session:
            rows = session.scalars(select(ProjectRow).order_by(ProjectRow.id)).all()
        return [self._to_domain(r) for r in rows]

    def reassign_node(self, old_node_id: int, new_node_id: int) -> int:
        """把归属旧节点的项目整体改到新节点,返回迁移的项目数。

        一键「吊销并重装」会换节点身份(新 node_id),项目的 cwd 在远端机器上原封不动,
        只需要改归属;否则项目会挂在已吊销的节点上不可用。"""
        with Session(self._engine) as session:
            result = session.execute(
                sa_update(ProjectRow)
                .where(ProjectRow.node_id == old_node_id)
                .values(node_id=new_node_id)
            )
            session.commit()
            return int(result.rowcount or 0)  # type: ignore[attr-defined]  # update() 返回 CursorResult

    def get(self, project_id: int) -> Project | None:
        """按 id 反查(ADR-016 D2:审批归属桥端点用)。"""
        with Session(self._engine) as session:
            row = session.get(ProjectRow, project_id)
        return self._to_domain(row) if row else None

    def _scoped_current(self, sender: str, scope: tuple[int, int]) -> Project | None:
        """端点当前指针指向的、且仍属于该所有者的项目(一条 JOIN);没有/失效返回 None。"""
        stmt = (
            select(ProjectRow)
            .join(SenderStateRow, SenderStateRow.current_project_id == ProjectRow.id)
            .where(
                SenderStateRow.sender == sender,
                ProjectRow.tenant_id == scope[0],
                ProjectRow.owner_user_id == scope[1],
            )
        )
        with Session(self._engine) as session:
            row = session.scalars(stmt).first()
        return self._to_domain(row) if row is not None else None

    def _ensure_scoped_default(self, sender: str, scope: tuple[int, int]) -> Project:
        """有所有者的端点:当前指针有效就用它;否则落到所有者的「默认」项目(没有才建,全所有者一个)。"""
        hit = self._scoped_current(sender, scope)  # 热路径:一条 JOIN 命中当前指针,免锁免全量
        if hit is not None:
            return hit
        with self._default_lock:
            mine = self._projects_in_scope(scope)
            cur = self._current_id(sender)
            for p in mine:
                if p.id == cur:
                    return p
            default = next((p for p in mine if p.name == DEFAULT_PROJECT_NAME), None)
            if default is None:
                default = self.create(
                    "", DEFAULT_PROJECT_NAME, tenant_id=scope[0], owner_user_id=scope[1]
                )
            with Session(self._engine) as session:
                self._set_current(session, sender, default.id)
            return default

    def current_pointers(self) -> dict[str, int]:
        """全部端点的当前项目指针 {sender: project_id}(一条查询)。
        列表类 GET 用它在内存里判「当前/在用」,不逐 sender 查库,也绝不写库。"""
        with Session(self._engine) as session:
            return {
                row.sender: row.current_project_id
                for row in session.scalars(select(SenderStateRow))
            }

    def ensure_default(self, sender: str) -> Project:
        scope = self._scope_of(sender)
        if scope is not None:
            return self._ensure_scoped_default(sender, scope)
        mine = self.projects_of(sender)
        if not mine:
            with Session(self._engine) as session:
                # slug 必须构造时给起步值:ORM 的 INSERT 对未赋值的
                # NOT NULL 列填 None,flush 即炸(不是缺省省略)
                row = ProjectRow(sender=sender, name="默认", cwd="pending",
                                 slug="pending")
                session.add(row)
                session.flush()
                pid = row.id
                row.cwd = str(self._work_root / f"p{pid}")
                row.slug = f"p-{pid}"  # 「默认」非法文:按 id 占位 slug
                session.commit()
                self._set_current(session, sender, pid)
            (self._work_root / f"p{pid}").mkdir(parents=True, exist_ok=True)
            return Project(
                id=pid, sender=sender, name="默认", cwd=str(self._work_root / f"p{pid}")
            )
        cur = self._current_id(sender)
        for p in mine:
            if p.id == cur:
                return p
        return mine[0]

    def create(
        self,
        sender: str,
        name: str,
        *,
        node_id: int | None = None,
        cwd: str | None = None,
        slug: str | None = None,
        tenant_id: int | None = None,
        owner_user_id: int | None = None,
    ) -> Project:
        """sender 可空(e021 起:微信回信地址是可选项);slug 缺省按
        name 合法英文沿用、否则 p-{新id} 占位——旧调用方(ensure_default
        等)零改动。tenant/owner 归属由调用方落(路由层解析)。
        node_id 非空 = 远端项目:cwd 是节点上的路径,控制面不建目录。"""
        if node_id is not None:
            return self._create_on_node(
                sender, name, node_id, cwd,
                slug=slug, tenant_id=tenant_id, owner_user_id=owner_user_id,
            )
        with Session(self._engine) as session:
            row = ProjectRow(sender=sender or None, name=name, cwd="pending",
                             slug=slug or "pending",
                             tenant_id=tenant_id, owner_user_id=owner_user_id)
            session.add(row)
            session.flush()  # 先拿 id
            pid = row.id
            cwd = str(self._work_root / f"p{pid}")
            row.cwd = cwd
            if slug is None:
                row.slug = self._default_slug(session, name, pid, row.id)
            final_slug = row.slug  # commit 会 expire 实例,先取局部
            session.commit()
        # 建项目即播种三流(ADR-002):入口收敛在 store 层,Web/微信/
        # API 任何创建路径都拿到带 AGENTS.md 的标准布局
        from infrastructure.project_layout import seed_project_layout
        seed_project_layout(self._work_root / f"p{pid}", name)
        return Project(id=pid, sender=sender or "", name=name, cwd=cwd, slug=final_slug)

    def _create_on_node(
        self,
        sender: str,
        name: str,
        node_id: int,
        cwd: str | None,
        *,
        slug: str | None = None,
        tenant_id: int | None = None,
        owner_user_id: int | None = None,
    ) -> Project:
        """远端项目:cwd 是节点上的路径(由调用方按白名单校验过),控制面不建目录、不播种三流。"""
        if not cwd:
            raise ValueError("cwd is required when node_id is set")
        with Session(self._engine) as session:
            # slug 是 NOT NULL 且全局唯一:先占位,拿到 id 后再定;调用方给了就用调用方的
            row = ProjectRow(
                sender=sender or None, name=name, cwd=cwd, node_id=node_id,
                slug=slug or "pending", tenant_id=tenant_id, owner_user_id=owner_user_id,
            )
            session.add(row)
            session.flush()
            if slug is None:
                row.slug = self._default_slug(session, name, row.id, row.id)
            session.commit()
            return self._to_domain(row)

    def find_by_name(self, sender: str, name: str) -> Project | None:
        scope = self._scope_of(sender)
        if scope is not None:
            return next((p for p in self._projects_in_scope(scope) if p.name == name), None)
        with Session(self._engine) as session:
            row = session.scalars(
                select(ProjectRow).where(ProjectRow.sender == sender, ProjectRow.name == name)
            ).first()
        return self._to_domain(row) if row else None

    def set_current(self, sender: str, project_id: int) -> bool:
        if not any(p.id == project_id for p in self.projects_of(sender)):
            return False
        with Session(self._engine) as session:
            self._set_current(session, sender, project_id)
        return True

    def senders_using(self, project_id: int) -> list[str]:
        """把该项目设为 current 的 sender 们(删除防呆:通道命根不能删)。"""
        with Session(self._engine) as s:
            return [r.sender for r in s.scalars(
                select(SenderStateRow).where(
                    SenderStateRow.current_project_id == project_id))]

    def purge(self, project_id: int, *, recycle: bool = False) -> str | None:
        """删行+处理目录:git 导入失败回滚(recycle=False,rmtree 一并清走)
        与项目删除(recycle=True,本地工作区挪 data/trash 可找回)共用。

        返回工作区去向:recycle 成功=回收站路径;远端/无目录/挪不动=None。
        project_pack/approval_decision 挂项目级的遗留行一并清。
        """
        with Session(self._engine) as session:
            row = session.get(ProjectRow, project_id)
            if row is None:
                return None
            cwd, remote, slug, name = row.cwd, row.node_id is not None, row.slug, row.name
            session.execute(sa_delete(ProjectPackRow).where(
                ProjectPackRow.project_id == project_id))
            session.execute(sa_delete(ApprovalDecisionRow).where(
                ApprovalDecisionRow.project_id == project_id))
            # 会话级流水已随 sessions.delete 清;兜底 project 级残留
            # (session_id 为空但挂在本项目下的历史行)
            session.execute(sa_delete(MessageRecordRow).where(
                MessageRecordRow.project_id == project_id))
            session.delete(row)
            session.commit()
        # 远端项目的 cwd 是节点上用户自选的目录(常是已有仓库),不是平台建的 data/work/pN:
        # 控制面既不能在本机按同名路径动它,也不替用户删节点上的目录
        if remote or not cwd:
            return None
        cwd_path = Path(cwd)
        if not cwd_path.exists():
            return None
        if not recycle:
            shutil.rmtree(cwd_path, ignore_errors=True)
            return None
        trash_root = self._work_root.parent / "trash"
        target = trash_root / f"{slug or name}-{datetime.now():%Y%m%d-%H%M%S}"
        try:
            trash_root.mkdir(parents=True, exist_ok=True)
            shutil.move(str(cwd_path), str(target))
            return str(target)
        except OSError:
            return None  # 占用等挪不动:目录原地保留,删除本身已成功

    def _current_id(self, sender: str) -> int | None:
        with Session(self._engine) as session:
            row = session.get(SenderStateRow, sender)
            return row.current_project_id if row else None

    def _set_current(self, session: Session, sender: str, project_id: int) -> None:
        row = session.get(SenderStateRow, sender)
        if row:
            row.current_project_id = project_id
            row.updated_at = datetime.now(UTC)
        else:
            session.add(SenderStateRow(sender=sender, current_project_id=project_id))
        session.commit()

    @staticmethod
    def _to_domain(r: ProjectRow) -> Project:
        return Project(id=r.id, sender=r.sender or "", name=r.name, cwd=r.cwd,
                       slug=r.slug, executor=r.executor,
                       langfuse_project_id=r.langfuse_project_id,
                       observability_enabled=bool(r.observability_enabled),
                       node_id=r.node_id)

    def get_of(self, project_id: int) -> Project | None:
        with Session(self._engine) as session:
            row = session.get(ProjectRow, project_id)
        return self._to_domain(row) if row else None

    def set_observability(self, project_id: int, *, enabled: bool,
                          langfuse_project_id: str | None = None) -> bool:
        """项目级观测开关落库;langfuse_project_id 只在首次创建时写入(id 锚定)。"""
        with Session(self._engine) as session:
            row = session.get(ProjectRow, project_id)
            if row is None:
                return False
            row.observability_enabled = 1 if enabled else 0
            if langfuse_project_id and not row.langfuse_project_id:
                row.langfuse_project_id = langfuse_project_id
            session.commit()
        return True
    def assign_unowned(self, sender: str, tenant_id: int | None, owner_user_id: int | None) -> int:
        """给该 sender 名下还没有租户归属的项目补归属(IM 通道首次建出的「默认」项目用)。
        只补 tenant_id 为空的行:已有归属的不抢,重复调用幂等。返回受影响行数。"""
        if tenant_id is None and owner_user_id is None:
            return 0
        with Session(self._engine) as session:
            result = cast(
                CursorResult[Any],
                session.execute(
                    sa_update(ProjectRow)
                    .where(ProjectRow.sender == sender, ProjectRow.tenant_id.is_(None))
                    .values(tenant_id=tenant_id, owner_user_id=owner_user_id)
                ),
            )
            session.commit()
            return int(result.rowcount or 0)


    def clear_observability(self, project_id: int) -> bool:
        """一键删除:撤开关并清锚(下次开启重建全新 Langfuse 项目)。"""
        with Session(self._engine) as session:
            row = session.get(ProjectRow, project_id)
            if row is None:
                return False
            row.observability_enabled = 0
            row.langfuse_project_id = None
            session.commit()
        return True
