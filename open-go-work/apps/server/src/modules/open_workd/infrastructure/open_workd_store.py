"""open-workd 仓储(SQLite/SQLAlchemy):节点、启动令牌、接管评估三表。

表挂全仓单源 Base(infrastructure/db_base.py),alembic metadata 语义不变。
时间列库存 naive UTC(同全仓口径),出库统一补回 UTC 时区,上层只见 aware。
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import Engine, ForeignKey, String, Text, func, select, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, Session, mapped_column

from infrastructure.db_base import Base
from modules.open_workd.domain.node import (
    AssessmentRecord,
    NodeNameTaken,
    NodeRecord,
    NodeSummary,
    SshTargetInfo,
    TokenInvalid,
)

STATE_PENDING = "pending"
# 名称含 '#' 的值被协议名称正则禁止,吊销节点改名后不可能与新节点撞名
REVOKED_NAME_MARK = "#revoked-"


class OpenWorkdNodeRow(Base):
    __tablename__ = "open_workd_node"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128), unique=True)
    public_key: Mapped[str] = mapped_column(String(64))
    state: Mapped[str] = mapped_column(String(16))
    open_workd_version: Mapped[str | None] = mapped_column(String(64), default=None)
    os: Mapped[str | None] = mapped_column(String(64), default=None)
    arch: Mapped[str | None] = mapped_column(String(64), default=None)
    node_runtime: Mapped[str | None] = mapped_column(String(64), default=None)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None] = mapped_column(default=None)
    # e021:机器标签(local|remote)、模型来源(gateway|subscription)、hello 上报的工作目录白名单
    label: Mapped[str] = mapped_column(String(16), default="remote", server_default="remote")
    model_source: Mapped[str] = mapped_column(
        String(16), default="gateway", server_default="gateway"
    )
    work_dirs_json: Mapped[str | None] = mapped_column(Text, default=None)
    # e022:一键接入用过的 SSH 连接信息(JSON,不含密码与私钥内容)
    ssh_target_json: Mapped[str | None] = mapped_column(Text, default=None)


class OpenWorkdEnrollTokenRow(Base):
    __tablename__ = "open_workd_enroll_token"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None] = mapped_column(default=None)
    created_at: Mapped[datetime]


class OpenWorkdAssessmentRow(Base):
    __tablename__ = "open_workd_assessment"

    id: Mapped[int] = mapped_column(primary_key=True)
    node_id: Mapped[int] = mapped_column(ForeignKey("open_workd_node.id"))
    checked_at: Mapped[datetime]
    verdict: Mapped[str] = mapped_column(String(16))
    items_json: Mapped[str] = mapped_column(Text)


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


def _required(value: datetime) -> datetime:
    aware = _aware(value)
    assert aware is not None  # 非空列
    return aware


def _decode_work_dirs(raw: str | None) -> tuple[str, ...] | None:
    if raw is None:
        return None
    return tuple(str(item) for item in json.loads(raw))


def _decode_ssh_target(raw: str | None) -> SshTargetInfo | None:
    if raw is None:
        return None
    data = json.loads(raw)
    return SshTargetInfo(
        host=str(data["host"]),
        port=int(data["port"]),
        user=str(data["user"]),
        auth=str(data["auth"]),
        key_path=data.get("key_path"),
    )


def _to_record(row: OpenWorkdNodeRow) -> NodeRecord:
    return NodeRecord(
        id=row.id,
        name=row.name,
        public_key=row.public_key,
        state=row.state,
        open_workd_version=row.open_workd_version,
        os=row.os,
        arch=row.arch,
        node_runtime=row.node_runtime,
        last_heartbeat_at=_aware(row.last_heartbeat_at),
        created_at=_required(row.created_at),
        revoked_at=_aware(row.revoked_at),
        label=row.label,
        model_source=row.model_source,
        work_dirs=_decode_work_dirs(row.work_dirs_json),
        ssh_target=_decode_ssh_target(row.ssh_target_json),
    )


class SqliteOpenWorkdStore:
    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def add_enroll_token(
        self, token_hash: str, name: str, expires_at: datetime, created_at: datetime
    ) -> None:
        with Session(self._engine) as session:
            session.add(
                OpenWorkdEnrollTokenRow(
                    token_hash=token_hash,
                    name=name,
                    expires_at=expires_at,
                    created_at=created_at,
                )
            )
            session.commit()

    def enroll_token_usable(self, token_hash: str, now: datetime) -> bool:
        with Session(self._engine) as session:
            return self._usable_token(session, token_hash, now) is not None

    def enroll_node(
        self,
        token_hash: str,
        name: str,
        public_key: str,
        verdict: str,
        items_json: str,
        checked_at: datetime,
        now: datetime,
        label: str = "remote",
    ) -> int:
        with Session(self._engine) as session:
            # 条件 UPDATE 作为事务首写:并发下只有一个调用方能把 used_at 从 NULL 改掉,
            # 不依赖"先查后写"的串行假设;后续任何失败(如重名)整体回滚,令牌保持未用
            claimed = session.execute(
                update(OpenWorkdEnrollTokenRow)
                .where(
                    OpenWorkdEnrollTokenRow.token_hash == token_hash,
                    OpenWorkdEnrollTokenRow.used_at.is_(None),
                    OpenWorkdEnrollTokenRow.expires_at > _naive_utc(now),
                )
                .values(used_at=now)
            )
            if cast(CursorResult[Any], claimed).rowcount != 1:
                session.rollback()
                raise TokenInvalid("enroll token missing, used or expired")
            self._release_revoked_name(session, name)
            node = OpenWorkdNodeRow(
                name=name,
                public_key=public_key,
                state=STATE_PENDING,
                created_at=now,
                label=label,
            )
            session.add(node)
            try:
                session.flush()
            except IntegrityError as exc:
                session.rollback()
                raise NodeNameTaken(f"node name already in use: {name}") from exc
            session.add(
                OpenWorkdAssessmentRow(
                    node_id=node.id,
                    checked_at=checked_at,
                    verdict=verdict,
                    items_json=items_json,
                )
            )
            session.commit()
            return node.id

    def get_node(self, node_id: int) -> NodeRecord | None:
        with Session(self._engine) as session:
            row = session.get(OpenWorkdNodeRow, node_id)
            return _to_record(row) if row else None

    def list_nodes(self) -> list[NodeSummary]:
        with Session(self._engine) as session:
            rows = session.scalars(select(OpenWorkdNodeRow).order_by(OpenWorkdNodeRow.id)).all()
            latest = self._latest_verdicts(session)
            return [NodeSummary(_to_record(row), latest.get(row.id)) for row in rows]

    def mark_hello(
        self,
        node_id: int,
        *,
        open_workd_version: str,
        os: str,
        arch: str,
        node_runtime: str,
        state: str,
        now: datetime,
        work_dirs: list[str] | None = None,
    ) -> None:
        values: dict[str, object] = {
            "open_workd_version": open_workd_version,
            "os": os,
            "arch": arch,
            "node_runtime": node_runtime,
            "state": state,
            "last_heartbeat_at": now,
        }
        # hello 未带 work_dirs = 节点没说(旧版或未配置),保留上次上报的白名单,
        # 否则一次重连就让该节点上的远端项目全部失去 cwd 校验依据
        if work_dirs is not None:
            values["work_dirs_json"] = json.dumps(work_dirs)
        self._update_node(node_id, **values)

    def mark_heartbeat(self, node_id: int, *, state: str, now: datetime) -> None:
        self._update_node(node_id, state=state, last_heartbeat_at=now)

    def set_state(self, node_id: int, state: str) -> None:
        self._update_node(node_id, state=state)

    def latest_verdict(self, node_id: int) -> str | None:
        with Session(self._engine) as session:
            return session.scalars(
                select(OpenWorkdAssessmentRow.verdict)
                .where(OpenWorkdAssessmentRow.node_id == node_id)
                .order_by(OpenWorkdAssessmentRow.id.desc())
                .limit(1)
            ).first()

    def save_assessment(
        self, node_id: int, checked_at: datetime, verdict: str, items_json: str
    ) -> None:
        with Session(self._engine) as session:
            session.add(
                OpenWorkdAssessmentRow(
                    node_id=node_id,
                    checked_at=checked_at,
                    verdict=verdict,
                    items_json=items_json,
                )
            )
            session.commit()

    def latest_assessment(self, node_id: int) -> AssessmentRecord | None:
        with Session(self._engine) as session:
            row = session.scalars(
                select(OpenWorkdAssessmentRow)
                .where(OpenWorkdAssessmentRow.node_id == node_id)
                .order_by(OpenWorkdAssessmentRow.id.desc())
                .limit(1)
            ).first()
            if row is None:
                return None
            return AssessmentRecord(_required(row.checked_at), row.verdict, row.items_json)

    def update_node_settings(
        self,
        node_id: int,
        *,
        name: str | None = None,
        label: str | None = None,
        model_source: str | None = None,
    ) -> None:
        values = {
            column: value
            for column, value in (("name", name), ("label", label), ("model_source", model_source))
            if value is not None
        }
        if not values:
            return
        with Session(self._engine) as session:
            try:
                session.execute(
                    update(OpenWorkdNodeRow)
                    .where(OpenWorkdNodeRow.id == node_id)
                    .values(**values)
                )
                session.commit()
            except IntegrityError as exc:
                session.rollback()
                raise NodeNameTaken(f"node name already in use: {name}") from exc

    def mark_revoked(self, node_id: int, now: datetime) -> None:
        self._update_node(node_id, revoked_at=now)

    def save_ssh_target(self, node_id: int, target: SshTargetInfo) -> None:
        payload = {
            "host": target.host,
            "port": target.port,
            "user": target.user,
            "auth": target.auth,
            "key_path": target.key_path,
        }
        self._update_node(node_id, ssh_target_json=json.dumps(payload))

    def _update_node(self, node_id: int, **values: object) -> None:
        with Session(self._engine) as session:
            session.execute(
                update(OpenWorkdNodeRow).where(OpenWorkdNodeRow.id == node_id).values(**values)
            )
            session.commit()

    @staticmethod
    def _usable_token(
        session: Session, token_hash: str, now: datetime
    ) -> OpenWorkdEnrollTokenRow | None:
        token = session.scalars(
            select(OpenWorkdEnrollTokenRow).where(OpenWorkdEnrollTokenRow.token_hash == token_hash)
        ).first()
        if token is None or token.used_at is not None:
            return None
        if _required(token.expires_at) <= now:
            return None
        return token

    @staticmethod
    def _release_revoked_name(session: Session, name: str) -> None:
        """name 列全局唯一;吊销节点占着名字时让位(改名留档),未吊销的交给唯一约束报 409。"""
        holder = session.scalars(
            select(OpenWorkdNodeRow).where(OpenWorkdNodeRow.name == name)
        ).first()
        if holder is not None and holder.revoked_at is not None:
            holder.name = f"{name}{REVOKED_NAME_MARK}{holder.id}"
            session.flush()

    @staticmethod
    def _latest_verdicts(session: Session) -> dict[int, str]:
        # 每节点取 id 最大的评估行:一次查询,避免逐节点 N+1,也不把历史评估全读出
        newest = (
            select(func.max(OpenWorkdAssessmentRow.id))
            .group_by(OpenWorkdAssessmentRow.node_id)
            .scalar_subquery()
        )
        rows = session.execute(
            select(OpenWorkdAssessmentRow.node_id, OpenWorkdAssessmentRow.verdict).where(
                OpenWorkdAssessmentRow.id.in_(newest)
            )
        ).all()
        return {node_id: verdict for node_id, verdict in rows}
