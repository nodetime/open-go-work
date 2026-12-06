"""模型目录与技能包域路由:模型 CRUD/探测/上游同步 + 技能包清单。

12-05 routes.py 拆分第三刀:技能包+模型两节迁出,行为零变化;
共享符号 _admin 单向引自 api/auth;由主路由 include(测试零改动)。
"""

from fastapi import APIRouter, HTTPException, Request
from httpx import HTTPError as HttpxHTTPError

from api.auth import require_admin as _admin  # 薄代理同源(api/routes._admin 的本体)
from api.schemas import (
    GatewayStatus,
    GatewaySyncResponse,
    ModelCreateIn,
    ModelDraftProbeIn,
    ModelItem,
    ModelPatchIn,
    ModelsResponse,
    ProbeResultOut,
    SkillPackItem,
    UpstreamModelItem,
    UpstreamModelsResponse,
)
from api.state import state  # 类型化服务定位器(12-05)
from application.ports import ModelProber, ModelStore
from domain.model_router import ModelEntry
from domain.skill_router import SkillPack

router = APIRouter()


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
    return _pack_items(state(request).skill_packs.list_packs())


@router.post("/api/packs", response_model=None)
async def packs_upsert(request: Request, name: str, title: str = "",
                       alias: str = "", keywords: str = "") -> object:
    """目录 upsert:keywords 逗号分隔。目录须与 pack_root 下实际目录同名。"""
    _admin(request)
    kws = tuple(k.strip() for k in keywords.split(",") if k.strip())
    state(request).skill_packs.upsert_pack(
        name.strip()[:32], title.strip()[:64], alias=alias.strip()[:32], keywords=kws
    )
    return {"ok": True}


@router.delete("/api/packs", response_model=None)
async def packs_delete(request: Request, name: str) -> object:
    _admin(request)
    if not state(request).skill_packs.delete_pack(name):
        raise HTTPException(404, "包不存在")
    return {"ok": True}


# ---------------------------------------------------------------- 模型(网关目录)
def _model_item(e: ModelEntry, synced: bool | None = None) -> ModelItem:
    return ModelItem(
        id=e.id,
        alias=e.alias,
        litellm_model=e.litellm_model,
        base_url=e.base_url,
        has_key=bool(e.api_key),  # 密钥不回传,只报「已配置」
        is_default=e.is_default,
        is_vision=e.is_vision,
        enabled=e.enabled,
        remark=e.remark,
        context_window=e.context_window,
        synced=synced,
    )


@router.get("/api/models", response_model=ModelsResponse)
async def models_list(request: Request) -> ModelsResponse:
    """模型目录 + 网关状态(管理台模型页一屏取全;密钥不回传)。

    synced(2026-12-06 表驱动):external 形态实时查一次网关 /v1/models
    对比得出(本地毫秒级);网关不可达 → None(灰点),不因此报错。
    """
    _admin(request)
    store: ModelStore = state(request).models
    gateway = state(request).gateway
    synced_map = await gateway.sync_status()  # local 形态/不可达 → None
    return ModelsResponse(
        gateway=GatewayStatus(state=gateway.state(), port=gateway.port()),
        models=[_model_item(e, synced_map.get(e.alias) if synced_map else None)
                for e in store.list_all()],
    )


def _gateway_status(request: Request) -> GatewayStatus:
    return GatewayStatus(state=state(request).gateway.state(),
                         port=state(request).gateway.port())


@router.post("/api/gateway/start", response_model=GatewayStatus)
async def gateway_start(request: Request) -> GatewayStatus:
    """手动启动网关(幂等:running 时 no-op;await 到状态结算,最长约 30s)。"""
    _admin(request)
    gw = state(request).gateway
    if not gw.is_running():
        await gw.start()
    return _gateway_status(request)


@router.post("/api/gateway/stop", response_model=GatewayStatus)
async def gateway_stop(request: Request) -> GatewayStatus:
    """手动停止网关:CC 消息链路将抛 GatewayUnavailableError(不降级直连,
    ADR-014 D2);解读类功能走 model_config 直连通道。"""
    _admin(request)
    await state(request).gateway.stop()
    return _gateway_status(request)


@router.post("/api/gateway/sync", response_model=GatewaySyncResponse)
async def gateway_sync(request: Request) -> GatewaySyncResponse:
    """手动对账(2026-12-06 表驱动,决策 D3 c 的手动兜底):把 model_config
    表的 enabled 条目全量投影进网关 DB(external 形态;local 形态的同步
    通道是 yaml 渲染,此端点返回三张空清单)。失败清单不掩——前端照实展示。
    """
    _admin(request)
    gw = state(request).gateway
    r = await gw.reconcile_models()
    return GatewaySyncResponse(
        state=gw.state(), port=gw.port(),
        synced=r.synced, removed=r.removed, failed=r.failed,
    )


@router.get("/api/models/{model_id}/key")
async def models_key(request: Request, model_id: int) -> dict:
    """按需查看模型密钥明文(2026-11-23:列表接口照旧永不回传,三不原则
    不破;单条查看是显式动作,语义等同凭证页的显示——管理台前端小眼睛)。"""
    _admin(request)
    entry = next(
        (x for x in state(request).models.list_all() if x.id == model_id), None)
    if entry is None:
        raise HTTPException(404, "模型不存在")
    return {"api_key": entry.api_key}


def _reject_url_key(api_key: str) -> None:
    """API Key 栏拒收 URL(11-23 实案:本服务地址被粘进 Key 栏存库,probe 恒 401)。"""
    if api_key.strip().startswith(("http://", "https://")):
        raise HTTPException(
            422, "API Key 不能是 URL——是不是把地址粘到 Key 栏了?")


@router.post("/api/models", response_model=ModelItem)
async def models_create(request: Request, body: ModelCreateIn) -> ModelItem:
    """新增模型条目;置默认/视觉位时经 store 先清后置收回旧行,随后热重启网关。"""
    _admin(request)
    _reject_url_key(body.api_key)
    store: ModelStore = state(request).models
    try:
        mid = store.create(
            ModelEntry(
                alias=body.alias.strip()[:64],
                litellm_model=body.litellm_model.strip()[:128],
                base_url=body.base_url.strip()[:256],
                api_key=body.api_key,
                is_default=body.is_default,
                is_vision=body.is_vision,
                enabled=body.enabled,
                remark=body.remark.strip()[:128],
                context_window=max(0, body.context_window),
            )
        )
    except ValueError as e:  # alias 冲突
        raise HTTPException(409, str(e)) from e
    # 挂账收回:复用 update 的先清后置,清掉其他行的同位(update 会清掉
    # create 刚写入的其他行 default/vision,再置回本行——语义正确)
    if body.is_default:
        store.update(mid, is_default=True)
    if body.is_vision:
        store.update(mid, is_vision=True)
    await state(request).gateway.restart()  # T9 挂账:首个调用方,await 到状态结算
    entry = store.get(mid)
    assert entry is not None  # 开头刚创建,delete 不可能在中间发生
    return _model_item(entry)


@router.patch("/api/models/{model_id}", response_model=ModelItem)
async def models_patch(
    request: Request, model_id: int, body: ModelPatchIn
) -> ModelItem:
    """部分更新:未传不动;api_key 非空=更新、空串=不变(清除走 DELETE);后热重启网关。"""
    _admin(request)
    store: ModelStore = state(request).models
    if store.get(model_id) is None:
        raise HTTPException(404, f"模型 {model_id} 不存在")
    fields = body.model_dump(exclude_unset=True)
    # 显式 null 一律拒绝:null ≠ 未传 ≠ 空串,无契约;api_key null 否则旁路清除密钥,
    # bool 字段 null 则把列写 None(响应校验 500)——统一在入口闭掉
    for key, val in fields.items():
        if val is None:
            raise HTTPException(422, f"字段 {key} 不接受 null")
        if key == "context_window":
            fields[key] = max(0, val)  # 窗口非负;0 = 清回自动映射
    if "alias" in fields:
        raise HTTPException(422, "alias 不支持修改(删除重建)")
    if fields.get("api_key") == "":
        fields.pop("api_key")  # 空串 = 不变;不允许经 PATCH 清 key
    if "api_key" in fields:
        _reject_url_key(fields["api_key"])
    if fields:  # 置 is_default/is_vision 时 store 先清后置,唯一性成立
        store.update(model_id, **fields)
        await state(request).gateway.restart()  # no-op(null 检查/空串 pop 后无字段)不重启
    entry = store.get(model_id)
    assert entry is not None  # 开头已校验存在,patch 不会删行
    return _model_item(entry)


@router.delete("/api/models/{model_id}", response_model=None)
async def models_delete(request: Request, model_id: int) -> object:
    """删除模型条目(密钥随行删除,唯一的清 key 通道);后热重启网关。"""
    _admin(request)
    store: ModelStore = state(request).models
    if not store.delete(model_id):
        raise HTTPException(404, f"模型 {model_id} 不存在")
    await state(request).gateway.restart()
    return {"ok": True}


@router.post("/api/models/probe", response_model=ProbeResultOut)
async def models_draft_probe(request: Request, body: ModelDraftProbeIn) -> ProbeResultOut:
    """表单直测:保存前用表单值打上游——不落库、不重启网关。

    编辑态表单 key 恒从空开始:id 带上且 key 留空时,借库存条目的凭据
    (改了 base_url/模型名想先试试连通,key 没动就不用重粘)。
    """
    _admin(request)
    store: ModelStore = state(request).models
    saved = store.get(body.id) if body.id is not None else None
    if body.id is not None and saved is None:
        raise HTTPException(404, f"模型 {body.id} 不存在")
    entry = ModelEntry(
        alias=(body.alias or (saved.alias if saved else "")).strip() or "draft",
        litellm_model=(body.litellm_model
                       or (saved.litellm_model if saved else "")).strip(),
        base_url=body.base_url.strip() or (saved.base_url if saved else ""),
        api_key=body.api_key.strip() or (saved.api_key if saved else ""),
    )
    prober: ModelProber = state(request).prober
    r = await prober.probe(entry)
    return ProbeResultOut(ok=r.ok, latency_ms=r.latency_ms, detail=r.detail)


@router.post("/api/models/{model_id}/probe", response_model=ProbeResultOut)
async def models_probe(request: Request, model_id: int) -> ProbeResultOut:
    """探测单条可用性:直打上游(不依赖网关状态,网关挂时正好定位);只读不动网关。"""
    _admin(request)
    store: ModelStore = state(request).models
    entry = store.get(model_id)
    if entry is None:
        raise HTTPException(404, f"模型 {model_id} 不存在")
    prober: ModelProber = state(request).prober
    r = await prober.probe(entry)
    return ProbeResultOut(ok=r.ok, latency_ms=r.latency_ms, detail=r.detail)


@router.get("/api/models/upstream", response_model=UpstreamModelsResponse)
async def models_upstream(request: Request) -> UpstreamModelsResponse:
    """拉上游最新模型列表:凭据取首个带凭据的启用条目;标注是否已在目录。"""
    _admin(request)
    store: ModelStore = state(request).models
    entry = next(
        (e for e in store.list_all() if e.enabled and e.base_url and e.api_key), None)
    if entry is None:
        raise HTTPException(
            400, "无启用条目带凭据:先跑 scripts/seed_models.py 或先配一条")
    try:
        prober: ModelProber = state(request).prober
        ids = await prober.fetch_models(entry.base_url, entry.api_key)
    except HttpxHTTPError as e:
        raise HTTPException(502, f"上游不可达: {e}") from e
    catalog = {e.alias for e in store.list_all()}
    return UpstreamModelsResponse(
        base_url=entry.base_url,
        models=[UpstreamModelItem(id=i, in_catalog=i in catalog) for i in ids],
    )
