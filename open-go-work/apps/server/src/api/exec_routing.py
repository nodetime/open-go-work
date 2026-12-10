"""项目执行归属路由的接口层收口:按 project.node_id 选本机或节点实现,并统一错误契约。

错误契约(前端据 detail.code 禁用并说明):
- 归属机器不可用:409 {code:"machine_unavailable", machine, state, message}
- 远端项目暂不支持的能力:409 {code:"remote_unsupported", feature, message}
- 节点应答超时 504;节点报错 502;节点判越界 -> 文件路由的 404(由 PermissionError 走原映射)

服务器项目(node_id 为空)不经过任何判定,行为与改造前逐字节一致。
"""
from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from api.state import state
from application.file_access import ThreadedFileBrowser
from application.ports import FileBrowser, ProjectStore
from domain.execution import (
    CODE_MACHINE_UNAVAILABLE,
    CODE_REMOTE_UNSUPPORTED,
    MachineUnavailable,
    RemoteUnsupported,
)
from domain.files import FileContent, FileEntry, FileSearchResult, GrepResult
from domain.project import Project
from modules.open_workd import NodeOffline, RpcRemoteError, RpcTimeout

logger = logging.getLogger(__name__)

HTTP_CONFLICT = 409
HTTP_BAD_GATEWAY = 502
HTTP_SERVICE_UNAVAILABLE = 503
HTTP_GATEWAY_TIMEOUT = 504
OFFLINE_STATE = "stale"
OFFLINE_MESSAGE = "机器离线,项目只读"


def node_of(project: Project) -> int | None:
    # getattr:部分调用方(含旧测试替身)给的是只有 cwd 的轻对象,缺字段即服务器项目
    node_id: int | None = getattr(project, "node_id", None)
    return node_id


def is_remote(project: Project) -> bool:
    return node_of(project) is not None


def project_or_404(request: Request, project_id: int) -> Project:
    projects: ProjectStore = state(request).projects
    project = next((p for p in projects.list_all() if p.id == project_id), None)
    if project is None:
        raise HTTPException(404, f"项目 {project_id} 不存在")
    return project


def machine_unavailable_http(exc: MachineUnavailable) -> HTTPException:
    return HTTPException(HTTP_CONFLICT, detail={
        "code": CODE_MACHINE_UNAVAILABLE,
        "machine": exc.machine,
        "state": exc.state,
        "message": exc.message,
    })


def remote_unsupported_http(exc: RemoteUnsupported) -> HTTPException:
    return HTTPException(HTTP_CONFLICT, detail={
        "code": CODE_REMOTE_UNSUPPORTED,
        "feature": exc.feature,
        "message": exc.message,
    })


def reject_remote(project: Project, feature: str, message: str | None = None) -> None:
    """依赖控制面本机文件系统的能力:远端项目直接 409 remote_unsupported。"""
    if is_remote(project):
        raise remote_unsupported_http(RemoteUnsupported(feature, message))


def _open_workd(app_state: Any) -> Any:
    service = getattr(app_state, "open_workd", None)
    if service is None:
        raise HTTPException(HTTP_SERVICE_UNAVAILABLE, "open-workd 能力未装配")
    return service


def check_usable(app_state: Any, project: Project, *, write: bool) -> None:
    """不抛 HTTP 的判定(WS 等非 HTTP 入口用):不可用抛 MachineUnavailable。"""
    node_id = node_of(project)
    if node_id is None:
        return
    _open_workd(app_state).ensure_usable(node_id, write=write)


def ensure_usable(request: Request, project: Project, *, write: bool) -> None:
    """执行入口的可用性闸门(17.3):写操作/派任务要可用,读操作允许只读且在线。"""
    try:
        check_usable(request.app.state, project, write=write)
    except MachineUnavailable as exc:
        raise machine_unavailable_http(exc) from exc


def _machine_name(app_state: Any, project: Project) -> str:
    service = getattr(app_state, "open_workd", None)
    if service is None or project.node_id is None:
        return ""
    return str(service.machine_ref(project.node_id).name)


@contextmanager
def remote_errors(request: Request, project: Project) -> Iterator[None]:
    """节点调用的异常 -> HTTP 契约;服务器项目不会抛这些,包上也无副作用。"""
    try:
        yield
    except MachineUnavailable as exc:
        raise machine_unavailable_http(exc) from exc
    except RemoteUnsupported as exc:
        raise remote_unsupported_http(exc) from exc
    except NodeOffline as exc:
        # 闸门放行后节点才掉线:与闸门拒绝同一契约,前端一处处理
        unavailable = MachineUnavailable(
            _machine_name(request.app.state, project), OFFLINE_STATE, OFFLINE_MESSAGE)
        raise machine_unavailable_http(unavailable) from exc
    except RpcTimeout as exc:
        raise HTTPException(HTTP_GATEWAY_TIMEOUT, "归属机器应答超时") from exc
    except RpcRemoteError as exc:
        logger.info("open-workd remote call failed: code=%s", exc.code)
        raise HTTPException(HTTP_BAD_GATEWAY, f"归属机器执行失败:{exc}") from exc


def browser_of(request: Request, project: Project) -> FileBrowser:
    """文件端口按归属选择:服务器项目 = 组装根的本机浏览器(线程池异步化);远端 = fs.*。"""
    if project.node_id is None:
        return ThreadedFileBrowser(state(request).make_browser(Path(project.cwd)))
    remote: FileBrowser = _open_workd(request.app.state).remote.browser(
        project.node_id, project.cwd)
    return _HttpMappedBrowser(remote, request, project)


class _HttpMappedBrowser:
    """远端浏览器的每次调用都套上 remote_errors:路由沿用原有 try/except,无需逐个改写。"""

    def __init__(self, inner: FileBrowser, request: Request, project: Project) -> None:
        self._inner = inner
        self._request = request
        self._project = project

    async def list_dir(self, rel: str) -> list[FileEntry]:
        with remote_errors(self._request, self._project):
            return await self._inner.list_dir(rel)

    async def read_file(self, rel: str) -> FileContent:
        with remote_errors(self._request, self._project):
            return await self._inner.read_file(rel)

    async def search_names(self, q: str) -> FileSearchResult:
        with remote_errors(self._request, self._project):
            return await self._inner.search_names(q)

    async def search_text(self, q: str) -> GrepResult:
        with remote_errors(self._request, self._project):
            return await self._inner.search_text(q)

    async def write_text(self, rel: str, content: str) -> None:
        with remote_errors(self._request, self._project):
            await self._inner.write_text(rel, content)

    async def save_bytes(self, rel: str, data: bytes) -> None:
        with remote_errors(self._request, self._project):
            await self._inner.save_bytes(rel, data)

    async def exists(self, rel: str) -> bool:
        with remote_errors(self._request, self._project):
            return await self._inner.exists(rel)

    async def mkdir(self, rel: str) -> None:
        with remote_errors(self._request, self._project):
            await self._inner.mkdir(rel)

    async def delete(self, rel: str) -> None:
        with remote_errors(self._request, self._project):
            await self._inner.delete(rel)


def gitops_of(request: Request, project: Project) -> Any:
    """git 端口按归属选择:远端项目用同一 GitOps 逻辑,命令经节点 git.run 执行。"""
    if project.node_id is None:
        return state(request).gitops
    factory = getattr(request.app.state, "remote_gitops", None)
    if factory is None:
        raise HTTPException(HTTP_SERVICE_UNAVAILABLE, "远端 git 未装配")
    return factory(project.node_id)
