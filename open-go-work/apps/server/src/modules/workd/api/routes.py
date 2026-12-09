"""workd 域路由:启动令牌、注册、节点列表、按需评估、节点长连接 WS。"""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, WebSocket
from pydantic import BaseModel
from starlette.websockets import WebSocketDisconnect

from api.auth import require_admin
from domain.timeutil import to_display_iso
from modules.workd.application.workd_service import AssessFailed, WorkdService
from modules.workd.domain.node import (
    AssessmentBlocked,
    InvalidPublicKey,
    NodeNameTaken,
    NodeNotFound,
    NodeOffline,
    RpcRemoteError,
    RpcTimeout,
    TokenInvalid,
)
from modules.workd.domain.ports import ConnectionClosed
from modules.workd.domain.protocol import (
    ERROR_ASSESSMENT_NOT_PASSED,
    WS_PATH,
    EnrollRequest,
    EnrollResponse,
    EnrollTokenRequest,
    EnrollTokenResponse,
    NodeAssessResult,
)

logger = logging.getLogger(__name__)
router = APIRouter()


class NodeItem(BaseModel):
    id: int
    name: str
    state: str
    workd_version: str | None
    os: str | None
    arch: str | None
    node_runtime: str | None
    last_heartbeat_at: str | None
    latest_verdict: str | None
    online: bool


def _admin(request: Request) -> None:
    require_admin(request)


def _service(request: Request) -> WorkdService:
    service: WorkdService | None = getattr(request.app.state, "workd", None)
    if service is None:
        raise HTTPException(503, "workd 能力未装配")
    return service


@router.post("/api/workd/enroll-tokens", response_model=EnrollTokenResponse)
async def enroll_token_issue(request: Request, body: EnrollTokenRequest) -> EnrollTokenResponse:
    _admin(request)
    return _service(request).issue_enroll_token(body.name)


@router.post("/api/workd/enroll", response_model=EnrollResponse)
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


@router.get("/api/workd/nodes", response_model=list[NodeItem])
async def nodes_list(request: Request) -> list[NodeItem]:
    _admin(request)
    return [
        NodeItem(
            id=summary.node.id,
            name=summary.node.name,
            state=state,
            workd_version=summary.node.workd_version,
            os=summary.node.os,
            arch=summary.node.arch,
            node_runtime=summary.node.node_runtime,
            last_heartbeat_at=to_display_iso(summary.node.last_heartbeat_at),
            latest_verdict=summary.latest_verdict,
            online=online,
        )
        for summary, state, online in _service(request).list_nodes()
    ]


@router.post("/api/workd/nodes/{node_id}/assess", response_model=NodeAssessResult)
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
            logger.debug("workd websocket already closed (code=%s)", code)


@router.websocket(WS_PATH)
async def workd_ws(websocket: WebSocket) -> None:
    service: WorkdService | None = getattr(websocket.app.state, "workd", None)
    if service is None:
        await websocket.close(code=1013)
        return
    await websocket.accept()
    await service.serve_connection(_StarletteConnection(websocket))
