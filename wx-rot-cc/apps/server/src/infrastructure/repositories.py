"""MessageLedger 端口的 SQLite 实现(SQLAlchemy 2.0 声明式映射)。

message_record 表 = 全量双向流水:入站(in)与出站(out)各一行,
出站通过 in_reply_to 关联触发它的入站;管理界面直接读这张表。
"""
from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Engine, Index, String, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from application.ports import Contact
from domain.ledger import MessageRecord
from domain.message import InboundMessage
from domain.skill_router import SkillPack


class Base(DeclarativeBase):
    pass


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


class ConversationRow(Base):
    """会话接续:每个 sender 的 claude session_id(--resume 用)。"""

    __tablename__ = "conversation"

    sender: Mapped[str] = mapped_column(String(64), primary_key=True)
    session_id: Mapped[str] = mapped_column(String(128))
    updated_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SqliteConversationStore:
    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def get_session(self, sender: str) -> str | None:
        with Session(self._engine) as session:
            row = session.get(ConversationRow, sender)
            return row.session_id if row else None

    def save_session(self, sender: str, session_id: str) -> None:
        with Session(self._engine) as session:
            row = session.get(ConversationRow, sender)
            if row:
                row.session_id = session_id
                row.updated_at = datetime.now(UTC)
            else:
                session.add(ConversationRow(sender=sender, session_id=session_id))
            session.commit()

    def clear(self, sender: str | None = None) -> None:
        with Session(self._engine) as session:
            if sender is None:
                session.query(ConversationRow).delete()
            else:
                session.query(ConversationRow).filter(ConversationRow.sender == sender).delete()
            session.commit()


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

    def record_outbound(
        self,
        *,
        in_reply_to: int,
        sender: str,
        text: str,
        status: str,
        sender_name: str = "",
        duration_sec: float = 0.0,
        detail: str = "",
    ) -> None:
        with Session(self._engine) as session:
            session.add(
                MessageRecordRow(
                    direction="out",
                    sender=sender,
                    text=text,
                    status=status,
                    sender_name=sender_name,
                    duration_sec=duration_sec,
                    detail=detail,
                    in_reply_to=in_reply_to,
                )
            )
            session.commit()

    def list_recent(
        self, limit: int = 50, direction: str | None = None
    ) -> list[MessageRecord]:
        stmt = select(MessageRecordRow).order_by(MessageRecordRow.id.desc()).limit(limit)
        if direction:
            stmt = stmt.where(MessageRecordRow.direction == direction)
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


class UserPackRow(Base):
    """用户开通关系:sender x pack,可标记常驻(always_on 每次执行都挂载)。"""

    __tablename__ = "user_pack"

    sender: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(
        String(32), primary_key=True, foreign_keys="skill_pack.name"
    )
    always_on: Mapped[bool] = mapped_column(default=False)
    granted_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))


class SqliteSkillPackStore:
    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def packs_of(self, sender: str) -> list[SkillPack]:
        stmt = (
            select(SkillPackRow, UserPackRow)
            .join(UserPackRow, UserPackRow.name == SkillPackRow.name)
            .where(UserPackRow.sender == sender)
        )
        with Session(self._engine) as session:
            rows = session.execute(stmt).all()
        return [
            self._to_pack(p, u.always_on)
            for p, u in sorted(rows, key=lambda r: r[0].name)
        ]

    def grant(self, sender: str, pack: str, *, always_on: bool = False) -> bool:
        with Session(self._engine) as session:
            if session.get(SkillPackRow, pack) is None:
                return False
            key = (sender, pack)
            if session.get(UserPackRow, key) is not None:
                return False
            session.add(UserPackRow(sender=sender, name=pack, always_on=always_on))
            session.commit()
            return True

    def revoke(self, sender: str, pack: str) -> bool:
        with Session(self._engine) as session:
            row = session.get(UserPackRow, (sender, pack))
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
            session.query(UserPackRow).where(UserPackRow.name == name).delete()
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


