"""飞书 HTTP 接口:扫码绑定、状态、群内响应策略、解绑。永不返回 app_secret。"""

from __future__ import annotations

import asyncio
import re
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from api.auth import require_admin
from api.ownership import resolve_personal_ownership
from modules.feishu.application.registration_service import RegSnapshot, RegState
from modules.feishu.application.service import FeishuService
from modules.feishu.domain.binding import FeishuBinding
from modules.feishu.domain.policy import GroupScope
from modules.feishu.infrastructure.qr import qr_data_uri

router = APIRouter()

OPEN_ID = re.compile(r"^ou_[A-Za-z0-9_-]{1,60}$")
ALLOWLIST_MAX = 200


def _service(request: Request) -> FeishuService:
    service: FeishuService | None = getattr(request.app.state, "feishu", None)
    if service is None:
        raise HTTPException(503, "飞书能力未装配")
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


class FeishuInfo(BaseModel):
    bound: bool
    app_id: str | None = None
    brand: str | None = None
    owner_open_id: str | None = None
    group_scope: str = GroupScope.everyone.value
    allowlist: list[str] = Field(default_factory=list)
    connection: str = "stopped"
    connection_error: str = ""


def _info(binding: FeishuBinding | None, state: str, error: str) -> FeishuInfo:
    if binding is None:
        return FeishuInfo(bound=False)
    return FeishuInfo(
        bound=True,
        app_id=binding.app_id,
        brand=binding.brand,
        owner_open_id=binding.owner_open_id,
        group_scope=binding.group_scope.value,
        allowlist=list(binding.allowlist),
        connection=state,
        connection_error=error,
    )


@router.get("/api/feishu", response_model=FeishuInfo)
async def feishu_info(request: Request) -> FeishuInfo:
    require_admin(request)
    st = _service(request).status()
    return _info(st.binding, st.connection_state, st.connection_error)


@router.post("/api/feishu/register/start", response_model=RegisterStatus)
async def register_start(
    request: Request,
    mode: Literal["create", "existing"] = "create",
    app_id: Annotated[str | None, Query(pattern=r"^cli_[A-Za-z0-9]{6,60}$")] = None,
) -> RegisterStatus:
    """mode=create:扫码创建新机器人;mode=existing:落地页也允许选择已有机器人。"""
    require_admin(request)
    tenant_id, owner_user_id = resolve_personal_ownership(request)
    return _snapshot(
        _service(request).register_start(
            tenant_id,
            owner_user_id,
            create_only=mode == "create",
            # app_id 只在「选择已有」时有意义:create 模式忽略,免得误把新建流程变成更新
            app_id=app_id if mode == "existing" else None,
        )
    )


class CredentialsIn(BaseModel):
    app_id: str = Field(pattern=r"^cli_[A-Za-z0-9]{6,60}$")
    app_secret: str = Field(min_length=8, max_length=128)
    owner_open_id: str = Field(default="", pattern=r"^(ou_[A-Za-z0-9_-]{1,60})?$")
    brand: Literal["feishu", "lark"] = "feishu"


@router.post("/api/feishu/credentials", response_model=FeishuInfo)
async def bind_credentials(request: Request, body: CredentialsIn) -> FeishuInfo:
    """已有机器人的兜底接入:填 App ID/Secret,服务端先校验再保存。"""
    require_admin(request)
    service = _service(request)
    tenant_id, owner_user_id = resolve_personal_ownership(request)
    try:
        binding = await asyncio.to_thread(
            service.bind_manual,
            app_id=body.app_id,
            app_secret=body.app_secret,
            brand=body.brand,
            owner_open_id=body.owner_open_id,
            tenant_id=tenant_id,
            owner_user_id=owner_user_id,
        )
    except RuntimeError as exc:
        raise HTTPException(422, str(exc)) from exc
    st = service.status()
    return _info(binding, st.connection_state, st.connection_error)


@router.get("/api/feishu/register/status", response_model=RegisterStatus)
async def register_status(request: Request) -> RegisterStatus:
    require_admin(request)
    return _snapshot(_service(request).register_status())


@router.post("/api/feishu/register/cancel", response_model=RegisterStatus)
async def register_cancel(request: Request) -> RegisterStatus:
    require_admin(request)
    return _snapshot(_service(request).register_cancel())


class PolicyIn(BaseModel):
    group_scope: GroupScope
    allowlist: Annotated[list[str], Field(max_length=ALLOWLIST_MAX)] = Field(default_factory=list)


@router.patch("/api/feishu/policy", response_model=FeishuInfo)
async def update_policy(request: Request, body: PolicyIn) -> FeishuInfo:
    require_admin(request)
    cleaned = [item.strip() for item in body.allowlist if item.strip()]
    bad = [item for item in cleaned if not OPEN_ID.match(item)]
    if bad:
        raise HTTPException(422, f"open_id 格式不对(应以 ou_ 开头):{bad[0]}")
    service = _service(request)
    updated = service.update_policy(body.group_scope, cleaned)
    if updated is None:
        raise HTTPException(404, "尚未绑定飞书机器人")
    st = service.status()
    return _info(updated, st.connection_state, st.connection_error)


class VoiceCheckOut(BaseModel):
    state: str
    detail: str = ""
    hint: str = ""
    permission_url: str = ""


@router.post("/api/feishu/voice-check", response_model=VoiceCheckOut)
async def voice_check(request: Request) -> VoiceCheckOut:
    """语音识别自检:用一段静音走一遍识别链路,返回能否使用、原因与处置建议。"""
    require_admin(request)
    service = _service(request)
    if service.get_binding() is None:
        raise HTTPException(404, "尚未绑定飞书机器人")
    result = await service.check_voice()
    return VoiceCheckOut(
        state=result.state,
        detail=result.detail,
        hint=result.hint,
        permission_url=result.permission_url,
    )


@router.delete("/api/feishu")
async def unbind(request: Request) -> dict[str, bool]:
    require_admin(request)
    _service(request).unbind()
    return {"ok": True}
