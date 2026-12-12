"""飞书绑定仓储(SQLite/SQLAlchemy)。一期单机器人:save 即替换既有绑定。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import Engine, String, Text, delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Mapped, Session, mapped_column

from infrastructure.db_base import Base
from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.policy import GroupScope


class FeishuBindingRow(Base):
    __tablename__ = "feishu_binding"

    id: Mapped[int] = mapped_column(primary_key=True)
    app_id: Mapped[str] = mapped_column(String(64), unique=True)
    app_secret: Mapped[str] = mapped_column(String(128))
    brand: Mapped[str] = mapped_column(String(16), default="feishu", server_default="feishu")
    owner_open_id: Mapped[str] = mapped_column(String(64))
    bot_open_id: Mapped[str | None] = mapped_column(String(64), default=None)
    tenant_id: Mapped[int | None] = mapped_column(default=None)
    owner_user_id: Mapped[int | None] = mapped_column(default=None)
    group_scope: Mapped[str] = mapped_column(
        String(16), default="everyone", server_default="everyone"
    )
    allowlist_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_at: Mapped[datetime]


def _clean_allowlist(items: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in items:
        item = raw.strip()
        if item:
            seen.setdefault(item)
    return list(seen)


def _to_domain(row: FeishuBindingRow) -> FeishuBinding:
    return FeishuBinding(
        id=row.id,
        app_id=row.app_id,
        app_secret=row.app_secret,
        brand=row.brand,
        owner_open_id=row.owner_open_id,
        bot_open_id=row.bot_open_id,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        group_scope=GroupScope(row.group_scope),
        allowlist=tuple(json.loads(row.allowlist_json)),
        created_at=row.created_at.replace(tzinfo=UTC),
    )


class SqliteFeishuStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        Base.metadata.create_all(engine)

    def get(self) -> FeishuBinding | None:
        with Session(self._engine) as s:
            row = s.scalars(select(FeishuBindingRow).order_by(FeishuBindingRow.id.desc())).first()
            return _to_domain(row) if row else None

    def save(
        self,
        *,
        app_id: str,
        app_secret: str,
        brand: str,
        owner_open_id: str,
        tenant_id: int | None,
        owner_user_id: int | None,
    ) -> FeishuBinding:
        with Session(self._engine) as s:
            s.execute(delete(FeishuBindingRow))
            row = FeishuBindingRow(
                app_id=app_id,
                app_secret=app_secret,
                brand=brand,
                owner_open_id=owner_open_id,
                tenant_id=tenant_id,
                owner_user_id=owner_user_id,
                created_at=datetime.now(UTC).replace(tzinfo=None),
            )
            s.add(row)
            s.commit()
            return _to_domain(row)

    def update_policy(self, scope: GroupScope, allowlist: list[str]) -> FeishuBinding | None:
        with Session(self._engine) as s:
            row = s.scalars(select(FeishuBindingRow).order_by(FeishuBindingRow.id.desc())).first()
            if row is None:
                return None
            row.group_scope = scope.value
            row.allowlist_json = json.dumps(_clean_allowlist(allowlist), ensure_ascii=False)
            s.commit()
            return _to_domain(row)

    def set_bot_open_id(self, open_id: str) -> None:
        with Session(self._engine) as s:
            row = s.scalars(select(FeishuBindingRow).order_by(FeishuBindingRow.id.desc())).first()
            if row is not None:
                row.bot_open_id = open_id
                s.commit()

    def delete(self) -> bool:
        with Session(self._engine) as s:
            n = cast("CursorResult[Any]", s.execute(delete(FeishuBindingRow))).rowcount
            s.commit()
            return bool(n)
