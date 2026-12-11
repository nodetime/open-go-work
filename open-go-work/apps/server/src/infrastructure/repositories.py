"""MessageLedger 端口的 SQLite 实现(SQLAlchemy 2.0 声明式映射)。

message_record 表 = 全量双向流水:入站(in)与出站(out)各一行,
出站通过 in_reply_to 关联触发它的入站;管理界面直接读这张表。
"""
from __future__ import annotations

import json
import logging
import re
import shutil
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

from sqlalchemy import Engine, ForeignKey, Index, String, Text, UniqueConstraint, select
from sqlalchemy import delete as sa_delete
from sqlalchemy import update as sa_update
from sqlalchemy.orm import Mapped, Session, mapped_column

from application.ports import Contact
from domain.ledger import MessageDelivery, MessageRecord
from domain.message import InboundMessage
from domain.model_router import ModelEntry
from domain.plan import PlanRequest
from domain.project import Project
from domain.session import ChatSession
from domain.skill_router import SkillPack
from domain.timeutil import to_display
from domain.turn_event import TurnEvent
from domain.usage import QualityTurn
from infrastructure.db_base import (
    Base,  # Base 已抽 db_base(2026-11-23 解环);re-export 保旧
)
from tracectx import cur_trace


class ContactRow(Base):
    """通讯录:sender id -> 备注名 + context_token(iLink 只给匿名 user_id)。"""

    __tablename__ = "contact"

    sender: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(64))
    context_token: Mapped[str] = mapped_column(String(256), default="")
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SqliteContactStore:
    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def get_name(self, sender: str) -> str:
        with Session(self._engine) as session:
            row = session.get(ContactRow, sender)
            return row.display_name if row else ""

    def set_name(self, sender: str, display_name: str) -> None:
        with Session(self._engine) as session:
            row = session.get(ContactRow, sender)
            if row:
                row.display_name = display_name
                row.updated_at = datetime.now(UTC)
            else:
                session.add(ContactRow(sender=sender, display_name=display_name))
            session.commit()

    def get_token(self, sender: str) -> str:
        with Session(self._engine) as session:
            row = session.get(ContactRow, sender)
            return row.context_token if row else ""

    def save_token(self, sender: str, token: str) -> None:
        """消息到达即刷新;只动 token 列,不碰备注名。"""
        with Session(self._engine) as session:
            row = session.get(ContactRow, sender)
            if row:
                row.context_token = token
                row.updated_at = datetime.now(UTC)
            else:
                session.add(ContactRow(sender=sender, display_name="", context_token=token))
            session.commit()

    def list_all(self) -> list[Contact]:
        with Session(self._engine) as session:
            rows = session.scalars(select(ContactRow).order_by(ContactRow.sender)).all()
        return [Contact(sender=r.sender, display_name=r.display_name) for r in rows]


_SLUG_OK = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


class ProjectRow(Base):
    """项目 = 控制平面锚点:会话/工作区/技能包/流水全挂它上面。"""

    __tablename__ = "project"
    __table_args__ = (UniqueConstraint("sender", "name"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    # 微信回信地址(e020 起语义降级:归属在 tenant_id,列转可空——IM 通道
    # 子域的投递配置,不配拥有特殊位;现有代码路径照填,行为零变化)
    sender: Mapped[str | None] = mapped_column(String(64), index=True)
    name: Mapped[str] = mapped_column(String(32))
    cwd: Mapped[str] = mapped_column(String(256))
    executor: Mapped[str] = mapped_column(String(16), default="local")
    # 归属换血(e020 多租户):租户 + 所有者才是归属主键
    tenant_id: Mapped[int | None] = mapped_column(default=None, index=True)
    owner_user_id: Mapped[int | None] = mapped_column(default=None)
    # 双名(e021):slug=英文标识(必填全局唯一);name=显示名(可中文)
    slug: Mapped[str] = mapped_column(String(48), unique=True)
    # 指针语义由 store 层维护(失效允许、有回退),不加库级 FK 与迁移对齐
    # (e008 迁移即裸列;SQLite 补 FK 需重建表,代价大于收益)
    current_session_id: Mapped[int | None] = mapped_column(default=None)
    # 项目级观测(e012):Langfuse 项目锚(id 不随改名变)+ 开关
    langfuse_project_id: Mapped[str | None] = mapped_column(
        String(64), default=None)
    observability_enabled: Mapped[int] = mapped_column(
        default=0, server_default="0")
    # e023:归属节点,空 = 服务器。迁移里带 FK;ORM 不声明 FK,避免本表的
    # create_all 依赖 open_workd 域表先入 metadata(同 current_session_id 的取舍)
    node_id: Mapped[int | None] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SenderStateRow(Base):
    """每人的当前项目指针。"""

    __tablename__ = "sender_state"

    sender: Mapped[str] = mapped_column(String(64), primary_key=True)
    current_project_id: Mapped[int] = mapped_column()
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class ChatSessionRow(Base):
    """会话(一等实体):项目下的对话线,--resume 锚点在其 cc_session_id。"""

    __tablename__ = "chat_session"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(ForeignKey("project.id"), index=True)
    title: Mapped[str] = mapped_column(String(64), default="")
    cc_session_id: Mapped[str | None] = mapped_column(String(128), default=None)
    sid_origin: Mapped[str] = mapped_column(String(16), default="cc", server_default="cc")
    model_alias: Mapped[str | None] = mapped_column(String(64), default=None)
    permission_mode: Mapped[str | None] = mapped_column(String(16), default=None)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class ModelConfigRow(Base):
    """模型目录:alias 即 --model 值;经 litellm 网关路由到任意 provider。"""

    __tablename__ = "model_config"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    alias: Mapped[str] = mapped_column(String(64), unique=True)
    litellm_model: Mapped[str] = mapped_column(String(128))
    base_url: Mapped[str | None] = mapped_column(String(256), default=None)
    api_key: Mapped[str | None] = mapped_column(String(256), default=None)
    is_default: Mapped[bool] = mapped_column(default=False)
    is_vision: Mapped[bool] = mapped_column(default=False)
    enabled: Mapped[bool] = mapped_column(default=True)
    remark: Mapped[str] = mapped_column(String(128), default="")
    context_window: Mapped[int | None] = mapped_column(default=None)  # None=自动映射
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SqliteProjectStore:
    def __init__(self, engine: Engine, *, work_root: Path) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine
        self._work_root = work_root  # 所有新建项目的工作区根:data/work/

    @staticmethod
    def _default_slug(session: Session, name: str, pid: int, own_id: int) -> str:
        """调用方没给英文名时的缺省:名字本身合法且未被别的项目占用就沿用,否则 p-{id}。
        不查重会在 Git 导入等入口撞唯一索引(仓库名恰是别人的英文名)直接 500。"""
        if not _SLUG_OK.match(name or ""):
            return f"p-{pid}"
        taken = session.scalar(
            select(ProjectRow.id).where(ProjectRow.slug == name, ProjectRow.id != own_id))
        return f"p-{pid}" if taken is not None else name

    def projects_of(self, sender: str) -> list[Project]:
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

    def ensure_default(self, sender: str) -> Project:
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


class SqliteSessionStore:
    """chat_session 表:微信端指针语义(ensure_current),Web 端显式携带。"""

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def list_of(self, project_id: int, limit: int = 20) -> list[ChatSession]:
        with Session(self._engine) as session:
            rows = session.scalars(
                select(ChatSessionRow)
                .where(ChatSessionRow.project_id == project_id)
                .order_by(ChatSessionRow.updated_at.desc(), ChatSessionRow.id.desc())
                .limit(limit)
            ).all()
        return [self._to_domain(r) for r in rows]

    def get(self, session_id: int) -> ChatSession | None:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
        return self._to_domain(row) if row else None

    def find_by_cc_session(self, cc_session_id: str) -> ChatSession | None:
        """按 CC 会话锚点反查(hook 事件寻址用,ADR-003 二期)。"""
        with Session(self._engine) as session:
            row = session.scalars(
                select(ChatSessionRow).where(
                    ChatSessionRow.cc_session_id == cc_session_id)
            ).first()
        return self._to_domain(row) if row else None

    def create(self, project_id: int, title: str = "") -> ChatSession:
        with Session(self._engine) as session:
            row = ChatSessionRow(project_id=project_id, title=title.strip()[:64])
            session.add(row)
            session.commit()
            return self._to_domain(row)

    def current_of(self, project_id: int) -> ChatSession | None:
        with Session(self._engine) as session:
            proj = session.get(ProjectRow, project_id)
            if proj is None or proj.current_session_id is None:
                return None
            row = session.get(ChatSessionRow, proj.current_session_id)
            return self._to_domain(row) if row else None

    def set_current(self, project_id: int, chat_session_id: int) -> bool:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, chat_session_id)
            if row is None or row.project_id != project_id:
                return False
            proj = session.get(ProjectRow, project_id)
            if proj is None:
                return False
            proj.current_session_id = chat_session_id
            session.commit()
            return True

    def ensure_current(self, project_id: int, title_hint: str = "") -> ChatSession:
        cur = self.current_of(project_id)
        if cur is not None:
            return cur
        s = self.create(project_id, title_hint.strip()[:20])
        self.set_current(project_id, s.id)
        return self.get(s.id) or s

    def save_cc_session(
        self, chat_session_id: int, cc_session_id: str, title_hint: str = "",
        origin: str | None = None,
    ) -> None:
        """回写 --resume 锚点;title 为空且首条时用 title_hint 截 20 字补题。

        origin:None=不动(存量语义);'platform'=平台派生(ADR-007 D6 留痕)。
        """
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, chat_session_id)
            if row is None:
                return
            row.cc_session_id = cc_session_id
            if origin is not None:
                row.sid_origin = origin
            if not row.title and title_hint:
                row.title = title_hint.strip()[:20]
            row.updated_at = datetime.now(UTC)
            session.commit()

    def rename(self, session_id: int, title: str) -> bool:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
            if row is None:
                return False
            row.title = title.strip()[:64]
            row.updated_at = datetime.now(UTC)
            session.commit()
            return True

    def set_model(self, session_id: int, alias: str | None) -> bool:
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
            if row is None:
                return False
            row.model_alias = alias
            session.commit()
            return True

    def set_permission_mode(self, session_id: int, mode: str | None) -> bool:
        """会话三模式落库;None = auto(跟随全局);不存在会话 False。"""
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
            if row is None:
                return False
            row.permission_mode = mode
            session.commit()
            return True

    def delete(self, session_id: int) -> bool:
        """删除会话(管理台全清):行 + 消息流水 + 轮事件一个事务清;
        当前指针指向它则置空(ensure_current 已容忍失效,下次消息懒建)。"""
        with Session(self._engine) as session:
            row = session.get(ChatSessionRow, session_id)
            if row is None:
                return False
            # 裸列无 FK,级联手写;同事务保证三表与指针原子
            session.query(MessageRecordRow).filter(
                MessageRecordRow.session_id == session_id).delete()
            session.query(TurnEventRow).filter(
                TurnEventRow.session_id == session_id).delete()
            # 12-05 审计修复:漏清 message_submission(P5 记账行),生产库
            # 已有指向已删会话的孤儿实证——补进同事务
            session.query(MessageSubmissionRow).filter(
                MessageSubmissionRow.session_id == session_id).delete()
            session.delete(row)
            session.query(ProjectRow).filter(
                ProjectRow.current_session_id == session_id
            ).update({"current_session_id": None})
            session.commit()
            return True

    def clear_all(self) -> None:
        with Session(self._engine) as session:
            # 12-05 审计修复:原只删会话行,三族子表全悬——同事务清齐
            session.query(MessageRecordRow).delete()
            session.query(TurnEventRow).delete()
            session.query(MessageSubmissionRow).delete()
            session.query(ChatSessionRow).delete()
            session.query(ProjectRow).update({"current_session_id": None})
            session.commit()

    @staticmethod
    def _to_domain(r: ChatSessionRow) -> ChatSession:
        return ChatSession(
            id=r.id, project_id=r.project_id, title=r.title,
            cc_session_id=r.cc_session_id, model_alias=r.model_alias,
            permission_mode=r.permission_mode,
            sid_origin=r.sid_origin or "cc",
            # 时区纪律:出界面 ISO 带偏移(曾为 str(naive UTC) 脏值)
            updated_at=to_display(r.updated_at, "%Y-%m-%dT%H:%M:%S+08:00") or "",
        )


class SqliteModelStore:
    """model_config 表:管理台 CRUD;置 default/vision 时先清其余行的同位。"""

    _UPDATABLE = frozenset(
        {
            "litellm_model", "base_url", "api_key", "is_default",
            "is_vision", "enabled", "remark", "context_window",
        }
    )

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def list_all(self) -> list[ModelEntry]:
        with Session(self._engine) as session:
            rows = session.scalars(
                select(ModelConfigRow).order_by(ModelConfigRow.id)
            ).all()
        return [self._to_entry(r) for r in rows]

    def get(self, model_id: int) -> ModelEntry | None:
        with Session(self._engine) as session:
            row = session.get(ModelConfigRow, model_id)
        return self._to_entry(row) if row else None

    def create(self, entry: ModelEntry) -> int:
        with Session(self._engine) as session:
            dup = session.scalars(
                select(ModelConfigRow).where(ModelConfigRow.alias == entry.alias)
            ).first()
            if dup is not None:
                raise ValueError("同名模型已存在")
            row = ModelConfigRow(
                alias=entry.alias,
                litellm_model=entry.litellm_model,
                base_url=entry.base_url or None,
                api_key=entry.api_key or None,
                is_default=entry.is_default,
                is_vision=entry.is_vision,
                enabled=entry.enabled,
                remark=entry.remark,
                context_window=entry.context_window or None,
            )
            session.add(row)
            session.commit()
            return int(row.id)

    def update(self, model_id: int, **fields: object) -> bool:
        with Session(self._engine) as session:
            row = session.get(ModelConfigRow, model_id)
            if row is None:
                return False
            unknown = set(fields) - self._UPDATABLE
            if unknown:
                raise ValueError(f"未知字段: {', '.join(sorted(unknown))}")
            # 唯一启用位:先清全部同位再置本行,保证至多一个 default/vision
            if fields.get("is_default") is True:
                session.query(ModelConfigRow).where(ModelConfigRow.is_default).update(
                    {"is_default": False}
                )
            if fields.get("is_vision") is True:
                session.query(ModelConfigRow).where(ModelConfigRow.is_vision).update(
                    {"is_vision": False}
                )
            for key, value in fields.items():
                setattr(row, key, value)
            row.updated_at = datetime.now(UTC)
            session.commit()
            return True

    def delete(self, model_id: int) -> bool:
        with Session(self._engine) as session:
            row = session.get(ModelConfigRow, model_id)
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    @staticmethod
    def _to_entry(r: ModelConfigRow) -> ModelEntry:
        return ModelEntry(
            id=r.id,
            alias=r.alias,
            litellm_model=r.litellm_model,
            is_default=r.is_default,
            is_vision=r.is_vision,
            enabled=r.enabled,
            base_url=r.base_url or "",
            api_key=r.api_key or "",
            remark=r.remark,
            context_window=r.context_window or 0,
        )


class MessageDeliveryRow(Base):
    """IM 投递回执:发送出口自动落账,模型链路物理隔离(不产生此表数据)。"""

    __tablename__ = "message_delivery"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    record_id: Mapped[int | None] = mapped_column(default=None, index=True)
    channel: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(8), index=True)
    detail: Mapped[str] = mapped_column(String(256), default="")
    source: Mapped[str] = mapped_column(String(16), default="reply")
    delivered_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class MessageRecordRow(Base):
    __tablename__ = "message_record"
    __table_args__ = (Index("ix_message_record_created", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    direction: Mapped[str] = mapped_column(String(4))  # in | out
    sender: Mapped[str] = mapped_column(String(64), index=True)
    text: Mapped[str] = mapped_column(default="")
    status: Mapped[str] = mapped_column(String(16), default="", index=True)
    sender_name: Mapped[str] = mapped_column(String(64), default="")
    duration_sec: Mapped[float] = mapped_column(default=0.0)
    detail: Mapped[str] = mapped_column(String(200), default="")
    in_reply_to: Mapped[int | None] = mapped_column(default=None)
    project_id: Mapped[int | None] = mapped_column(default=None, index=True)
    session_id: Mapped[int | None] = mapped_column(default=None, index=True)
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SqliteMessageLedger:
    """线程安全:SQLite 引擎 + 短事务;每次调用独立 Session 提交。

    schema 演化走 Alembic(migrations/);此处 create_all 仅服务测试内存库,
    对已迁移的生产库幂等无操作。
    """

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def record_inbound(self, msg: InboundMessage) -> int:
        with Session(self._engine) as session:
            row = MessageRecordRow(
                direction="in",
                sender=msg.sender,
                text=msg.text,
                status="pending",
                sender_name=msg.sender_name,
            )
            session.add(row)
            session.commit()
            return int(row.id)

    def annotate_inbound(self, record_id: int, *, project_id: int, session_id: int) -> None:
        """入站发号后回填归属维度(路由定位到项目/会话时调用)。"""
        with Session(self._engine) as session:
            row = session.get(MessageRecordRow, record_id)
            if row is None:
                return
            row.project_id = project_id
            row.session_id = session_id
            session.commit()

    def record_outbound(
        self,
        *,
        in_reply_to: int | None,
        sender: str,
        text: str,
        status: str,
        sender_name: str = "",
        duration_sec: float = 0.0,
        detail: str = "",
        project_id: int | None = None,
        session_id: int | None = None,
    ) -> int:
        """出站落账,返回行 id:发送前以 sending 占位,终态由 finish_outbound 补。"""
        with Session(self._engine) as session:
            row = MessageRecordRow(
                direction="out",
                sender=sender,
                text=text,
                status=status,
                sender_name=sender_name,
                duration_sec=duration_sec,
                detail=detail,
                in_reply_to=in_reply_to,
                project_id=project_id,
                session_id=session_id,
            )
            session.add(row)
            session.commit()
            return row.id or 0

    def finish_outbound(
        self, record_id: int, *, status: str, duration_sec: float = 0.0
    ) -> None:
        """补出站终态与耗时(占位时未知;幂等,终态可覆写 failed)。"""
        with Session(self._engine) as session:
            row = session.get(MessageRecordRow, record_id)
            if row:
                row.status = status
                row.duration_sec = duration_sec
                session.commit()

    def fail_stale_sending(self, detail: str = "服务重启,发送中断") -> int:
        """启动清扫:上次进程中途崩溃/被杀留下的 sending 占位行终态化。

        两段式落账(sending → 发送 → 终态)的中途死亡没有善后窗口,
       不清扫则流水页永远显示"发送中"。返回清扫行数。
        """
        with Session(self._engine) as session:
            r = session.execute(
                sa_update(MessageRecordRow)
                .where(MessageRecordRow.direction == "out",
                       MessageRecordRow.status == "sending")
                .values(status="failed", detail=detail)
            )
            session.commit()
            return int(r.rowcount or 0)  # type: ignore[attr-defined]  # delete() 返回 CursorResult,运行时保证有 rowcount

    def add_delivery(
        self,
        record_id: int | None,
        *,
        channel: str,
        status: str,
        detail: str = "",
        source: str = "reply",
    ) -> None:
        """IM 投递回执:发送出口程序调用;api_push 类孤儿交付 record_id 为空。"""
        with Session(self._engine) as session:
            session.add(
                MessageDeliveryRow(
                    record_id=record_id, channel=channel, status=status,
                    detail=detail[:256], source=source,
                    delivered_at=datetime.now(UTC),
                )
            )
            session.commit()

    def deliveries_of(
        self, record_ids: list[int]
    ) -> dict[int, list[MessageDelivery]]:
        """批量取交付回执:一条 IN 查询,消息列表聚合防 N+1。"""
        if not record_ids:
            return {}
        with Session(self._engine) as session:
            rows = (
                session.scalars(
                    select(MessageDeliveryRow)
                    .where(MessageDeliveryRow.record_id.in_(record_ids))
                    .order_by(MessageDeliveryRow.id)
                )
                .all()
            )
            out: dict[int, list[MessageDelivery]] = {}
            for r in rows:
                if r.record_id is None:
                    continue
                out.setdefault(r.record_id, []).append(
                    MessageDelivery(
                        id=r.id, record_id=r.record_id, channel=r.channel,
                        status=r.status, detail=r.detail, source=r.source,
                        delivered_at=r.delivered_at,
                    )
                )
            return out

    def list_recent(
        self,
        limit: int = 50,
        direction: str | None = None,
        project_id: int | None = None,
        session_id: int | None = None,
    ) -> list[MessageRecord]:
        stmt = select(MessageRecordRow).order_by(MessageRecordRow.id.desc()).limit(limit)
        if direction:
            stmt = stmt.where(MessageRecordRow.direction == direction)
        if project_id is not None:
            stmt = stmt.where(MessageRecordRow.project_id == project_id)
        if session_id is not None:
            stmt = stmt.where(MessageRecordRow.session_id == session_id)
        with Session(self._engine) as session:
            rows = session.scalars(stmt).all()
        return [self._to_record(r) for r in rows]

    @staticmethod
    def _to_record(r: MessageRecordRow) -> MessageRecord:
        return MessageRecord(
            direction=r.direction,
            sender=r.sender,
            text=r.text,
            status=r.status,
            sender_name=r.sender_name,
            duration_sec=r.duration_sec,
            detail=r.detail,
            in_reply_to=r.in_reply_to,
            record_id=r.id,
            created_at=r.created_at,
        )


class SkillPackRow(Base):
    """技能包目录:name 即 pack_root 下的目录名(--plugin-dir 白名单键)。"""

    __tablename__ = "skill_pack"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(String(64), default="")
    alias: Mapped[str] = mapped_column(String(32), default="")
    keywords: Mapped[str] = mapped_column(String(256), default="")  # 逗号分隔
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class ProjectPackRow(Base):
    """项目开通关系:project x pack,可标记常驻(always_on 每次执行都挂载)。"""

    __tablename__ = "project_pack"

    project_id: Mapped[int] = mapped_column(
        ForeignKey("project.id"), primary_key=True
    )
    name: Mapped[str] = mapped_column(
        String(32), primary_key=True, foreign_keys="skill_pack.name"
    )
    always_on: Mapped[bool] = mapped_column(default=False)
    granted_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SqliteSkillPackStore:
    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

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


class PlanRequestRow(Base):
    """待审批方案(Plan 模式)。"""

    __tablename__ = "plan_request"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    sender: Mapped[str] = mapped_column(String(64), index=True)
    plan_text: Mapped[str] = mapped_column(Text)
    session_id: Mapped[str | None] = mapped_column(String(128))
    cwd: Mapped[str | None] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    result: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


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




class TurnEventRow(Base):
    """一轮工作的事件流(ADR-001):seq 原子分配,outbound_id 外键闭环回执。

    payload TEXT 存原始事件 JSON(全量保真);kind/tool/text 提升列
    让渲染与过滤不碰 JSON——SQLite 无 JSONB,查询模式(WHERE session_id
    ORDER BY seq)由 B-tree 完整覆盖。
    """

    __tablename__ = "turn_event"
    __table_args__ = (UniqueConstraint("session_id", "seq", name="uq_turn_seq"),)
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(index=True)
    turn_no: Mapped[int] = mapped_column(default=1)
    seq: Mapped[int] = mapped_column()
    kind: Mapped[str] = mapped_column(String(16))
    tool: Mapped[str] = mapped_column(String(64), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[str] = mapped_column(Text, default="")
    # P0 uuid 对账(2026-12-02):msg_uuid 只进 prompt 行、absorbed_uuids 只进
    # result 行——均可空不回填,旧数据语义不变;详情见 domain/turn_event.py
    msg_uuid: Mapped[str | None] = mapped_column(Text, default=None)
    absorbed_uuids: Mapped[str | None] = mapped_column(Text, default=None)
    outbound_id: Mapped[int | None] = mapped_column(default=None, index=True)
    trace_id: Mapped[str] = mapped_column(Text, default="")  # T2:轮 trace,时间线可查
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


def _ms_between(a: datetime | None, b: datetime | None) -> int | None:
    """两时刻差(毫秒);任一缺失或乱序为 None——乱序(时钟回拨)不进样本。"""
    if a is None or b is None:
        return None
    d = (b - a).total_seconds() * 1000
    return int(d) if d >= 0 else None


def _turn_event(r: TurnEventRow) -> TurnEvent:
    """行 -> 领域事件(各查询共用,字段映射只写一处)。"""
    return TurnEvent(
        id=r.id, session_id=r.session_id, turn_no=r.turn_no, seq=r.seq,
        kind=r.kind, tool=r.tool, text=r.text, payload=r.payload,
        msg_uuid=r.msg_uuid, absorbed_uuids=r.absorbed_uuids,
        outbound_id=r.outbound_id, created_at=r.created_at,
    )


class SqliteTurnEventStore:
    """实现 TurnRecorder 协议:append 由库分配 seq(单写者进程内天然原子)。"""

    def __init__(self, engine: Engine) -> None:
        from sqlalchemy import Table
        Base.metadata.create_all(
            engine, tables=[cast(Table, TurnEventRow.__table__)]
        )  # 只建本族表:老库增量,不动他表
        self._engine = engine

    def begin_turn(self, session_id: int) -> int:
        """开新一轮:该会话最大轮号 +1(无事件则第 1 轮)。"""
        with Session(self._engine) as s:
            cur = s.scalars(
                select(TurnEventRow.turn_no)
                .where(TurnEventRow.session_id == session_id)
                .order_by(TurnEventRow.turn_no.desc())
                .limit(1)
            ).first()
            return (cur or 0) + 1

    def latest_turn_no(self, session_id: int) -> int | None:
        """该会话最近的轮号(无事件为 None)——P1 会话级状态事件
        (queue_resumed)的落账锚点。"""
        with Session(self._engine) as s:
            return s.scalars(
                select(TurnEventRow.turn_no)
                .where(TurnEventRow.session_id == session_id)
                .order_by(TurnEventRow.turn_no.desc())
                .limit(1)
            ).first()

    def quality_turns(self, days: int = 30, tz: int = 8) -> list[QualityTurn]:
        """近 N 天轮次时序样本(token 质量指标数据源,2 万行 150ms 级)。

        按 (session_id, turn_no) 组装四点时序:prompt(收到)→start(开跑,
        旧数据可能缺)→首个 text/thinking(首 token)→result(终态);用量取
        result payload 的 usage/modelUsage/duration_api_ms(单表全量,无需
        转录 join)。日分组键按 +8 折算(库存 naive UTC 纪律)。
        """
        from datetime import timedelta

        cutoff = datetime.now(UTC) - timedelta(days=days)
        turns: list[QualityTurn] = []
        cur: dict[tuple[int, int], dict] = {}
        with Session(self._engine) as s:
            rows = s.execute(
                select(
                    TurnEventRow.session_id,
                    TurnEventRow.turn_no,
                    TurnEventRow.kind,
                    TurnEventRow.created_at,
                    TurnEventRow.payload,
                )
                .where(TurnEventRow.created_at >= cutoff)
                .order_by(TurnEventRow.id)
            ).all()
        for session_id, turn_no, kind, at, payload in rows:
            key = (session_id, turn_no)
            g = cur.setdefault(key, {"prompt": None, "start": None, "first": None, "result": None})
            if kind == "prompt" and g["prompt"] is None:
                g["prompt"] = at
            elif kind == "start" and g["start"] is None:
                g["start"] = at
            elif kind in ("text", "thinking") and g["first"] is None:
                g["first"] = at
            elif kind == "result" and g["result"] is None:
                g["result"] = (at, payload or "")
        for g in cur.values():
            res_at, res_payload = g["result"] or (None, "")
            first, prompt, start = g["first"], g["prompt"], g["start"]
            if res_at is None or (first is None and prompt is None):
                continue  # 断头轮/无锚点:不进样本
            base = start or prompt
            usage: dict = {}
            api_ms: int | None = None
            model = "unknown"
            if res_payload:
                try:
                    d = json.loads(res_payload)
                    usage = d.get("usage") or {}
                    api_ms = d.get("duration_api_ms")
                    mu = d.get("modelUsage") or {}
                    if mu:
                        model = max(mu, key=lambda k: (mu[k] or {}).get("input_tokens", 0) or 0)
                except (json.JSONDecodeError, AttributeError):
                    pass
            ttft = _ms_between(base, first)
            turns.append(
                QualityTurn(
                    ts=(res_at + timedelta(hours=tz)).strftime("%Y-%m-%d"),
                    model=model,
                    queue_ms=_ms_between(prompt, start),
                    ttft_ms=ttft if ttft is not None and ttft >= 0 else None,
                    gen_ms=_ms_between(first, res_at),
                    api_ms=api_ms,
                    output_tokens=int(usage.get("output_tokens") or 0),
                )
            )
        return turns

    def max_seq(self, session_id: int) -> int | None:
        """该会话当前最大 seq(无事件为 None)——P2 WS tick 的便宜指纹探针:
        (session_id, seq) 唯一索引单查,变了才做全量组装。"""
        with Session(self._engine) as s:
            return s.scalars(
                select(TurnEventRow.seq)
                .where(TurnEventRow.session_id == session_id)
                .order_by(TurnEventRow.seq.desc())
                .limit(1)
            ).first()

    def _next_seq(self, s: Session, session_id: int) -> int:
        cur = s.scalars(
            select(TurnEventRow.seq)
            .where(TurnEventRow.session_id == session_id)
            .order_by(TurnEventRow.seq.desc())
            .limit(1)
        ).first()
        return (cur or 0) + 1

    def append(
        self, session_id: int, turn_no: int, *, kind: str, tool: str = "",
        text: str = "", payload: str = "",
        msg_uuid: str | None = None, absorbed_uuids: str | None = None,
    ) -> None:
        self.append_many(session_id, turn_no,
                         [dict(kind=kind, tool=tool, text=text, payload=payload,
                               msg_uuid=msg_uuid, absorbed_uuids=absorbed_uuids)])

    def append_many(
        self, session_id: int, turn_no: int, rows: list[dict],
    ) -> None:
        """批量落账(P1-7):一批一个事务、一次 max(seq),替代逐事件 fsync。

        对账两列(P0)走 r.get:缓冲行由 _BoundRecorder 拼装,中间事件
        不带这两个键,缺键即 NULL。
        """
        if not rows:
            return
        with Session(self._engine) as s:
            seq = self._next_seq(s, session_id)
            for r in rows:
                s.add(TurnEventRow(
                    session_id=session_id, turn_no=turn_no, seq=seq,
                    kind=r["kind"], tool=r["tool"][:64], text=r["text"][:4000],
                    payload=r["payload"], trace_id=r.get("trace", ""),
                    msg_uuid=r.get("msg_uuid"), absorbed_uuids=r.get("absorbed_uuids"),
                ))
                seq += 1
            s.commit()

    def bind_outbound(self, session_id: int, turn_no: int, outbound_id: int) -> None:
        """回执外键回填:该轮尚未绑定的事件统一挂上流水出站行。"""
        with Session(self._engine) as s:
            s.execute(
                sa_update(TurnEventRow)
                .where(TurnEventRow.session_id == session_id,
                       TurnEventRow.turn_no == turn_no,
                       TurnEventRow.outbound_id.is_(None))
                .values(outbound_id=outbound_id)
            )
            s.commit()

    def trim_from(self, session_id: int, turn_no: int) -> int:
        """删 turn_no >= N 的事件(rewind 截视图);返回删除行数。"""
        with Session(self._engine) as s:
            n = s.execute(
                sa_delete(TurnEventRow).where(
                    TurnEventRow.session_id == session_id,
                    TurnEventRow.turn_no >= turn_no,
                )
            ).rowcount  # type: ignore[attr-defined]  # delete() 返回 CursorResult,运行时保证
            s.commit()
            return n or 0

    def recorder_for(self, session_id: int) -> _BoundRecorder:
        """绑定会话的记录器:begin 后 append 自动带 session/turn(seq 库内分配)。"""
        return _BoundRecorder(self, session_id)

    def events_of(
        self, session_id: int, *, before_seq: int | None = None, limit: int = 200
    ) -> list[TurnEvent]:
        """seq 升序取事件(倒序分页由 before_seq 定位后正序返回)。"""
        with Session(self._engine) as s:
            q = select(TurnEventRow).where(TurnEventRow.session_id == session_id)
            if before_seq is not None:
                q = q.where(TurnEventRow.seq < before_seq)
            rows = s.scalars(q.order_by(TurnEventRow.seq.desc()).limit(limit)).all()
            return [_turn_event(r) for r in reversed(rows)]

    def events_of_turn(self, session_id: int, turn_no: int) -> list[TurnEvent]:
        """某一轮的全部事件(seq 升序):每轮更改的单文件 diff 按轮取数。"""
        with Session(self._engine) as s:
            q = select(TurnEventRow).where(
                TurnEventRow.session_id == session_id, TurnEventRow.turn_no == turn_no)
            return [_turn_event(r) for r in s.scalars(q.order_by(TurnEventRow.seq)).all()]

    def events_before(
        self, session_id: int, before_seq: int, *, from_turn_no: int, kinds: Sequence[str]
    ) -> list[TurnEvent]:
        """取 before_seq 之前、轮号不低于 from_turn_no 的指定种类事件(seq 升序)。

        /turns 窗口按 seq 硬切,起点可能落在在跑的轮中间:靠它把该轮与排在
        其后的排队消息的 prompt/start 取回来。只取状态依据 kinds,不取过程
        事件——窗口大小与翻页游标都不因此改变。
        """
        with Session(self._engine) as s:
            rows = s.scalars(
                select(TurnEventRow)
                .where(TurnEventRow.session_id == session_id,
                       TurnEventRow.seq < before_seq,
                       TurnEventRow.turn_no >= from_turn_no,
                       TurnEventRow.kind.in_(tuple(kinds)))
                .order_by(TurnEventRow.seq.asc())
            ).all()
            return [
                TurnEvent(
                    id=r.id, session_id=r.session_id, turn_no=r.turn_no, seq=r.seq,
                    kind=r.kind, tool=r.tool, text=r.text, payload=r.payload,
                    msg_uuid=r.msg_uuid, absorbed_uuids=r.absorbed_uuids,
                    outbound_id=r.outbound_id, created_at=r.created_at,
                )
                for r in rows
            ]


class MessageSubmissionRow(Base):
    """一次 Web 链提交(P5 记账级 durable):/api/chat 受理即落一行。

    state: queued → running → settled | interrupted。settled 吸收正常与失败
    结算(每条提交有始有终);interrupted 由取消(关停)与重启恢复(startup
    批量终态化遗留行)写入,不重投——消息文本在事件账本可见,用户可重发。
    """

    __tablename__ = "message_submission"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(index=True)
    turn_no: Mapped[int] = mapped_column(default=0)
    msg_uuid: Mapped[str | None] = mapped_column(Text, default=None)
    text: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String(16), default="queued", index=True)
    detail: Mapped[str] = mapped_column(Text, default="")
    submitted_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    settled_at: Mapped[datetime | None] = mapped_column(default=None)


class SqliteMessageSubmissionStore:
    """实现 MessageSubmissionStore 协议:提交行的创建与状态迁移。

    写入点与 /api/chat 对齐:受理前 create(queued)、后台轮起跑 mark(running)、
    终态(含失败)mark(settled);mark 失败安全——记账不得反噬消息链路。
    """

    def __init__(self, engine: Engine) -> None:
        from sqlalchemy import Table
        Base.metadata.create_all(
            engine, tables=[cast(Table, MessageSubmissionRow.__table__)]
        )  # 只建本族表:老库增量,不动他表
        self._engine = engine

    def create(
        self, session_id: int, turn_no: int, msg_uuid: str | None, text: str
    ) -> int:
        """受理即落 queued;返回行 id(终态迁移的锚)。"""
        with Session(self._engine) as s:
            row = MessageSubmissionRow(
                session_id=session_id, turn_no=turn_no, msg_uuid=msg_uuid,
                text=text[:4000], state="queued",
            )
            s.add(row)
            s.commit()
            return row.id

    def mark(self, sub_id: int, state: str, *, detail: str = "") -> None:
        """状态迁移;settled 一并落 settled_at(有始有终的时间线)。"""
        with Session(self._engine) as s:
            row = s.get(MessageSubmissionRow, sub_id)
            if row is None:
                return
            row.state = state
            if detail:
                row.detail = detail[:4000]
            if state == "settled":
                row.settled_at = datetime.now(UTC)
            s.commit()

    def interrupt_stale(self, *, detail: str) -> int:
        """重启恢复:遗留 queued/running 全部标 interrupted;返回行数。

        不重投(重启常是发版,重投=重复执行);消息文本在事件账本可见,
        用户可重发——这就是「重启不静默丢消息」。
        """
        with Session(self._engine) as s:
            n = s.execute(
                sa_update(MessageSubmissionRow)
                .where(MessageSubmissionRow.state.in_(("queued", "running")))
                .values(state="interrupted", detail=detail[:4000])
            ).rowcount  # type: ignore[attr-defined]  # update() 返回 CursorResult
            s.commit()
            return n or 0

    def list_of(self, session_id: int) -> list[MessageSubmissionRow]:
        """该会话的提交行(时间序)——测试与排障直查,无 API 暴露。"""
        with Session(self._engine) as s:
            return list(s.scalars(
                select(MessageSubmissionRow)
                .where(MessageSubmissionRow.session_id == session_id)
                .order_by(MessageSubmissionRow.id.asc())
            ).all())


class _BoundRecorder:
    """TurnRecorder 协议实现:有状态,一次 run 一个;失败安全(落账不炸主流程)。

    P1-7 批量缓冲:中间事件先积内存,阈值(20)或终态(prompt/result)
    即刷——逐事件「SELECT max + INSERT + commit」的 fsync 在 CC 高速
    输出时碎化卡顿事件循环。崩溃丢尾部缓冲的代价已接受(批次三 D3)。
    """

    _FLUSH_AT = 20
    # 叙述类即时落(prompt/start/result/error 关键;text/thinking 低频高可见);
    # 即时落会清空整个缓冲(顺带带走累积的工具事件)。
    # 工具类(tool_use/tool_result)高频且 payload 重,只走批量。
    # start 即时落:它是界面「排队中 → 执行中」的翻转依据,进缓冲就要多等
    # 一整批(最多 20 条事件)才翻,排队又会被当成执行中。
    _KINDS_NOW = frozenset({"prompt", "start", "result", "error", "text", "thinking"})

    def __init__(self, store: SqliteTurnEventStore, session_id: int) -> None:
        self._store, self._session = store, session_id
        self._turn = 0
        self._buf: list[dict] = []

    def begin(self) -> int:
        """开轮(recorder 已绑定会话,无参);失败安全,返回轮号(失败为 0)。

        与 append/bind_outbound 的契约一致(落账失败不炸主流程):开不了轮
        就整轮不落账——_turn 归零后 append 全部跳过,宁缺毋假,也绝不混入旧轮。
        """
        self.flush()  # 上轮遗留清盘,防混轮
        try:
            self._turn = self._store.begin_turn(self._session)
        except Exception:
            logging.getLogger(__name__).warning(
                "turn_event begin failed", exc_info=True)
            self._turn = 0
        return self._turn

    def append(
        self, *, kind: str, tool: str = "", text: str = "", payload: str = "",
        msg_uuid: str | None = None, absorbed_uuids: str | None = None,
    ) -> None:
        if not self._turn:
            return  # 未 begin(异常路径):宁缺毋假
        self._buf.append(dict(kind=kind, tool=tool, text=text, payload=payload,
                              msg_uuid=msg_uuid, absorbed_uuids=absorbed_uuids,
                              trace=cur_trace()))
        if kind in self._KINDS_NOW or len(self._buf) >= self._FLUSH_AT:
            self.flush()

    def flush(self) -> None:
        """缓冲清盘:一批一个事务、一次 max(seq) 查询。失败安全。"""
        if not self._turn or not self._buf:
            return
        rows, self._buf = self._buf, []
        _quietly("turn_event flush",
                 lambda: self._store.append_many(self._session, self._turn, rows))

    def bind_outbound(self, outbound_id: int) -> None:
        if not self._turn:
            return
        self.flush()  # 回执绑定前清盘:视图可见性边界(轮答复已发出)
        _quietly("turn_event bind",
                 lambda: self._store.bind_outbound(self._session, self._turn, outbound_id))


def _quietly(label: str, fn, *args, **kwargs) -> None:
    """失败安全包装:事件落账出错只记日志,绝不阻断任务执行。"""
    try:
        fn(*args, **kwargs)
    except Exception:
        logging.getLogger(__name__).warning("%s failed", label, exc_info=True)


# 端口登记(PortRegistryRow/SqlitePortRegistry)已迁 site 域
# (modules/site/infrastructure/port_registry.py;2026-11-23);Row 的表注册
# 仍挂本模块 Base(alembic metadata 单源,故 port_registry 反向 import 本
# 模块取 Base——此处不可再 re-export 域符号,会成环)。旧消费方直接改走
# `from modules.site.infrastructure.port_registry import ...`。






class ApprovalDecisionRow(Base):
    """人机决策底稿(ADR-016 D3):AI 问人的每次提问与人的裁决,全量保留。

    内存审批表管实时;本表管事实——重启不丢,迭代二多项目决策台直取。
    """

    __tablename__ = "approval_decision"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    project_id: Mapped[int | None] = mapped_column(ForeignKey("project.id"), default=None)
    sender: Mapped[str] = mapped_column(String(128), default="")
    kind: Mapped[str] = mapped_column(String(16))  # question/plan/permission
    tool_name: Mapped[str] = mapped_column(String(64))
    input_json: Mapped[str] = mapped_column(Text, default="{}")
    question_text: Mapped[str] = mapped_column(String(500), default="")  # 冗余摘要,免解析
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending/decided/timeout
    verdict: Mapped[str | None] = mapped_column(String(8), default=None)  # allow/deny
    answer_message: Mapped[str] = mapped_column(Text, default="")
    decide_source: Mapped[str] = mapped_column(String(24), default="")  # web/wechat/auto_*
    created_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    decided_at: Mapped[datetime | None] = mapped_column(default=None)


class ApprovalLedgerStore:
    """ApprovalLedger 端口实现:两写一读都不阻塞调用方(失败由服务层吞)。"""

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def insert_pending(self, *, session_id: str, project_id: int | None, sender: str,
                       kind: str, tool_name: str, input_json: str,
                       question_text: str) -> int:
        with Session(self._engine) as s:
            row = ApprovalDecisionRow(
                session_id=session_id, project_id=project_id, sender=sender,
                kind=kind, tool_name=tool_name, input_json=input_json,
                question_text=question_text)
            s.add(row)
            s.commit()
            return row.id

    def mark_final(self, ledger_id: int, *, status: str, verdict: str,
                   answer_message: str, source: str) -> None:
        with Session(self._engine) as s:
            row = s.get(ApprovalDecisionRow, ledger_id)
            if row is None:
                return
            row.status = status
            row.verdict = verdict
            row.answer_message = answer_message
            row.decide_source = source
            row.decided_at = datetime.now(UTC)
            s.commit()
