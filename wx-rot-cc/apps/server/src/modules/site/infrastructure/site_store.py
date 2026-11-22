"""项目级站点声明库:sites/site.db(ADR-013 双层元数据的自治层)。

每个项目一个独立 SQLite 文件,落在 <项目>/sites/site.db——AI 程序(CC)
不经平台 API 直接读写声明(声明自治),执行发布才经平台仲裁。
表结构照 ADR §3.1 并补 project_id 列(行自描述,list_of 过滤契约依赖它);
时间列存北京时区 ISO 文本——AI 程序直读也能看懂,出界面零转换。
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import Engine, Integer, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from modules.site.domain.site import Site
from domain.timeutil import now_utc, to_display

_FMT = "%Y-%m-%dT%H:%M:%S+08:00"


class _SiteBase(DeclarativeBase):
    """项目站点库独立 Base:自成一族,与平台库(repositories)不掺表。"""


class SiteRow(_SiteBase):
    __tablename__ = "sites"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    project_id: Mapped[int] = mapped_column(Integer, index=True, default=0)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    dir: Mapped[str] = mapped_column(String(256))
    cmd: Mapped[str] = mapped_column(Text)
    port: Mapped[int | None] = mapped_column(Integer, default=None)
    status: Mapped[str] = mapped_column(String(16), default="registered")
    created_at: Mapped[str] = mapped_column(String(32), default="")
    updated_at: Mapped[str] = mapped_column(String(32), default="")
    last_probe_at: Mapped[str] = mapped_column(String(32), default="")
    probe_ok: Mapped[int | None] = mapped_column(default=None)


def _now() -> str:
    return to_display(now_utc(), _FMT) or ""


class SqliteSiteStore:
    """SiteStore 端口实现:per-project engine,声明增删改查直落项目库。"""

    def __init__(self, engine: Engine) -> None:
        _SiteBase.metadata.create_all(engine)
        self._engine = engine

    @classmethod
    def for_project(cls, cwd: str | Path) -> SqliteSiteStore:
        """项目级库工厂:<项目>/sites/site.db(sites/ 目录幂等建,ADR-002 第四条流)。"""
        root = Path(cwd) / "sites"
        root.mkdir(parents=True, exist_ok=True)
        engine = create_engine(
            f"sqlite:///{root / 'site.db'}", connect_args={"check_same_thread": False}
        )
        return cls(engine)

    # ---- 声明 CRUD ----
    def upsert(self, site: Site) -> Site:
        """同名更新(dir/cmd/port/status 覆写),首插记 created_at;updated_at 每次刷新。"""
        now = _now()
        with Session(self._engine) as s:
            row = s.scalars(select(SiteRow).where(SiteRow.name == site.name)).first()
            if row is None:
                row = SiteRow(
                    project_id=site.project_id, name=site.name, dir=site.dir,
                    cmd=site.cmd, port=site.port, status=site.status,
                    created_at=now, updated_at=now,
                )
                s.add(row)
            else:
                row.project_id = site.project_id
                row.dir, row.cmd = site.dir, site.cmd
                row.port, row.status = site.port, site.status
                row.updated_at = now
            s.commit()
            return self._to_domain(row)

    def get(self, project_id: int, name: str) -> Site | None:
        with Session(self._engine) as s:
            row = s.scalars(
                select(SiteRow).where(
                    SiteRow.project_id == project_id, SiteRow.name == name)
            ).first()
        return self._to_domain(row) if row else None

    def list_of(self, project_id: int) -> list[Site]:
        with Session(self._engine) as s:
            rows = s.scalars(
                select(SiteRow).where(SiteRow.project_id == project_id)
                .order_by(SiteRow.name)
            ).all()
        return [self._to_domain(r) for r in rows]

    def set_status(self, project_id: int, name: str, status: str) -> Site | None:
        """状态机迁移落库(registered/running/paused/failed/dead);无行返回 None。"""
        with Session(self._engine) as s:
            row = s.scalars(
                select(SiteRow).where(
                    SiteRow.project_id == project_id, SiteRow.name == name)
            ).first()
            if row is None:
                return None
            row.status = status
            row.updated_at = _now()
            s.commit()
            return self._to_domain(row)

    def set_probe(self, project_id: int, name: str, *, ok: bool) -> Site | None:
        """探活结果落库:probe_ok + last_probe_at(项目级表的一份,双写之一)。"""
        with Session(self._engine) as s:
            row = s.scalars(
                select(SiteRow).where(
                    SiteRow.project_id == project_id, SiteRow.name == name)
            ).first()
            if row is None:
                return None
            row.probe_ok = 1 if ok else 0
            row.last_probe_at = _now()
            s.commit()
            return self._to_domain(row)

    def delete(self, project_id: int, name: str) -> bool:
        with Session(self._engine) as s:
            row = s.scalars(
                select(SiteRow).where(
                    SiteRow.project_id == project_id, SiteRow.name == name)
            ).first()
            if row is None:
                return False
            s.delete(row)
            s.commit()
            return True

    @staticmethod
    def _to_domain(r: SiteRow) -> Site:
        return Site(
            id=r.id, project_id=r.project_id, name=r.name, dir=r.dir, cmd=r.cmd,
            port=r.port, status=r.status, created_at=r.created_at,
            updated_at=r.updated_at, last_probe_at=r.last_probe_at,
            probe_ok=None if r.probe_ok is None else bool(r.probe_ok),
        )
