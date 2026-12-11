"""ensure_project_dir 用例(2026-12-11 实报修复:创建远端项目即建目录)。

- 在线 + 白名单内:发出 fs.mkdir(路径=规范化 cwd),返回规范化路径
- 离线:人话 NodeOffline(建目录做不了,提示先恢复连接)
- 白名单外/未上报:沿用 placement 校验的既有异常
"""
from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from open_workd_fakes import FakeRegistry
from sqlalchemy import text

from infrastructure.db import make_engine
from modules.open_workd.application.open_workd_service import OpenWorkdService
from modules.open_workd.domain.node import CwdNotAllowed, WorkDirsUnavailable
from modules.open_workd.infrastructure.open_workd_store import SqliteOpenWorkdStore


def _insert_node(
    tmp_path: Path, node_id: int, name: str, work_dirs: str | None
) -> SqliteOpenWorkdStore:
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    store = SqliteOpenWorkdStore(engine)
    with engine.begin() as conn:
        cols = "id, name, public_key, state, created_at, label, work_dirs_json"
        conn.execute(text(
            f"INSERT INTO open_workd_node ({cols})"
            " VALUES (:id, :name, 'pk', 'ready', :now, 'remote', :wd)"
        ), {"id": node_id, "name": name, "now": datetime.now(UTC), "wd": work_dirs})
    return store


def make_service(
    tmp_path: Path, *, online: bool = True
) -> tuple[OpenWorkdService, FakeRegistry]:
    store = _insert_node(tmp_path, 1, "bj", '["/root/workspace"]')
    registry = FakeRegistry()
    registry.online = online
    return OpenWorkdService(store, registry), registry


async def test_在线且白名单内_发mkdir并返回规范化路径(tmp_path: Path) -> None:
    service, registry = make_service(tmp_path)
    normalized = await service.ensure_project_dir(1, "/root/workspace/ceshi01")
    assert normalized == "/root/workspace/ceshi01"
    assert registry.requests == [(1, "fs.mkdir", {"path": "/root/workspace/ceshi01"})]


async def test_离线_照旧创建但跳过建目录_不发RPC(tmp_path: Path) -> None:
    """离线语义(既有特性):白名单在库即通过,只是没有 mkdir 的机会。"""
    service, registry = make_service(tmp_path, online=False)
    normalized = await service.ensure_project_dir(1, "/root/workspace/x")
    assert normalized == "/root/workspace/x"
    assert registry.requests == []


async def test_白名单外_沿用placement异常(tmp_path: Path) -> None:
    service, registry = make_service(tmp_path)
    with pytest.raises(CwdNotAllowed):
        await service.ensure_project_dir(1, "/etc/oops")
    assert registry.requests == []


async def test_从未上报workdirs_提示先配置(tmp_path: Path) -> None:
    store = _insert_node(tmp_path, 2, "bare", None)
    service = OpenWorkdService(store, FakeRegistry())
    with pytest.raises(WorkDirsUnavailable):
        await service.ensure_project_dir(2, "/any/where")


# ------------------------------------------------- resolve_project_cwd 自动拼
async def test_cwd缺省_用第一个workdir拼slug(tmp_path: Path) -> None:
    service, _registry = make_service(tmp_path)
    assert service.resolve_project_cwd(1, None, "my-shop") == "/root/workspace/my-shop"
    assert service.resolve_project_cwd(1, "  ", "my-shop") == "/root/workspace/my-shop"


async def test_cwd相对路径_自动补全到workdir下(tmp_path: Path) -> None:
    service, _registry = make_service(tmp_path)
    assert service.resolve_project_cwd(1, "my-shop", "别的也行") == (
        "/root/workspace/my-shop")


async def test_cwd绝对路径_原样返回(tmp_path: Path) -> None:
    service, _registry = make_service(tmp_path)
    assert service.resolve_project_cwd(1, "/root/workspace/deep/nest", "s") == (
        "/root/workspace/deep/nest")
