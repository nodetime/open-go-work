"""接口层路由:薄,只做协议转换;业务在 application,状态在 bridge(dict)。

页面已全部归前端工程(apps/web,React);本层只提供 JSON API 与二维码图片。
"""
from __future__ import annotations

import asyncio
import io

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from api.schemas import ContactItem, MessageRecordItem, SkillPackItem, StatusResponse
from application.ports import ContactStore, ConversationStore, MessageLedger
from domain.skill_router import SkillPack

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
async def auth_login(
    request: Request, username: str = Form(...), password: str = Form(...)
) -> dict:
    """管理台登录:校验账号密码,发放 X-Admin-Key(表单提交,与前端一致)。"""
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


# ---------------------------------------------------------------- 技能包
def _pack_items(packs: list[SkillPack]) -> list[SkillPackItem]:
    return [
        SkillPackItem(
            name=p.name, title=p.title, alias=p.alias,
            keywords=list(p.keywords), always_on=p.always_on,
        )
        for p in packs
    ]


@router.get("/api/packs", response_model=list[SkillPackItem])
async def packs_list(request: Request) -> list[SkillPackItem]:
    _admin(request)
    return _pack_items(request.app.state.skill_packs.list_packs())


@router.post("/api/packs", response_model=None)
async def packs_upsert(request: Request, name: str, title: str = "",
                       alias: str = "", keywords: str = "") -> object:
    """目录 upsert:keywords 逗号分隔。目录须与 pack_root 下实际目录同名。"""
    _admin(request)
    kws = tuple(k.strip() for k in keywords.split(",") if k.strip())
    request.app.state.skill_packs.upsert_pack(
        name.strip()[:32], title.strip()[:64], alias=alias.strip()[:32], keywords=kws
    )
    return {"ok": True}


@router.delete("/api/packs", response_model=None)
async def packs_delete(request: Request, name: str) -> object:
    _admin(request)
    if not request.app.state.skill_packs.delete_pack(name):
        raise HTTPException(404, "包不存在")
    return {"ok": True}


@router.get("/api/contacts/{sender}/packs", response_model=list[SkillPackItem])
async def user_packs(request: Request, sender: str) -> list[SkillPackItem]:
    _admin(request)
    return _pack_items(request.app.state.skill_packs.packs_of(sender))


@router.post("/api/contacts/{sender}/packs", response_model=None)
async def user_packs_grant(request: Request, sender: str, pack: str,
                           always_on: bool = False) -> object:
    """给用户开通包;always_on=True 时每次执行都挂载(无需井号点名)。"""
    _admin(request)
    if not request.app.state.skill_packs.grant(sender, pack, always_on=always_on):
        raise HTTPException(404, "包不存在或已开通")
    return {"ok": True}


@router.delete("/api/contacts/{sender}/packs", response_model=None)
async def user_packs_revoke(request: Request, sender: str, pack: str) -> object:
    _admin(request)
    if not request.app.state.skill_packs.revoke(sender, pack):
        raise HTTPException(404, "未开通该包")
    return {"ok": True}
