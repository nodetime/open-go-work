"""接口层路由:薄,只做协议转换;业务在 application,状态在 bridge(dict)。

页面已全部归前端工程(apps/web,React);本层只提供 JSON API 与二维码图片。
"""
from __future__ import annotations

import asyncio
import io
import time

import qrcode
import qrcode.image.svg
from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from api.schemas import (
    ChatIn,
    ChatOut,
    ContactItem,
    MessageRecordItem,
    ProjectItem,
    SkillPackItem,
    StatusResponse,
)
from application.ports import ContactStore, MessageLedger, ProjectStore, SessionStore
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
    request: Request,
    limit: int = 50,
    direction: str | None = None,
    project_id: int | None = None,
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
        for r in ledger.list_recent(limit=limit, direction=direction, project_id=project_id)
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
        sessions: SessionStore = request.app.state.sessions
        sessions.clear_all()  # 换号后旧会话作废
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


# ---------------------------------------------------------------- 项目(控制平面)
@router.post("/api/chat", response_model=ChatOut)
async def chat(request: Request, body: ChatIn) -> ChatOut:
    """Web 对话:锚定项目工作区,复用项目会话续接;同步等完整回复。

    与微信链路共用同一个 runner/会话体系——微信和网页聊的是同一个数字员工。
    """
    _admin(request)
    if not body.text.strip():
        raise HTTPException(422, "消息不能为空")
    projects: ProjectStore = request.app.state.projects
    project = next(
        (p for p in projects.list_all() if p.id == body.project_id), None
    )
    if project is None:
        raise HTTPException(404, f"项目 {body.project_id} 不存在")
    claude = request.app.state.claude
    sessions: SessionStore = request.app.state.sessions
    start = time.monotonic()
    chat = sessions.ensure_current(project.id)
    result = await claude.run(
        body.text.strip(), session_id=chat.cc_session_id, cwd=project.cwd
    )
    if result.session_id:
        sessions.save_cc_session(chat.id, result.session_id)
    return ChatOut(
        reply=result.text,
        session_id=result.session_id,
        duration_sec=round(time.monotonic() - start, 2),
    )


@router.get("/api/projects/{project_id}/history")
async def project_history(
    request: Request, project_id: int, limit: int = 60
) -> list[dict[str, str]]:
    """项目会话历史:读 CC 转录(微信+网页双端共用同一会话,历史统一)。"""
    from infrastructure.transcripts import read_history

    _admin(request)
    sessions: SessionStore = request.app.state.sessions
    cur = sessions.current_of(project_id)
    session_id = cur.cc_session_id if cur else None
    if not session_id:
        return []
    return read_history(session_id, limit)


@router.get("/api/projects", response_model=list[ProjectItem])
async def projects_list(request: Request, sender: str | None = None) -> list[ProjectItem]:
    """项目列表;sender 过滤看某人的。含当前标记与包数。"""
    _admin(request)
    store: ProjectStore = request.app.state.projects
    sessions: SessionStore = request.app.state.sessions
    packs_store = request.app.state.skill_packs
    all_projects = [p for p in store.list_all() if sender in (None, p.sender)]
    items: list[ProjectItem] = []
    for s in dict.fromkeys(p.sender for p in all_projects):
        current = store.ensure_default(s)
        for p in (x for x in all_projects if x.sender == s):
            items.append(
                ProjectItem(
                    id=p.id, sender=p.sender, name=p.name, cwd=p.cwd,
                    executor=p.executor, current=p.id == current.id,
                    pack_count=len(packs_store.packs_of(p.id)),
                    has_session=sessions.current_of(p.id) is not None,
                )
            )
    return items


@router.post("/api/projects", response_model=None)
async def projects_create(request: Request, sender: str, name: str) -> object:
    _admin(request)
    store: ProjectStore = request.app.state.projects
    if store.find_by_name(sender, name.strip()[:32]):
        raise HTTPException(409, "同名项目已存在")
    p = store.create(sender, name.strip()[:32])
    return {"ok": True, "project": {"id": p.id, "name": p.name, "cwd": p.cwd}}


@router.delete("/api/projects", response_model=None)
async def projects_delete(request: Request, id: int) -> object:
    _admin(request)
    raise HTTPException(501, "项目删除暂未开放(保数据)")


@router.post("/api/projects/{project_id}/select", response_model=None)
async def projects_select(request: Request, project_id: int, sender: str) -> object:
    """把某项目设为该 sender 的当前项目(等价于微信里 /切换)。"""
    _admin(request)
    store: ProjectStore = request.app.state.projects
    if not store.set_current(sender, project_id):
        raise HTTPException(404, "项目不存在或不属于该 sender")
    return {"ok": True}


@router.get("/api/projects/{project_id}/packs", response_model=list[SkillPackItem])
async def project_packs(request: Request, project_id: int) -> list[SkillPackItem]:
    _admin(request)
    return _pack_items(request.app.state.skill_packs.packs_of(project_id))


@router.post("/api/projects/{project_id}/packs", response_model=None)
async def project_packs_grant(request: Request, project_id: int, pack: str,
                              always_on: bool = False) -> object:
    _admin(request)
    if not request.app.state.skill_packs.grant(project_id, pack, always_on=always_on):
        raise HTTPException(404, "包不存在或已开通")
    return {"ok": True}


@router.delete("/api/projects/{project_id}/packs", response_model=None)
async def project_packs_revoke(request: Request, project_id: int, pack: str) -> object:
    _admin(request)
    if not request.app.state.skill_packs.revoke(project_id, pack):
        raise HTTPException(404, "未开通该包")
    return {"ok": True}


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
