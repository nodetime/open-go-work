"""会话、模型目录、联系人仓储。

自 repositories.py 拆出(原文件超出 500 行规范);对外仍从 infrastructure.repositories 导入。
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Engine, select
from sqlalchemy.orm import Session

from application.ports import Contact
from domain.model_router import ModelEntry
from domain.session import ChatSession
from domain.timeutil import to_display
from infrastructure.db_base import (
    Base,  # Base 已抽 db_base(2026-11-23 解环);re-export 保旧
)
from infrastructure.orm_rows import (
    ChatSessionRow,
    ContactRow,
    MessageRecordRow,
    MessageSubmissionRow,
    ModelConfigRow,
    ProjectRow,
    TurnEventRow,
)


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

    def projects_with_current_session(self, project_ids: Sequence[int]) -> set[int]:
        """一批项目里「当前会话存在」的项目 id(一条 JOIN)。与 current_of 同口径:指针悬空不算。"""
        if not project_ids:
            return set()
        stmt = (
            select(ProjectRow.id)
            .join(ChatSessionRow, ChatSessionRow.id == ProjectRow.current_session_id)
            .where(ProjectRow.id.in_(list(project_ids)))
        )
        with Session(self._engine) as session:
            return set(session.scalars(stmt))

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
