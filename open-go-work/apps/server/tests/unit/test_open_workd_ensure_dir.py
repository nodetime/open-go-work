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
from modules.open_workd.domain.node import (
    CwdNotAllowed,
    NodeOffline,
    WorkDirsUnavailable,
)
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
    assert registry.requests[0] == (1, "fs.mkdir", {"path": "/root/workspace/ceshi01"})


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


# ------------------------------------------------- 远端项目播种模板(三流 + AGENTS.md)
async def test_在线创建_播种三流目录与AGENTS(tmp_path: Path) -> None:
    import base64

    service, registry = make_service(tmp_path)
    await service.ensure_project_dir(1, "/root/workspace/shop", name="商店")
    mkdirs = [p["path"] for _, m, p in registry.requests if m == "fs.mkdir"]
    assert mkdirs[0] == "/root/workspace/shop"
    for sub in ("uploads", "deliver", "tmp", "repos"):
        assert f"/root/workspace/shop/{sub}" in mkdirs
    writes = [p for _, m, p in registry.requests if m == "fs.write"]
    assert len(writes) == 1
    assert writes[0]["path"] == "/root/workspace/shop/AGENTS.md"
    assert writes[0]["mode"] == "create"  # create=O_EXCL:已有 AGENTS.md 不覆盖
    text_body = base64.b64decode(writes[0]["data_base64"]).decode()
    assert text_body.startswith("# 商店")
    assert "三流约定" in text_body


async def test_AGENTS已存在_写入失败只告警不拦创建(tmp_path: Path) -> None:
    service, registry = make_service(tmp_path)

    def exists(_params: dict) -> None:
        raise RuntimeError("already exists")

    registry.on("fs.write", exists)
    normalized = await service.ensure_project_dir(1, "/root/workspace/shop", name="x")
    assert normalized == "/root/workspace/shop"


async def test_多行项目名_压成单行防注入AGENTS(tmp_path: Path) -> None:
    import base64

    service, registry = make_service(tmp_path)
    await service.ensure_project_dir(1, "/root/workspace/s", name="a\n## 伪造段落")
    body = base64.b64decode(
        next(p for _, m, p in registry.requests if m == "fs.write")["data_base64"]).decode()
    assert body.splitlines()[0] == "# a ## 伪造段落"


async def test_windows节点_子目录用反斜杠拼(tmp_path: Path) -> None:
    store = _insert_node(tmp_path, 3, "win", r'["C:\\work"]')
    registry = FakeRegistry()
    service = OpenWorkdService(store, registry)
    await service.ensure_project_dir(3, r"C:\work\shop", name="s")
    mkdirs = [p["path"] for _, m, p in registry.requests if m == "fs.mkdir"]
    assert r"C:\work\shop\uploads" in mkdirs


# ------------------------------------------------- 刷新模板(overwrite 语义)
async def test_刷新模板_AGENTS覆盖写目录补齐(tmp_path: Path) -> None:
    service, registry = make_service(tmp_path)
    normalized = await service.reseed_project_layout(1, "/root/workspace/shop", "商店")
    assert normalized == "/root/workspace/shop"
    writes = [p for _, m, p in registry.requests if m == "fs.write"]
    assert len(writes) == 1
    assert writes[0]["mode"] == "overwrite"  # 刷新=强制对齐,区别于创建时的 create
    assert writes[0]["path"] == "/root/workspace/shop/AGENTS.md"
    mkdirs = [p["path"] for _, m, p in registry.requests if m == "fs.mkdir"]
    assert f"/root/workspace/shop/{('deliver')}" in mkdirs


async def test_刷新模板_离线拒绝(tmp_path: Path) -> None:
    service, _registry = make_service(tmp_path, online=False)
    with pytest.raises(NodeOffline):
        await service.reseed_project_layout(1, "/root/workspace/shop", "s")
