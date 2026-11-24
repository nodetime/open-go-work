"""infrastructure 单测:平台站点 MCP server(B 控制面,ADR-013)。

SiteService 全部注入 fake(§0 签名),不 import A 侧真身;经 FastMCP
call_tool 直调工具,断言参数透传与返回 JSON 文本;另有一条 FastAPI
挂载冒烟(streamable HTTP 路由必须活着)。
"""
from __future__ import annotations

import dataclasses
import json
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from modules.mcp.infrastructure.site_tools import create_site_mcp


@dataclasses.dataclass(frozen=True, slots=True)
class FakeSite:
    """§0 domain.Site 的测试替身。"""

    id: int
    project_id: int
    name: str
    dir: str
    cmd: str
    port: int | None
    status: str
    created_at: str = ""
    updated_at: str = ""
    last_probe_at: str = ""
    probe_ok: bool | None = None


class FakeSiteError(Exception):
    """§0 SiteError 族的测试替身(消息按用户可读口径写)。"""


class FakeSiteService:
    """SiteService fake(§0 签名):内存表 + 调用记录。"""

    def __init__(self, sites: list[FakeSite] | None = None,
                 error: Exception | None = None,
                 probes: list[tuple[int, str, bool]] | None = None) -> None:
        self.sites = list(sites or [])
        self.calls: list[tuple] = []
        self.error = error
        self.probes = list(probes or [])

    def _note(self, op: str, *args: object) -> None:
        self.calls.append((op, *args))
        if self.error is not None:
            raise self.error

    def publish(self, project_id: int, name: str, dir: str, cmd: str,
                port: int | None = None) -> FakeSite:
        self._note("publish", project_id, name, dir, cmd, port)
        s = FakeSite(id=len(self.sites) + 1, project_id=project_id, name=name,
                     dir=dir, cmd=cmd,
                     port=port if port is not None else 4700,
                     status="running", probe_ok=True)
        self.sites.append(s)
        return s

    def pause(self, project_id: int, name: str) -> FakeSite:
        self._note("pause", project_id, name)
        return self._find(project_id, name, "paused")

    def resume(self, project_id: int, name: str) -> FakeSite:
        self._note("resume", project_id, name)
        return self._find(project_id, name, "running")

    def delete(self, project_id: int, name: str) -> None:
        self._note("delete", project_id, name)
        self.sites = [s for s in self.sites
                      if not (s.project_id == project_id and s.name == name)]

    def list(self, project_id: int) -> list[FakeSite]:
        self.calls.append(("list", project_id))
        return [s for s in self.sites if s.project_id == project_id]

    def probe_all(self) -> list[tuple[int, str, bool]]:
        self.calls.append(("probe_all",))
        return list(self.probes)

    def _find(self, project_id: int, name: str, status: str) -> FakeSite:
        for i, s in enumerate(self.sites):
            if s.project_id == project_id and s.name == name:
                self.sites[i] = dataclasses.replace(s, status=status)
                return self.sites[i]
        raise FakeSiteError(f"站点「{name}」不存在")


def _text(result: Any) -> str:
    """call_tool 返回里抽文本((blocks, structured) 元组 / 块序列 / dict 兼容)。"""
    if isinstance(result, tuple):
        result = result[0]
    if isinstance(result, dict):
        return json.dumps(result, ensure_ascii=False)
    return "\n".join(
        t for t in (getattr(b, "text", "") for b in result) if t)


def _payload(result: Any) -> dict:
    return json.loads(_text(result))


async def test_六件工具全注册且schema带project_id():
    mcp = create_site_mcp(FakeSiteService())
    tools = {t.name: t for t in await mcp.list_tools()}
    assert set(tools) == {
        "site_publish", "site_pause", "site_resume",
        "site_delete", "site_list", "site_probe",
    }
    for name, t in tools.items():
        props = (t.inputSchema or {}).get("properties", {})
        assert "project_id" in props, f"{name} 缺 project_id"


async def test_site_publish_参数透传且返回站点JSON():
    svc = FakeSiteService()
    mcp = create_site_mcp(svc, base_url="http://10.0.0.2")
    p = _payload(await mcp.call_tool("site_publish", {
        "project_id": 7, "name": "web", "dir": ".",
        "cmd": "node index.js", "port": 4705,
    }))
    assert svc.calls == [("publish", 7, "web", ".", "node index.js", 4705)]
    assert p["ok"] is True
    assert p["site"]["name"] == "web" and p["site"]["port"] == 4705
    assert p["url"] == "http://10.0.0.2:4705"


async def test_site_publish_缺省端口由平台分配():
    svc = FakeSiteService()
    mcp = create_site_mcp(svc)
    p = _payload(await mcp.call_tool("site_publish", {
        "project_id": 1, "name": "api", "dir": "api", "cmd": "python main.py",
    }))
    assert svc.calls == [("publish", 1, "api", "api", "python main.py", None)]
    assert p["site"]["port"] == 4700  # fake 的分配结果


async def test_site_publish_失败回错误不抛穿():
    svc = FakeSiteService(error=FakeSiteError("端口 4701 已被项目 2 的「api」占用"))
    mcp = create_site_mcp(svc)
    p = _payload(await mcp.call_tool("site_publish", {
        "project_id": 1, "name": "x", "dir": ".", "cmd": "y",
    }))
    assert p["ok"] is False
    assert "占用" in p["error"]


async def test_site_pause_resume_delete_透传():
    svc = FakeSiteService([FakeSite(id=1, project_id=7, name="web", dir=".",
                                    cmd="node i", port=4701, status="running")])
    mcp = create_site_mcp(svc)
    assert _payload(await mcp.call_tool(
        "site_pause", {"project_id": 7, "name": "web"}))["site"]["status"] == "paused"
    assert _payload(await mcp.call_tool(
        "site_resume", {"project_id": 7, "name": "web"}))["site"]["status"] == "running"
    assert _payload(await mcp.call_tool(
        "site_delete", {"project_id": 7, "name": "web"}))["deleted"] == "web"
    assert svc.calls == [("pause", 7, "web"), ("resume", 7, "web"),
                         ("delete", 7, "web")]
    assert svc.sites == []


async def test_site_list_按项目过滤():
    svc = FakeSiteService([
        FakeSite(id=1, project_id=7, name="web", dir=".", cmd="node i",
                 port=4701, status="running", probe_ok=True),
        FakeSite(id=2, project_id=8, name="other", dir=".", cmd="x",
                 port=4702, status="paused"),
    ])
    mcp = create_site_mcp(svc)
    p = _payload(await mcp.call_tool("site_list", {"project_id": 7}))
    assert p["ok"] is True and p["count"] == 1
    assert p["sites"][0]["name"] == "web"


async def test_site_probe_按项目过滤探活结果():
    svc = FakeSiteService(probes=[(7, "web", True), (8, "api", False)])
    mcp = create_site_mcp(svc)
    p = _payload(await mcp.call_tool("site_probe", {"project_id": 7}))
    assert p["ok"] is True
    assert p["probes"] == [{"name": "web", "ok": True}]


def test_挂载FastAPI的冒烟_initialize握手可达():
    """按模块 docstring 的挂载配方走一遍:mount + lifespan 串接 + 真实握手。"""
    from contextlib import asynccontextmanager

    mcp_app = create_site_mcp(FakeSiteService()).streamable_http_app()

    @asynccontextmanager
    async def lifespan(app):
        # mount 不跑子应用 lifespan,不串接则请求 500(实案见 docstring)
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    app = FastAPI(lifespan=lifespan)
    app.mount("/mcp", mcp_app)
    with TestClient(app) as client:
        r = client.post(
            "/mcp/",
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                  "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                             "clientInfo": {"name": "smoke", "version": "0"}}},
            headers={"Accept": "application/json, text/event-stream"},
        )
        assert r.status_code == 200, r.text[:200]
        assert "serverInfo" in r.text
