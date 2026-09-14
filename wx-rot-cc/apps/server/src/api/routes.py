"""接口层路由:薄,只做协议转换;业务在 application,状态在 bridge(dict)。

页面已全部归前端工程(apps/web,React);本层只提供 JSON API 与二维码图片。
"""
from __future__ import annotations

import asyncio
import io

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse

from api.schemas import ContactItem, MessageRecordItem, StatusResponse, SubscriptionItem
from api.subscribe_page import render_subscribe_page
from application.ports import (
    ContactStore,
    ConversationStore,
    MessageLedger,
    SettingStore,
    SubscriptionStore,
)

router = APIRouter()


def _admin(request: Request) -> None:
    key = request.app.state.settings.admin_key
    if key and request.headers.get("x-admin-key") != key:
        raise HTTPException(401, "无效的 X-Admin-Key")


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/api/status", response_model=StatusResponse)
async def status(request: Request) -> StatusResponse:
    return StatusResponse(**request.app.state.bridge.status())


@router.get("/api/messages", response_model=list[MessageRecordItem])
async def messages(
    request: Request, limit: int = 50, direction: str | None = None
) -> list[MessageRecordItem]:
    _admin(request)
    ledger: MessageLedger = request.app.state.ledger
    return [
        MessageRecordItem(
            record_id=r.record_id or 0,
            direction=r.direction,
            sender=r.sender,
            sender_name=r.sender_name,
            text=r.text,
            status=r.status,
            duration_sec=r.duration_sec,
            detail=r.detail,
            in_reply_to=r.in_reply_to,
            created_at=r.created_at,
        )
        for r in ledger.list_recent(limit=limit, direction=direction)
    ]


@router.get("/api/contacts", response_model=list[ContactItem])
async def contacts_list(request: Request) -> list[ContactItem]:
    _admin(request)
    store: ContactStore = request.app.state.contacts
    return [
        ContactItem(sender=c.sender, display_name=c.display_name) for c in store.list_all()
    ]


@router.post("/api/contacts")
async def contacts_set(request: Request, sender: str, name: str) -> dict:
    """设置/更新备注名;name 传空串 = 删除备注。"""
    _admin(request)
    store: ContactStore = request.app.state.contacts
    store.set_name(sender, name.strip()[:64])
    return {"ok": True, "sender": sender, "name": name.strip()[:64]}


@router.post("/api/auth/login")
async def auth_login(request: Request, username: str, password: str) -> dict:
    """管理台登录:校验账号密码,发放 X-Admin-Key。"""
    settings = request.app.state.settings
    if username != settings.admin_user or password != settings.admin_password:
        raise HTTPException(401, "账号或密码错误")
    return {"ok": True, "key": settings.admin_key, "user": username}


@router.post("/api/login/start")
async def login_start(request: Request) -> dict:
    _admin(request)
    if request.app.state.bridge.status()["state"] == "running":
        return {"ok": False, "msg": "已在运行,无需登录"}
    return request.app.state.bridge.start_login()


@router.post("/api/logout")
async def logout(request: Request) -> dict:
    """换绑:解绑当前微信号并清空会话,随后重新扫码。"""
    _admin(request)
    result: dict = request.app.state.bridge.logout()
    if result.get("ok"):
        conversations: ConversationStore = request.app.state.conversations
        conversations.clear()  # 换号后旧会话作废
    return result


@router.get("/api/login/qrcode.svg")
async def login_qrcode_svg(request: Request) -> Response:
    url = request.app.state.bridge.status().get("qrcode_url")
    if not url:
        raise HTTPException(404, "暂无二维码,请先 POST /api/login/start")
    buf = io.BytesIO()
    qrcode.make(url, image_factory=qrcode.image.svg.SvgImage).save(buf)
    return Response(content=buf.getvalue(), media_type="image/svg+xml")


@router.post("/api/send", response_model=None)
async def send(request: Request, to: str, text: str) -> object:
    _admin(request)
    bridge = request.app.state.bridge
    if bridge.bot is None:
        raise HTTPException(409, "bot 未启动")
    try:
        await asyncio.to_thread(bridge.send_text, to, text)
        return {"ok": True}
    except Exception as e:
        return JSONResponse({"ok": False, "msg": str(e)}, status_code=502)


# ---------------------------------------------------------------- 订阅推送
BOT_QRCODE_KEY = "bot_qrcode"


@router.post("/api/subscribe/create", response_model=None)
async def subscribe_create(request: Request) -> object:
    """生成订阅邀请:返回口令与可直接分发的订阅页链接。"""
    _admin(request)
    subs: SubscriptionStore = request.app.state.subscriptions
    sub = subs.create()
    base = str(request.base_url).rstrip("/")
    return {"ok": True, "code": sub.code, "url": f"{base}/s/{sub.code}"}


@router.get("/api/subscribe/status/{code}", response_model=None)
async def subscribe_status(request: Request, code: str) -> object:
    """公开:订阅页轮询用,只暴露 state,不泄漏 sender。"""
    sub = request.app.state.subscriptions.get(code.strip().upper())
    if sub is None:
        raise HTTPException(404, "邀请不存在")
    return {"code": sub.code, "state": sub.state}


@router.get("/api/subscriptions", response_model=list[SubscriptionItem])
async def subscriptions_list(request: Request) -> list[SubscriptionItem]:
    _admin(request)
    subs: SubscriptionStore = request.app.state.subscriptions
    return [
        SubscriptionItem(
            code=s.code,
            sender=s.sender,
            display_name=s.display_name,
            state=s.state,
            created_at=s.created_at,
            bound_at=s.bound_at,
        )
        for s in subs.list_all()
    ]


@router.get("/api/settings/bot_qrcode", response_model=None)
async def bot_qrcode_get(request: Request) -> object:
    _admin(request)
    settings: SettingStore = request.app.state.settings_store
    return {"ok": True, "value": settings.get(BOT_QRCODE_KEY)}


@router.put("/api/settings/bot_qrcode", response_model=None)
async def bot_qrcode_set(request: Request, value: str) -> object:
    _admin(request)
    settings: SettingStore = request.app.state.settings_store
    settings.set(BOT_QRCODE_KEY, value.strip())
    return {"ok": True, "value": value.strip()}


@router.get("/s/{code}", response_class=HTMLResponse)
async def subscribe_page(request: Request, code: str) -> HTMLResponse:
    """公开订阅页:口令大写展示,二维码未配置时给搜索引导。"""
    code = code.strip().upper()
    sub = request.app.state.subscriptions.get(code)
    if sub is None:
        raise HTTPException(404, "邀请不存在或已失效")
    qrcode_url = request.app.state.settings_store.get(BOT_QRCODE_KEY)
    return HTMLResponse(render_subscribe_page(code, qrcode_url))
