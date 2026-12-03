"""site 域路由:项目站点六路由 + 全局端口登记两路由。

(2026-11-23 自 api/routes.py 站点段迁出;行为零变化。)
清单逻辑在 application/site_service;本层只做鉴权(api/auth 共享原语)、
错误映射与响应整形。路由前缀与路径不变,前端零感知。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from api.auth import require_admin
from api.schemas import PortRegistryItem, SiteCreateIn, SiteItem
from modules.site.application.site_service import SiteService
from modules.site.domain.site import (
    Site,
    SiteError,
    SiteNotFound,
    SitePortConflict,
    SiteQuotaExceeded,
)

router = APIRouter()


def _admin(request: Request) -> None:
    require_admin(request)


def _site_service(request: Request) -> SiteService:
    svc = getattr(request.app.state, "site_service", None)
    if svc is None:
        raise HTTPException(503, "站点能力未装配")
    return svc


def _site_error(e: SiteError) -> HTTPException:
    """SiteError 族 → HTTP:冲突/配额 409(端口冲突带占用者),不存在 404,其余 422。"""
    if isinstance(e, SitePortConflict):
        return HTTPException(409, f"端口冲突:{e.occupied_by}")
    if isinstance(e, SiteQuotaExceeded):
        return HTTPException(409, str(e))
    if isinstance(e, SiteNotFound):
        return HTTPException(404, str(e))
    return HTTPException(422, str(e))


def _site_item(s: Site) -> SiteItem:
    return SiteItem(
        id=s.id, project_id=s.project_id, name=s.name, dir=s.dir, cmd=s.cmd,
        port=s.port, status=s.status, created_at=s.created_at,
        updated_at=s.updated_at, last_probe_at=s.last_probe_at, probe_ok=s.probe_ok,
    )


@router.get("/api/projects/{project_id}/sites", response_model=list[SiteItem])
async def sites_list(request: Request, project_id: int) -> list[SiteItem]:
    """项目站点列表(项目站点卡片数据源):声明 + 运行态 + 探活。"""
    _admin(request)
    try:
        return [_site_item(s) for s in _site_service(request).list(project_id)]
    except SiteError as e:
        raise _site_error(e) from e


@router.post("/api/projects/{project_id}/sites", response_model=SiteItem)
async def sites_publish(
    request: Request, project_id: int, body: SiteCreateIn
) -> SiteItem:
    """发布:配额 → 端口仲裁两查(登记查重 + bind 实测)→ 启动 → 探活 → 双写。"""
    _admin(request)
    try:
        site = _site_service(request).publish(
            project_id, body.name.strip(), body.dir.strip(), body.cmd.strip(), body.port)
    except SiteError as e:
        raise _site_error(e) from e
    return _site_item(site)


@router.post("/api/projects/{project_id}/sites/{name}/pause", response_model=SiteItem)
async def sites_pause(request: Request, project_id: int, name: str) -> SiteItem:
    """暂停:停 unit 保声明,端口保留登记(防抢占)。"""
    _admin(request)
    try:
        return _site_item(_site_service(request).pause(project_id, name))
    except SiteError as e:
        raise _site_error(e) from e


@router.post("/api/projects/{project_id}/sites/{name}/resume", response_model=SiteItem)
async def sites_resume(request: Request, project_id: int, name: str) -> SiteItem:
    """恢复:同端口重启 → 探活 → running(dead/failed/paused 皆可拉起)。"""
    _admin(request)
    try:
        return _site_item(_site_service(request).resume(project_id, name))
    except SiteError as e:
        raise _site_error(e) from e


@router.post("/api/projects/{project_id}/sites/{name}/probe")
async def sites_probe(request: Request, project_id: int, name: str) -> dict:
    """手动单点探活:刷新两级表探活痕迹;不判死(判死只归 60s 定时器)。"""
    _admin(request)
    try:
        ok, site = _site_service(request).probe_one(project_id, name)
    except SiteError as e:
        raise _site_error(e) from e
    return {"ok": ok, "site": _site_item(site)}


@router.delete("/api/projects/{project_id}/sites/{name}")
async def sites_delete(request: Request, project_id: int, name: str) -> dict:
    """删除:停进程 + 回收登记 + 删声明(全链清,不可恢复)。"""
    _admin(request)
    try:
        _site_service(request).delete(project_id, name)
    except SiteError as e:
        raise _site_error(e) from e
    return {"ok": True}


@router.get("/api/port-registry", response_model=list[PortRegistryItem])
async def port_registry_list(request: Request) -> list[PortRegistryItem]:
    """全局端口登记页(平台级):项目/ip/端口/站点/登记时间/状态/探活一屏。"""
    _admin(request)
    svc = _site_service(request)
    by_pid = {p.id: p.name for p in request.app.state.projects.list_all()}
    return [
        PortRegistryItem(
            port=e.port, project_id=e.project_id,
            project_name=by_pid.get(e.project_id, f"项目{e.project_id}(已删)"),
            site_name=e.site_name, bind_ip=e.bind_ip, status=e.status,
            registered_at=e.registered_at, last_probe_at=e.last_probe_at,
            probe_ok=e.probe_ok,
        )
        for e in svc.registry_list()
    ]


@router.delete("/api/port-registry/{port}")
async def port_registry_delete(request: Request, port: int) -> dict:
    """全局删除(级联,2026-12-04 双向同步拍板):能定位占用站点则停进程 +
    删项目声明 + 删登记行;孤儿行直接撤行。"""
    _admin(request)
    if not _site_service(request).registry_delete(port):
        raise HTTPException(404, f"端口 {port} 未登记")
    return {"ok": True}
