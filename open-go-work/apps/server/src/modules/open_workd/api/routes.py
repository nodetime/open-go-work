"""open-workd 域路由:启动令牌、注册、节点列表、机器视图、按需评估、节点长连接 WS。"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Annotated, Any, Final, Literal

from fastapi import APIRouter, HTTPException, Query, Request, WebSocket
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, model_validator
from starlette.websockets import WebSocketDisconnect

from api.auth import require_admin
from domain.timeutil import to_display_iso
from modules.open_workd.application.enroll_job_service import EnrollJobService
from modules.open_workd.application.open_workd_service import (
    AssessFailed,
    ClaudeUpgradeFailed,
    OpenWorkdService,
)
from modules.open_workd.domain.enroll_job import (
    BundleMissing,
    EnrollJobSpec,
    ErrorCode,
    JobView,
    TooManyJobs,
)
from modules.open_workd.domain.machine import (
    SERVER_MACHINE_ID,
    MachineKind,
    NodeMemory,
    kind_of_label,
    machine_availability,
    memory_level,
    server_availability,
    used_percent,
)
from modules.open_workd.domain.machine_tags import InvalidTags, matches_all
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
from modules.open_workd.domain.ssh import SshCredential, SshTarget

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


class SshTargetView(BaseModel):
    """一键接入用过的连接信息;不含密码与私钥内容。"""

    host: str
    port: int
    user: str
    auth: str
    key_path: str | None


class MemoryView(BaseModel):
    """节点最近一次心跳的内存快照 + 服务端算好的占比与分级,前端不重复实现阈值。"""

    total_bytes: int
    available_bytes: int
    process_rss_bytes: int
    used_percent: int
    level: str


def _memory_view(memory: NodeMemory | None) -> MemoryView | None:
    if memory is None:
        return None
    return MemoryView(
        total_bytes=memory.total_bytes,
        available_bytes=memory.available_bytes,
        process_rss_bytes=memory.process_rss_bytes,
        used_percent=used_percent(memory),
        level=memory_level(memory).value,
    )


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
    # 节点上报的工作目录白名单(服务器行为空):表单预填路径/提示围栏用
    work_dirs: list[str] = Field(default_factory=list)
    # 节点 Claude Code 版本(体检解析;未体检/未装为 None)
    claude_version: str | None = None
    ssh_target: SshTargetView | None = None
    # 内存快照:离线或旧节点未上报时为 null(前端显示"未上报")
    memory: MemoryView | None = None
    # 用户标签(可改)与系统标签(只读,读取时现算)
    tags: list[str] = Field(default_factory=list)
    system_tags: list[str] = Field(default_factory=list)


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


# 服务器自身的 CC 版本:取一次要起一个 claude --version 进程,而机器列表会被轮询——缓存一分钟
_server_cc_cache: dict[str, Any] = {"at": 0.0, "version": None}
SERVER_CC_TTL_SECONDS: Final = 60.0


async def _server_cc_version(request: Request) -> str | None:
    cc = getattr(request.app.state, "cc_version", None)
    if cc is None:
        return None
    now = time.monotonic()
    if now - float(_server_cc_cache["at"]) < SERVER_CC_TTL_SECONDS:
        return _server_cc_cache["version"]
    status: dict[str, Any] = await asyncio.to_thread(cc.status)  # type: ignore[arg-type]
    _server_cc_cache.update(at=now, version=status.get("current") or None)
    return _server_cc_cache["version"]


def _server_item(
    service: OpenWorkdService, count: int, claude_version: str | None = None
) -> MachineItem:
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
        claude_version=claude_version,
    )


def _node_item(
    service: OpenWorkdService, node_id: int, count: int
) -> MachineItem:
    summary, state, online = service.get_node_view(node_id)
    return _node_item_of(
        summary, state, online, count, service.claude_ready(node_id),
        memory=service.registry.memory_of(node_id),
        claude_version=service.claude_version(node_id),
    )


def _node_item_of(
    summary: Any, state: str, online: bool, count: int,
    claude_ok: bool | None = None,
    memory: NodeMemory | None = None,
    claude_version: str | None = None,
) -> MachineItem:
    node = summary.node
    availability = machine_availability(
        state, summary.latest_verdict, node.revoked_at is not None, claude_ok=claude_ok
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
        work_dirs=list(node.work_dirs or ()),
        claude_version=claude_version,
        memory=_memory_view(memory),
        ssh_target=(
            None
            if node.ssh_target is None
            else SshTargetView(
                host=node.ssh_target.host,
                port=node.ssh_target.port,
                user=node.ssh_target.user,
                auth=node.ssh_target.auth,
                key_path=node.ssh_target.key_path,
            )
        ),
    )


def _detail_without_tags(
    request: Request, service: OpenWorkdService, machine_id: str
) -> MachineDetail:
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


def _with_tags(
    service: OpenWorkdService, item: MachineItem, user_tags: dict[str, tuple[str, ...]]
) -> MachineItem:
    item.tags = list(user_tags.get(item.id, ()))
    item.system_tags = list(service.system_tags_of(item.id))
    return item


@router.get("/api/open-workd/machines", response_model=list[MachineItem])
async def machines_list(
    request: Request, tag: Annotated[list[str] | None, Query()] = None
) -> list[MachineItem]:
    _admin(request)
    service = _service(request)
    grouped = _projects_by_node(request)
    server = _server_item(
        service, len(grouped.get(None, [])), await _server_cc_version(request))
    items = [server]
    items.extend(
        _node_item_of(
            summary, state, online, len(grouped.get(summary.node.id, [])),
            service.claude_ready(summary.node.id),
            memory=service.registry.memory_of(summary.node.id),
            claude_version=service.claude_version(summary.node.id),
        )
        for summary, state, online in service.list_nodes()
    )
    user_tags = service.all_user_tags()
    items = [_with_tags(service, item, user_tags) for item in items]
    if tag:
        # 多个 tag 取交集,用户标签与系统标签一起匹配;大小写不敏感
        required = [value.strip().lower() for value in tag]
        items = [item for item in items if matches_all(required, [*item.tags, *item.system_tags])]
    return items


def _detail(request: Request, service: OpenWorkdService, machine_id: str) -> MachineDetail:
    detail = _detail_without_tags(request, service, machine_id)
    detail.tags = list(service.user_tags_of(machine_id))
    detail.system_tags = list(service.system_tags_of(machine_id))
    return detail


# npm registry 最新版缓存(5 分钟):机器页展示「当前 → 最新」用
_claude_latest_cache: dict[str, float | str] = {"at": 0.0, "version": ""}
_CLAUDE_LATEST_TTL = 300.0


@router.get("/api/open-workd/claude-latest")
async def claude_latest(request: Request) -> dict:
    """npm registry 上 Claude Code 的最新版本(控制面代理查询+短缓存)。"""
    _admin(request)
    import time as _time
    import urllib.request as _ur

    now = _time.monotonic()
    if isinstance(_claude_latest_cache["version"], str) and _claude_latest_cache["version"] \
            and now - float(_claude_latest_cache["at"]) < _CLAUDE_LATEST_TTL:
        return {"latest": _claude_latest_cache["version"]}
    try:
        with _ur.urlopen(
            "https://registry.npmjs.org/@anthropic-ai/claude-code/latest", timeout=8
        ) as resp:
            version = json.loads(resp.read()).get("version", "")
    except Exception:
        return {"latest": _claude_latest_cache["version"] or None}
    _claude_latest_cache.update(at=now, version=version)
    return {"latest": version}


@router.get("/api/open-workd/machines/{machine_id}/claude")
async def machine_claude(request: Request, machine_id: str) -> dict:
    """节点上的 Claude Code 实况:节点上找到的是哪一个(claude_command,否则守护进程 PATH)、
    版本、安装方式、最近一次安装/升级任务。

    source=node 来自节点实时查询;节点离线或程序过旧时回落到体检记录(source=assessment),
    这时只有版本;两者都没有 source=none。"""
    _admin(request)
    if not machine_id.isdigit():
        raise HTTPException(404, f"machine {machine_id} not found")
    service = _service(request)
    node_id = int(machine_id)
    try:
        service.get_node_view(node_id)
    except NodeNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    info = await service.claude_info(node_id)
    online = service.registry.is_online(node_id)
    if info is not None:
        return {**info, "source": "node", "online": online}
    version = service.claude_version(node_id)
    ready = service.claude_ready(node_id)
    if version is None and ready is None:
        source, found = "none", None
    else:
        source, found = "assessment", bool(ready)
    return {
        "source": source, "online": online, "found": found, "command": "",
        "bin": None, "version": version, "install_kind": None, "prefix": None, "job": None,
    }


@router.post("/api/open-workd/machines/{machine_id}/upgrade-claude")
async def machine_upgrade_claude(request: Request, machine_id: str):
    """在节点上安装/升级 Claude Code,ndjson 流式回进度(一行一事件):

    start(升级前版本、节点上找到的是哪一个)→ log(节点输出,增量)→ done | error。

    没装就装(平台目录,不改系统环境);已装按原路径原地升级;认不出安装方式则不动手并说明。
    任务在节点后台跑,控制面断开不打断;重复发起返回同一个任务。"""
    _admin(request)
    if not machine_id.isdigit():
        raise HTTPException(404, f"machine {machine_id} not found")
    service = _service(request)
    node_id = int(machine_id)
    try:
        service.get_node_view(node_id)
    except NodeNotFound as exc:
        raise HTTPException(404, str(exc)) from exc

    def line(event: dict) -> str:
        return json.dumps(event, ensure_ascii=False) + "\n"

    async def stream():
        try:
            async for event in service.upgrade_claude(node_id):
                yield line(event)
        except NodeRevoked as exc:
            yield line({"type": "error", "message": f"机器已吊销:{exc}"})
        except NodeOffline:
            yield line({"type": "error", "message": "机器当前离线,安装/升级需要在线"})
        except ClaudeUpgradeFailed as exc:
            yield line({"type": "error", "message": str(exc)})

    return StreamingResponse(
        stream(), media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/api/open-workd/machines/{machine_id}", response_model=MachineDetail)
async def machine_get(request: Request, machine_id: str) -> MachineDetail:
    _admin(request)
    detail = _detail(request, _service(request), machine_id)
    if detail.id == SERVER_MACHINE_ID:
        detail.claude_version = await _server_cc_version(request)
    return detail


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


class MachineTagsBody(BaseModel):
    tags: list[str]


@router.put("/api/open-workd/machines/{machine_id}/tags", response_model=MachineDetail)
async def machine_tags_put(
    request: Request, machine_id: str, body: MachineTagsBody
) -> MachineDetail:
    """整体替换用户标签(服务器与节点都能打);吊销的机器只读。"""
    _admin(request)
    service = _service(request)
    try:
        service.set_machine_tags(machine_id, body.tags)
    except NodeNotFound as exc:
        raise HTTPException(404, str(exc)) from exc
    except NodeRevoked as exc:
        raise HTTPException(409, str(exc)) from exc
    except InvalidTags as exc:
        raise HTTPException(422, str(exc)) from exc
    return _detail(request, service, machine_id)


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
        except (RuntimeError, WebSocketDisconnect):
            # 对端先走了(如节点收到吊销指令后自毁并断开):已经关闭,不是错误
            logger.debug("open-workd websocket already closed (code=%s)", code)


# ---------------------------------------------------------------- 一键接入(SSH)
NAME_PATTERN = "^[A-Za-z0-9._-]{1,64}$"
SERVER_URL_PATTERN = r"^https?://\S+$"
DEFAULT_WORK_DIR = "~/workspace"


class SshAuthBody(BaseModel):
    method: Literal["password", "key"]
    password: str | None = None
    private_key: str | None = None  # 私钥内容
    key_path: str | None = None  # 控制面机器上的私钥文件路径
    passphrase: str | None = None

    @model_validator(mode="after")
    def _credential_present(self) -> SshAuthBody:
        if self.method == "password" and not self.password:
            raise ValueError("password is required when method is 'password'")
        if self.method == "key" and not (self.private_key or self.key_path):
            raise ValueError("private_key or key_path is required when method is 'key'")
        return self


class SshBody(BaseModel):
    host: Annotated[str, Field(min_length=1, max_length=253)]
    port: Annotated[int, Field(ge=1, le=65535)] = 22
    user: Annotated[str, Field(min_length=1, max_length=64)]
    auth: SshAuthBody


class EnrollJobBody(BaseModel):
    name: Annotated[str, Field(pattern=NAME_PATTERN)]
    label: Label = Label.remote
    ssh: SshBody
    work_dir: Annotated[str, Field(min_length=1, max_length=512)] = DEFAULT_WORK_DIR
    server_url: Annotated[str, Field(pattern=SERVER_URL_PATTERN, max_length=512)]
    # 远端重装系统后主机指纹必变:用户确认后带 true 覆盖旧记录
    replace_host_key: bool = False
    # 吊销同名旧节点并清掉远端旧身份后重装(要求同名节点来自同一 SSH 目标)
    reinstall: bool = False


class EnrollJobCreated(BaseModel):
    job_id: str


class JobLogItem(BaseModel):
    seq: int
    text: str


class JobErrorItem(BaseModel):
    code: str
    message: str


class EnrollJobResponse(BaseModel):
    state: str
    step: str | None
    log: list[JobLogItem]
    error: JobErrorItem | None
    assessment: dict[str, Any] | None
    node_id: int | None


class EnrollJobCancelled(BaseModel):
    cancelled: bool


def _jobs(request: Request) -> EnrollJobService:
    jobs: EnrollJobService | None = getattr(request.app.state, "enroll_jobs", None)
    if jobs is None:
        raise HTTPException(503, "一键接入能力未装配")
    return jobs


def _job_response(view: JobView) -> EnrollJobResponse:
    return EnrollJobResponse(
        state=view.state.value,
        step=view.step,
        log=[JobLogItem(seq=line.seq, text=line.text) for line in view.log],
        error=None if view.error is None else JobErrorItem(
            code=view.error.code, message=view.error.message
        ),
        assessment=view.assessment,
        node_id=view.node_id,
    )


@router.post("/api/open-workd/enroll-jobs", response_model=EnrollJobCreated)
async def enroll_job_create(request: Request, body: EnrollJobBody) -> EnrollJobCreated:
    _admin(request)
    auth = body.ssh.auth
    spec = EnrollJobSpec(
        name=body.name,
        label=body.label.value,
        target=SshTarget(host=body.ssh.host, port=body.ssh.port, user=body.ssh.user),
        credential=SshCredential(
            password=auth.password if auth.method == "password" else None,
            private_key=auth.private_key if auth.method == "key" else None,
            key_path=auth.key_path if auth.method == "key" else None,
            passphrase=auth.passphrase if auth.method == "key" else None,
        ),
        work_dir=body.work_dir,
        server_url=body.server_url,
        replace_host_key=body.replace_host_key,
        reinstall=body.reinstall,
    )
    try:
        return EnrollJobCreated(job_id=_jobs(request).start(spec))
    except NodeNameTaken as exc:
        raise HTTPException(
            409, {"code": ErrorCode.NAME_TAKEN.value, "message": str(exc)}
        ) from exc
    except TooManyJobs as exc:
        raise HTTPException(
            409, {"code": ErrorCode.TOO_MANY_JOBS.value, "message": str(exc)}
        ) from exc
    except BundleMissing as exc:
        raise HTTPException(
            503, {"code": ErrorCode.BUNDLE_MISSING.value, "message": str(exc)}
        ) from exc


@router.get("/api/open-workd/enroll-jobs/{job_id}", response_model=EnrollJobResponse)
async def enroll_job_get(request: Request, job_id: str) -> EnrollJobResponse:
    _admin(request)
    view = _jobs(request).get(job_id)
    if view is None:
        raise HTTPException(404, f"enroll job {job_id} not found")
    return _job_response(view)


@router.post("/api/open-workd/enroll-jobs/{job_id}/cancel", response_model=EnrollJobCancelled)
async def enroll_job_cancel(request: Request, job_id: str) -> EnrollJobCancelled:
    _admin(request)
    jobs = _jobs(request)
    if jobs.get(job_id) is None:
        raise HTTPException(404, f"enroll job {job_id} not found")
    return EnrollJobCancelled(cancelled=jobs.cancel(job_id))


@router.websocket(WS_PATH)
async def open_workd_ws(websocket: WebSocket) -> None:
    service: OpenWorkdService | None = getattr(websocket.app.state, "open_workd", None)
    if service is None:
        await websocket.close(code=1013)
        return
    await websocket.accept()
    await service.serve_connection(_StarletteConnection(websocket))
