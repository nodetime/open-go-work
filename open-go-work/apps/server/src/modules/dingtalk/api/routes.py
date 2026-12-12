"""钉钉 HTTP 接口:扫码绑定、状态、手动填凭证、群内响应策略、解绑。永不返回 client_secret。"""

from __future__ import annotations

import re
from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from api.auth import require_admin
from api.ownership import resolve_personal_ownership
from modules.dingtalk.application.registration_service import RegSnapshot, RegState
from modules.dingtalk.application.service import DingtalkService
from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.policy import GroupScope
from modules.dingtalk.infrastructure.qr import qr_data_uri

router = APIRouter()

STAFF_ID = re.compile(r"^[A-Za-z0-9_$:.\-]{1,64}$")
CLIENT_ID = re.compile(r"^[A-Za-z0-9_\-]{6,64}$")
ALLOWLIST_MAX = 200


def _service(request: Request) -> DingtalkService:
    service: DingtalkService | None = getattr(request.app.state, "dingtalk", None)
    if service is None:
        raise HTTPException(503, "钉钉能力未装配")
    return service


class RegisterStatus(BaseModel):
    state: str
    qr_url: str | None = None
    qr_image: str | None = None
    expires_in: int | None = None
    error: str = ""


def _snapshot(snap: RegSnapshot) -> RegisterStatus:
    waiting_qr = snap.state is RegState.waiting and snap.qr_url
    return RegisterStatus(
        state=snap.state.value,
        qr_url=snap.qr_url if waiting_qr else None,
        qr_image=qr_data_uri(snap.qr_url) if waiting_qr and snap.qr_url else None,
        expires_in=snap.expires_in,
        error=snap.error,
    )


class DingtalkInfo(BaseModel):
    bound: bool
    client_id: str | None = None
    group_scope: str = GroupScope.everyone.value
    allowlist: list[str] = Field(default_factory=list)
    connection: str = "stopped"
    connection_error: str = ""


def _info(binding: DingtalkBinding | None, state: str, error: str) -> DingtalkInfo:
    if binding is None:
        return DingtalkInfo(bound=False)
    return DingtalkInfo(
        bound=True,
        client_id=binding.client_id,
        group_scope=binding.group_scope.value,
        allowlist=list(binding.allowlist),
        connection=state,
        connection_error=error,
    )


@router.get("/api/dingtalk", response_model=DingtalkInfo)
async def dingtalk_info(request: Request) -> DingtalkInfo:
    require_admin(request)
    st = _service(request).status()
    return _info(st.binding, st.connection_state, st.connection_error)


@router.post("/api/dingtalk/register/start", response_model=RegisterStatus)
async def register_start(request: Request) -> RegisterStatus:
    require_admin(request)
    tenant_id, owner_user_id = resolve_personal_ownership(request)
    return _snapshot(await _service(request).register_start(tenant_id, owner_user_id))


@router.get("/api/dingtalk/register/status", response_model=RegisterStatus)
async def register_status(request: Request) -> RegisterStatus:
    require_admin(request)
    return _snapshot(_service(request).register_status())


@router.post("/api/dingtalk/register/cancel", response_model=RegisterStatus)
async def register_cancel(request: Request) -> RegisterStatus:
    require_admin(request)
    return _snapshot(await _service(request).register_cancel())


class CredentialsIn(BaseModel):
    client_id: str = Field(pattern=CLIENT_ID.pattern)
    client_secret: str = Field(min_length=8, max_length=128)


@router.post("/api/dingtalk/credentials", response_model=DingtalkInfo)
async def bind_credentials(request: Request, body: CredentialsIn) -> DingtalkInfo:
    """已有应用的兜底接入:填 Client ID/Secret,服务端先真连钉钉校验再保存。"""
    require_admin(request)
    service = _service(request)
    tenant_id, owner_user_id = resolve_personal_ownership(request)
    try:
        binding = await service.bind_manual(
            client_id=body.client_id,
            client_secret=body.client_secret,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
        )
    except RuntimeError as exc:
        raise HTTPException(422, str(exc)) from exc
    st = service.status()
    return _info(binding, st.connection_state, st.connection_error)


class PolicyIn(BaseModel):
    group_scope: GroupScope
    allowlist: Annotated[list[str], Field(max_length=ALLOWLIST_MAX)] = Field(default_factory=list)


@router.patch("/api/dingtalk/policy", response_model=DingtalkInfo)
async def update_policy(request: Request, body: PolicyIn) -> DingtalkInfo:
    require_admin(request)
    cleaned = [item.strip() for item in body.allowlist if item.strip()]
    bad = [item for item in cleaned if not STAFF_ID.match(item)]
    if bad:
        raise HTTPException(422, f"成员 ID 格式不对(字母数字与 _-.:$,不超过 64 位):{bad[0][:20]}")
    service = _service(request)
    updated = service.update_policy(body.group_scope, cleaned)
    if updated is None:
        raise HTTPException(404, "尚未绑定钉钉机器人")
    st = service.status()
    return _info(updated, st.connection_state, st.connection_error)


@router.delete("/api/dingtalk")
async def unbind(request: Request) -> dict[str, bool]:
    require_admin(request)
    await _service(request).unbind()
    return {"ok": True}
