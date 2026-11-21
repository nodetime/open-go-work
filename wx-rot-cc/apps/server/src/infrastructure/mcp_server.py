"""平台级站点 MCP server(ADR-013 控制面三层之一,B 侧产出)。

工厂 create_site_mcp(site_service, base_url="") 产出 FastMCP 实例,
工具六件(site_publish / site_pause / site_resume / site_delete /
site_list / site_probe)一律带 project_id;返回结构化 JSON 文本
(ok/error + 数据),站点错误(SiteError 族)转错误文本不抛穿。

挂载方法(主会话合并阶段在 src/main.py 执行,B 不接线;已按 mcp 1.30
实测,三处坑:子应用 lifespan、端点子路径、Host 校验——配方如下):

    from contextlib import asynccontextmanager
    from infrastructure.mcp_server import create_site_mcp

    mcp_app = create_site_mcp(
        app.state.site_service, base_url=站点对外前缀).streamable_http_app()

    @asynccontextmanager
    async def _lifespan(app):
        # app.mount 不跑子应用 lifespan,不串接则请求 500(Task group 未初始化)
        async with mcp_app.router.lifespan_context(mcp_app):
            yield

    app = FastAPI(lifespan=_lifespan, ...)  # 现有 FastAPI(...) 补 lifespan 参数
    app.mount("/mcp", mcp_app)

端点:/mcp/(streamable HTTP;子路径已在工厂内设为 "/",默认 "/mcp"
会拼成 /mcp/mcp)。鉴权:mount 的子应用不继承平台中间件,须给 /mcp
前缀套 X-Admin-Key 校验(照抄 routes._admin 语义的 ASGI 中间件),
与平台一致;公网部署不得裸挂。工厂已显式关掉 DNS-rebinding 的
Host/Origin 校验(平台按 LAN ip 暴露,allowlist 会误伤;鉴权由
上面的 X-Admin-Key 兜底)。
"""
from __future__ import annotations

import builtins
import dataclasses
import json
from typing import Any, Protocol

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

__all__ = ["create_site_mcp"]


class _SiteOps(Protocol):
    """站点服务端口(ADR-013 §0 契约;真身 application/site_service.py,
    由组装根注入,本模块只认协议不认实现)。"""

    def publish(
        self, project_id: int, name: str, dir: str, cmd: str,
        port: int | None = None,
    ) -> Any: ...

    def pause(self, project_id: int, name: str) -> Any: ...

    def resume(self, project_id: int, name: str) -> Any: ...

    def delete(self, project_id: int, name: str) -> object: ...

    # 注解用 builtins.list:类内 def list 会遮蔽内建,mypy 对后续
    # list[...] 注解会误判成方法类型(实案)
    def list(self, project_id: int) -> builtins.list[Any]: ...

    def probe_all(self) -> builtins.list[tuple[int, str, bool]]: ...


def _site_dict(site: Any) -> dict[str, Any]:
    """Site(冻结 dataclass,§0 契约)→ 纯 dict;非 dataclass 兜底取字段。"""
    try:
        return dataclasses.asdict(site)
    except TypeError:
        keys = ("id", "project_id", "name", "dir", "cmd", "port", "status",
                "created_at", "updated_at", "last_probe_at", "probe_ok")
        return {k: getattr(site, k, None) for k in keys}


def _ok(payload: dict[str, Any]) -> str:
    return json.dumps({"ok": True, **payload}, ensure_ascii=False)


def _err(message: str) -> str:
    return json.dumps({"ok": False, "error": message}, ensure_ascii=False)


def create_site_mcp(site_service: _SiteOps, base_url: str = "") -> FastMCP:
    """工厂:注入 SiteService(§0 签名)产出可 mount 的 FastMCP。

    base_url 是站点对外前缀(如 http://10.0.0.2);给出则发布/恢复结果
    附带完整 URL,缺省回环地址兜底(AI 调用方通常在同机)。
    """
    mcp = FastMCP(
        "wxrot-sites",
        # 挂载在 /mcp 下时端点即 /mcp/(默认子路径 "/mcp" 会拼成 /mcp/mcp)
        streamable_http_path="/",
        # Host/Origin 校验关:平台按 LAN ip 暴露,localhost allowlist 必误伤;
        # 防护职责交给挂载侧的 X-Admin-Key(见模块 docstring)
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=False),
    )

    def _url(port: Any) -> str | None:
        if not port:
            return None
        return f"{base_url.rstrip('/') or 'http://127.0.0.1'}:{port}"

    @mcp.tool()
    def site_publish(
        project_id: int, name: str, dir: str, cmd: str,
        port: int | None = None,
    ) -> str:
        """发布项目站点为临时服务(端口段 4700-4799,每项目配额 3 个)。

        Args:
            project_id: 目标项目 id。
            name: 站点名(英文/数字,项目内唯一)。
            dir: 相对项目根的服务目录。
            cmd: 启动命令原文(如 node index.js)。
            port: 期望端口(4700-4799);缺省由平台分配。
        """
        try:
            site = site_service.publish(project_id, name, dir, cmd, port)
        except Exception as e:  # SiteError 族 → 错误文本,不让 MCP 会话炸
            return _err(str(e))
        return _ok({"site": _site_dict(site), "url": _url(site.port)})

    @mcp.tool()
    def site_pause(project_id: int, name: str) -> str:
        """暂停站点:停服务保声明,端口保留登记防抢占。

        Args:
            project_id: 目标项目 id。
            name: 站点名。
        """
        try:
            site = site_service.pause(project_id, name)
        except Exception as e:
            return _err(str(e))
        return _ok({"site": _site_dict(site)})

    @mcp.tool()
    def site_resume(project_id: int, name: str) -> str:
        """恢复站点:同端口重启并探活。

        Args:
            project_id: 目标项目 id。
            name: 站点名。
        """
        try:
            site = site_service.resume(project_id, name)
        except Exception as e:
            return _err(str(e))
        return _ok({"site": _site_dict(site), "url": _url(site.port)})

    @mcp.tool()
    def site_delete(project_id: int, name: str) -> str:
        """删除站点:停进程 + 回收端口登记 + 删声明(全链清,不可恢复)。

        Args:
            project_id: 目标项目 id。
            name: 站点名。
        """
        try:
            site_service.delete(project_id, name)
        except Exception as e:
            return _err(str(e))
        return _ok({"deleted": name})

    @mcp.tool()
    def site_list(project_id: int) -> str:
        """列出项目全部站点(状态/端口/命令/探活)。

        Args:
            project_id: 目标项目 id。
        """
        try:
            sites = site_service.list(project_id)
        except Exception as e:
            return _err(str(e))
        return _ok({"sites": [_site_dict(s) for s in sites],
                    "count": len(sites)})

    @mcp.tool()
    def site_probe(project_id: int) -> str:
        """触发一轮全量探活,返回本项目的探活结果(连续 3 败置 dead)。

        Args:
            project_id: 目标项目 id。
        """
        try:
            results = site_service.probe_all()
        except Exception as e:
            return _err(str(e))
        probes = [
            {"name": n, "ok": ok}
            for pid, n, ok in results if pid == project_id
        ]
        return _ok({"probes": probes, "count": len(probes)})

    return mcp
