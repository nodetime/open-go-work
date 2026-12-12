"""钉钉绑定仓储(SQLite/SQLAlchemy)。一期单机器人:save 即替换既有绑定。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import Engine, String, Text, delete, select
from sqlalchemy.engine import CursorResult
from sqlalchemy.orm import Mapped, Session, mapped_column

from infrastructure.db_base import Base
from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.policy import GroupScope


class DingtalkBindingRow(Base):
    __tablename__ = "dingtalk_binding"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_id: Mapped[str] = mapped_column(String(64), unique=True)
    client_secret: Mapped[str] = mapped_column(String(128))
    tenant_id: Mapped[int | None] = mapped_column(default=None)
    owner_user_id: Mapped[int | None] = mapped_column(default=None)
    group_scope: Mapped[str] = mapped_column(
        String(16), default="everyone", server_default="everyone"
    )
    allowlist_json: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_at: Mapped[datetime]


def _clean(items: list[str]) -> list[str]:
    seen: dict[str, None] = {}
    for raw in items:
        item = raw.strip()
        if item:
            seen.setdefault(item)
    return list(seen)


def _to_domain(row: DingtalkBindingRow) -> DingtalkBinding:
    return DingtalkBinding(
        id=row.id,
        client_id=row.client_id,
        client_secret=row.client_secret,
        tenant_id=row.tenant_id,
        owner_user_id=row.owner_user_id,
        group_scope=GroupScope(row.group_scope),
        allowlist=tuple(json.loads(row.allowlist_json)),
        created_at=row.created_at.replace(tzinfo=UTC),
    )


class SqliteDingtalkStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        Base.metadata.create_all(engine)

    def get(self) -> DingtalkBinding | None:
        with Session(self._engine) as s:
            row = s.scalars(
                select(DingtalkBindingRow).order_by(DingtalkBindingRow.id.desc())
            ).first()
            return _to_domain(row) if row else None

    def save(
        self,
        *,
        client_id: str,
        client_secret: str,
        tenant_id: int | None,
        owner_user_id: int | None,
    ) -> DingtalkBinding:
        with Session(self._engine) as s:
            s.execute(delete(DingtalkBindingRow))
            row = DingtalkBindingRow(
                client_id=client_id,
                client_secret=client_secret,
                tenant_id=tenant_id,
                owner_user_id=owner_user_id,
                created_at=datetime.now(UTC).replace(tzinfo=None),
            )
            s.add(row)
            s.commit()
            return _to_domain(row)

    def update_policy(self, scope: GroupScope, allowlist: list[str]) -> DingtalkBinding | None:
        with Session(self._engine) as s:
            row = s.scalars(
                select(DingtalkBindingRow).order_by(DingtalkBindingRow.id.desc())
            ).first()
            if row is None:
                return None
            row.group_scope = scope.value
            row.allowlist_json = json.dumps(_clean(allowlist), ensure_ascii=False)
            s.commit()
            return _to_domain(row)

    def delete(self) -> bool:
        with Session(self._engine) as s:
            n = cast("CursorResult[Any]", s.execute(delete(DingtalkBindingRow))).rowcount
            s.commit()
            return bool(n)
