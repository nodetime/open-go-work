"""平台级端口登记仓储(2026-11-23 自 infrastructure/repositories.py 迁入
site 域;表注册挂全仓单源 Base(infrastructure/db_base.py,2026-11-23 抽出解环);
alembic env.py 同源收 metadata)。"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Engine, String, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from domain.timeutil import to_display
from infrastructure.db_base import Base
from modules.site.domain.ports import PortRegistry as _PortRegistryPort  # noqa: F401
from modules.site.domain.site import PortEntry


class PortRegistryRow(Base):
    """平台级端口登记(ADR-013 §3.1):port 全局唯一 = 仲裁依据。

    4700-4799 段的中心真源:发布仲裁先查它(精确到占用者),再实测系统 bind。
    released 行留档不删(审计可溯),再登记时覆写。
    """

    __tablename__ = "port_registry"

    port: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    project_id: Mapped[int] = mapped_column(index=True)
    site_name: Mapped[str] = mapped_column(String(64))
    bind_ip: Mapped[str] = mapped_column(String(64), default="0.0.0.0")
    # status: running/paused/dead/released
    status: Mapped[str] = mapped_column(String(16), default="running")
    registered_at: Mapped[datetime] = mapped_column(default=lambda: datetime.now(UTC))
    last_probe_at: Mapped[datetime | None] = mapped_column(default=None)
    probe_ok: Mapped[bool | None] = mapped_column(default=None)


class SqlitePortRegistry:
    """PortRegistry 端口的 SQLite 实现:发布仲裁两查的第一查 + 全局登记页数据源。"""

    def __init__(self, engine: Engine) -> None:
        Base.metadata.create_all(engine)
        self._engine = engine

    def lookup(self, port: int) -> PortEntry | None:
        with Session(self._engine) as session:
            row = session.get(PortRegistryRow, port)
        return self._to_domain(row) if row else None

    def register(self, port: int, project_id: int, site_name: str,
                 bind_ip: str = "0.0.0.0") -> bool:
        """占港:被活跃登记(running/paused/dead)占用返回 False;released 视为
        可回收——覆写再登记,探活痕迹一并清零(新占用者不继承旧状态)。"""
        with Session(self._engine) as session:
            row = session.get(PortRegistryRow, port)
            if row is not None and row.status != "released":
                return False
            now = datetime.now(UTC)
            if row is None:
                session.add(PortRegistryRow(
                    port=port, project_id=project_id, site_name=site_name,
                    bind_ip=bind_ip, status="running", registered_at=now,
                ))
            else:
                row.project_id, row.site_name, row.bind_ip = project_id, site_name, bind_ip
                row.status, row.registered_at = "running", now
                row.last_probe_at, row.probe_ok = None, None
            session.commit()
            return True

    def set_status(self, port: int, status: str) -> bool:
        """登记状态随迁(pause→paused / resume→running / 探活判死→dead)。"""
        with Session(self._engine) as session:
            row = session.get(PortRegistryRow, port)
            if row is None:
                return False
            row.status = status
            session.commit()
            return True

    def set_probe(self, port: int, *, ok: bool) -> None:
        """探活结果双写的平台级一份(项目级在 site.db,双写互不兜底)。"""
        with Session(self._engine) as session:
            row = session.get(PortRegistryRow, port)
            if row is not None:
                row.probe_ok = ok
                row.last_probe_at = datetime.now(UTC)
                session.commit()

    def release(self, port: int) -> bool:
        """释放:置 released 留档,端口即可再登记(仅 resume 恢复路径还在用)。"""
        with Session(self._engine) as session:
            row = session.get(PortRegistryRow, port)
            if row is None:
                return False
            row.status = "released"
            session.commit()
            return True

    def remove(self, port: int) -> bool:
        """物理删行:站点删除的同步语义——全局列表(=list_all)立即消失。

        2026-12-04 用户拍板双向真删:原「released 留档」让项目删站后
        全局站点页一直显示,是同步 bug 的根因;留档语义废弃。
        """
        with Session(self._engine) as session:
            row = session.get(PortRegistryRow, port)
            if row is None:
                return False
            session.delete(row)
            session.commit()
            return True

    def list_all(self) -> list[PortEntry]:
        with Session(self._engine) as session:
            rows = session.scalars(
                select(PortRegistryRow).order_by(PortRegistryRow.port)
            ).all()
        return [self._to_domain(r) for r in rows]

    @staticmethod
    def _to_domain(r: PortRegistryRow) -> PortEntry:
        return PortEntry(
            port=r.port, project_id=r.project_id, site_name=r.site_name,
            bind_ip=r.bind_ip, status=r.status,
            # 时区纪律:出界面 ISO 带偏移(前端 new Date 可靠)
            registered_at=to_display(r.registered_at, "%Y-%m-%dT%H:%M:%S+08:00") or "",
            last_probe_at=to_display(r.last_probe_at, "%Y-%m-%dT%H:%M:%S+08:00") or "",
            probe_ok=r.probe_ok,
        )
