"""open-workd 域路由:启动令牌、注册、节点列表、机器视图、按需评估、节点长连接 WS。"""
from __future__ import annotations

import json
import logging
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Request, WebSocket
from pydantic import BaseModel, Field
from starlette.websockets import WebSocketDisconnect

from api.auth import require_admin
from domain.timeutil import to_display_iso
from modules.open_workd.application.open_workd_service import AssessFailed, OpenWorkdService
from modules.open_workd.domain.machine import (
    SERVER_MACHINE_ID,
    MachineKind,
    kind_of_label,
    machine_availability,
    server_availability,
)
from modules.open_workd.domain.node import (
    AssessmentBlocked,
    InvalidPublicKey,
    NodeNameTaken,
    NodeNotFound,
    NodeOffline,
    NodeRevoked,
    RpcRemoteError,
    RpcTimeout,
    TokenInvalid,
)
from modules.open_workd.domain.ports import ConnectionClosed
from modules.open_workd.domain.protocol import (
    ERROR_ASSESSMENT_NOT_PASSED,
    WS_PATH,
    EnrollRequest,
    EnrollResponse,
    EnrollTokenRequest,
    EnrollTokenResponse,
    NodeAssessResult,
)
from modules.open_workd.domain.protocol_gen import Label, ModelSource

logger = logging.getLogger(__name__)
router = APIRouter()


class NodeItem(BaseModel):
    id: int
    name: str
    state: str
    open_workd_version: str | None
    os: str | None
    arch: str | None
    node_runtime: str | None
    last_heartbeat_at: str | None
    latest_verdict: str | None
    online: bool


class MachineItem(BaseModel):
    """机器列表行:服务器(id="server")置顶,其后是纳管节点。"""

    id: str
    kind: str
    name: str
    online: bool
    state: str | None
    latest_verdict: str | None
    model_source: str | None
    open_workd_version: str | None
    os: str | None
    arch: str | None
    last_heartbeat_at: str | None
    project_count: int
    availability: str
    reason: str


class MachineProject(BaseModel):
    id: int
    name: str


class MachineAssessment(BaseModel):
    checked_at: str | None
    verdict: str
    items: list[dict[str, Any]]


class MachineDetail(MachineItem):
    assessment: MachineAssessment | None
    projects: list[MachineProject]


class MachinePatch(BaseModel):
    name: Annotated[
        str | None, Field(min_length=1, max_length=64, pattern="^[A-Za-z0-9._-]+$")
    ] = None
    label: Label | None = None
    model_source: ModelSource | None = None


def _admin(request: Request) -> None:
    require_admin(request)


def _service(request: Request) -> OpenWorkdService:
    service: OpenWorkdService | None = getattr(request.app.state, "open_workd", None)
    if service is None:
        raise HTTPException(503, "open-workd 能力未装配")
    return service


@router.post("/api/open-workd/enroll-tokens", response_model=EnrollTokenResponse)
async def enroll_token_issue(request: Request, body: EnrollTokenRequest) -> EnrollTokenResponse:
    _admin(request)
    return _service(request).issue_enroll_token(body.name)


@router.post("/api/open-workd/enroll", response_model=EnrollResponse)
async def enroll(request: Request, body: EnrollRequest) -> EnrollResponse:
    """无管理鉴权:凭一次性启动令牌。"""
    try:
        return _service(request).enroll(body)
    except TokenInvalid as exc:
        raise HTTPException(401, "invalid enroll token") from exc
    except AssessmentBlocked as exc:
        raise HTTPException(
            422, {"code": ERROR_ASSESSMENT_NOT_PASSED, "message": str(exc)}
        ) from exc
    except InvalidPublicKey as exc:
        raise HTTPException(422, str(exc)) from exc
    except NodeNameTaken as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/open-workd/nodes", response_model=list[NodeItem])
async def nodes_list(request: Request) -> list[NodeItem]:
    _admin(request)
    return [
        NodeItem(
            id=summary.node.id,
            name=summary.node.name,
            state=state,
            open_workd_version=summary.node.open_workd_version,
            os=summary.node.os,
            arch=summary.node.arch,
            node_runtime=summary.node.node_runtime,
            last_heartbeat_at=to_display_iso(summary.node.last_heartbeat_at),
            latest_verdict=summary.latest_verdict,
            online=online,
        )
        for summary, state, online in _service(request).list_nodes()
    ]


@router.post("/api/open-workd/nodes/{node_id}/assess", response_model=NodeAssessResult)
async def node_assess(request: Request, node_id: int) -> NodeAssessResult:
    _admin(request)
    try:
        return await _service(request).assess_node(node_id)
    except NodeNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except NodeOffline as exc:
        raise HTTPException(409, str(exc)) from exc
    except RpcTimeout as exc:
        raise HTTPException(504, str(exc)) from exc
    except (RpcRemoteError, AssessFailed) as exc:
        raise HTTPException(502, str(exc)) from exc


def _projects_by_node(request: Request) -> dict[int | None, list[MachineProject]]:
    """按归属节点分组的项目(node_id 为空 = 服务器);一次读全量,避免逐机器查库。"""
    store: Any = getattr(request.app.state, "projects", None)
    grouped: dict[int | None, list[MachineProject]] = {}
    if store is None:
        return grouped
    for project in store.list_all():
        grouped.setdefault(project.node_id, []).append(
            MachineProject(id=project.id, name=project.name)
        )
    return grouped


def _server_item(service: OpenWorkdService, count: int) -> MachineItem:
    availability = server_availability()
    return MachineItem(
        id=SERVER_MACHINE_ID,
        kind=MachineKind.server.value,
        name=service.server_name,
        online=True,
        state=None,
        latest_verdict=None,
        model_source=None,
        open_workd_version=None,
        os=None,
        arch=None,
        last_heartbeat_at=None,
        project_count=count,
        availability=availability.status.value,
        reason=availability.reason,
    )


def _node_item(
    service: OpenWorkdService, node_id: int, count: int
) -> MachineItem:
    summary, state, online = service.get_node_view(node_id)
    return _node_item_of(summary, state, online, count)


def _node_item_of(summary: Any, state: str, online: bool, count: int) -> MachineItem:
    node = summary.node
    availability = machine_availability(
        state, summary.latest_verdict, node.revoked_at is not None
    )
    return MachineItem(
        id=str(node.id),
        kind=kind_of_label(node.label).value,
        name=node.name,
        online=online,
        state=state,
        latest_verdict=summary.latest_verdict,
        model_source=node.model_source,
        open_workd_version=node.open_workd_version,
        os=node.os,
        arch=node.arch,
        last_heartbeat_at=to_display_iso(node.last_heartbeat_at),
        project_count=count,
        availability=availability.status.value,
        reason=availability.reason,
    )


def _detail(request: Request, service: OpenWorkdService, machine_id: str) -> MachineDetail:
    grouped = _projects_by_node(request)
    if machine_id == SERVER_MACHINE_ID:
        projects = grouped.get(None, [])
        item = _server_item(service, len(projects))
        return MachineDetail(**item.model_dump(), assessment=None, projects=projects)
    if not machine_id.isdigit():
        raise HTTPException(404, f"machine {machine_id} not found")
    node_id = int(machine_id)
    projects = grouped.get(node_id, [])
    try:
        item = _node_item(service, node_id, len(projects))
    except NodeNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    record = service.latest_assessment(node_id)
    assessment = (
        None
        if record is None
        else MachineAssessment(
            checked_at=to_display_iso(record.checked_at),
            verdict=record.verdict,
            items=json.loads(record.items_json),
        )
    )
    return MachineDetail(**item.model_dump(), assessment=assessment, projects=projects)


@router.get("/api/open-workd/machines", response_model=list[MachineItem])
async def machines_list(request: Request) -> list[MachineItem]:
    _admin(request)
    service = _service(request)
    grouped = _projects_by_node(request)
    items = [_server_item(service, len(grouped.get(None, [])))]
    items.extend(
        _node_item_of(summary, state, online, len(grouped.get(summary.node.id, [])))
        for summary, state, online in service.list_nodes()
    )
    return items


@router.get("/api/open-workd/machines/{machine_id}", response_model=MachineDetail)
async def machine_get(request: Request, machine_id: str) -> MachineDetail:
    _admin(request)
    return _detail(request, _service(request), machine_id)


@router.patch("/api/open-workd/machines/{node_id}", response_model=MachineDetail)
async def machine_patch(request: Request, node_id: int, body: MachinePatch) -> MachineDetail:
    _admin(request)
    service = _service(request)
    if body.name is None and body.label is None and body.model_source is None:
        raise HTTPException(422, "no field to update")
    try:
        await service.update_node(
            node_id,
            name=body.name,
            label=None if body.label is None else body.label.value,
            model_source=None if body.model_source is None else body.model_source.value,
        )
    except NodeNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except (NodeRevoked, NodeNameTaken, NodeOffline) as exc:
        raise HTTPException(409, str(exc)) from exc
    except RpcTimeout as exc:
        raise HTTPException(504, str(exc)) from exc
    except RpcRemoteError as exc:
        raise HTTPException(502, str(exc)) from exc
    return _detail(request, service, str(node_id))


@router.post("/api/open-workd/machines/{node_id}/revoke", response_model=MachineDetail)
async def machine_revoke(request: Request, node_id: int) -> MachineDetail:
    _admin(request)
    service = _service(request)
    try:
        await service.revoke_node(node_id)
    except NodeNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    return _detail(request, service, str(node_id))


class _StarletteConnection:
    """把 Starlette WebSocket 适配成域端口,传输层异常归一为 ConnectionClosed。"""

    def __init__(self, websocket: WebSocket) -> None:
        self._ws = websocket

    async def send_text(self, text: str) -> None:
        try:
            await self._ws.send_text(text)
        except (WebSocketDisconnect, RuntimeError) as exc:
            raise ConnectionClosed from exc

    async def receive_text(self) -> str:
        try:
            message = await self._ws.receive()
        except RuntimeError as exc:
            raise ConnectionClosed from exc
        if message["type"] == "websocket.disconnect":
            raise ConnectionClosed
        text = message.get("text")
        if text is None:
            # 协议只走文本帧;二进制帧按非法 JSON 处理,由会话层回 -32700
            return ""
        return str(text)

    async def close(self, code: int) -> None:
        try:
            await self._ws.close(code=code)
        except RuntimeError:
            logger.debug("open-workd websocket already closed (code=%s)", code)


@router.websocket(WS_PATH)
async def open_workd_ws(websocket: WebSocket) -> None:
    service: OpenWorkdService | None = getattr(websocket.app.state, "open_workd", None)
    if service is None:
        await websocket.close(code=1013)
        return
    await websocket.accept()
    await service.serve_connection(_StarletteConnection(websocket))
