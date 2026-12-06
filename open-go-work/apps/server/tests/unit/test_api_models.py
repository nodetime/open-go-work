"""模型 API 用例:最小 FastAPI app(不 import main,避免拉起 ilink bridge)+ 文件内存库。

覆盖:CRUD、api_key 三不(不回传/空串不变/不可清除)、default/vision 唯一位经 API
挂账收回(T4)、三个写操作后网关热重启(T9 挂账:restart 首个调用方)。
"""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from config import Settings
from domain.model_router import ModelEntry
from infrastructure.db import make_engine
from infrastructure.repositories import SqliteModelStore


class FakeProber:
    """探测替身:可编程结果;记录被探测条目与所用凭据。"""

    def __init__(self):
        self.probed: list[str] = []
        self.creds: list[tuple[str, str, str]] = []  # (alias, base_url, api_key)
        self.fetched: dict[str, str] | None = None
        self.upstream: list[str] = []
        self.error: Exception | None = None

    async def probe(self, entry):
        from domain.model_probe import ProbeResult
        self.probed.append(entry.alias)
        self.creds.append((entry.alias, entry.base_url, entry.api_key))
        return ProbeResult(True, 12, f"HTTP 200 · {entry.alias} 链路通")

    async def fetch_models(self, base_url, api_key):
        if self.error is not None:
            raise self.error
        self.fetched = {"url": base_url, "key": api_key}
        return self.upstream


class FakeGateway:
    """网关替身:记录 restart/start/stop 次数;state 可切换(初始 running)。

    2026-12-06 表驱动:补 sync_status/reconcile_models(路由列表与手动
    对账端点要调);synced_map 可编程,None=网关不可达/local 形态。
    """

    def __init__(self) -> None:
        self.restarts = 0
        self.starts = 0
        self.stops = 0
        self.syncs = 0
        self._state = "running"
        self.synced_map: dict[str, bool] | None = None

    def state(self) -> str:
        return self._state

    def port(self) -> int:
        return 4600

    def is_running(self) -> bool:
        return self._state == "running"

    async def start(self) -> None:
        self.starts += 1
        self._state = "running"

    async def stop(self) -> None:
        self.stops += 1
        self._state = "off"

    async def restart(self) -> None:
        self.restarts += 1

    async def sync_status(self) -> dict[str, bool] | None:
        return self.synced_map

    async def reconcile_models(self):
        from infrastructure.gateway_sync import SyncReport

        self.syncs += 1
        return SyncReport(synced=["glm"], removed=[], failed=[])


@pytest.fixture()
def env(tmp_path: Path):
    """app + 模型 store(文件 SQLite)+ FakeGateway 注入 app.state。"""
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    models = SqliteModelStore(engine)
    gateway = FakeGateway()
    prober = FakeProber()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k", gateway_port=4600)
    app.state.models = models
    app.state.gateway = gateway
    app.state.prober = prober
    client = TestClient(app, headers={"x-admin-key": "k"})
    return client, models, gateway


def test_列表与网关状态_密钥不回传(env):
    client, _models, _gateway = env
    _models.create(
        ModelEntry(
            alias="glm", litellm_model="zhipu/glm-4.7",
            base_url="https://open.bigmodel.cn/api/paas/v4",
            api_key="sk-secret", is_default=True, remark="旗舰",
        )
    )
    _models.create(ModelEntry(alias="kimi", litellm_model="moonshot/kimi-k2"))

    r = client.get("/api/models")
    assert r.status_code == 200
    body = r.json()
    assert body["gateway"] == {"state": "running", "port": 4600}
    items = body["models"]
    assert [m["alias"] for m in items] == ["glm", "kimi"]
    glm, kimi = items
    assert glm["id"] > 0 and kimi["id"] > 0 and glm["id"] != kimi["id"]
    assert glm["is_default"] is True and glm["is_vision"] is False
    assert glm["has_key"] is True and kimi["has_key"] is False
    assert "api_key" not in glm  # 三不之一:密钥不回传
    assert glm["base_url"].startswith("https://") and glm["remark"] == "旗舰"


def test_创建默认条目收回旧默认(env):
    client, models, _gateway = env
    models.create(ModelEntry(alias="old", litellm_model="x", is_default=True))

    r = client.post(
        "/api/models",
        json={"alias": "glm", "litellm_model": "zhipu/glm-4.7", "is_default": True},
    )
    assert r.status_code == 200
    item = r.json()
    assert item["alias"] == "glm" and item["is_default"] is True and item["has_key"] is False
    # 挂账收回:新默认落地,旧默认被清(store 先清后置)
    assert [e.alias for e in models.list_all() if e.is_default] == ["glm"]


def test_创建同名冲突409(env):
    client, _models, _gateway = env
    assert (
        client.post("/api/models", json={"alias": "glm", "litellm_model": "x"}).status_code
        == 200
    )
    r = client.post("/api/models", json={"alias": "glm", "litellm_model": "y"})
    assert r.status_code == 409


def test_补丁只动传了的字段(env):
    client, _models, _gateway = env
    mid = client.post(
        "/api/models",
        json={"alias": "glm", "litellm_model": "zhipu/glm-4.7", "is_default": True},
    ).json()["id"]

    r = client.patch(f"/api/models/{mid}", json={"remark": "旗舰", "enabled": False})
    assert r.status_code == 200
    item = r.json()
    assert item["remark"] == "旗舰" and item["enabled"] is False
    assert item["is_default"] is True and item["litellm_model"] == "zhipu/glm-4.7"  # 未传不动

    # 补丁置默认位同样经 store 收回其他行(API 路径唯一性成立)
    other = client.post("/api/models", json={"alias": "kimi", "litellm_model": "y"}).json()
    client.patch(f"/api/models/{other['id']}", json={"is_default": True})
    assert client.get("/api/models").json()["models"][0]["is_default"] is False

    assert client.patch("/api/models/9999", json={"remark": "x"}).status_code == 404
    # alias 不可改(删除重建);store 不支持改名,显式 422 而非 500
    assert client.patch(f"/api/models/{mid}", json={"alias": "new"}).status_code == 422


def test_补丁空串key不改变(env):
    client, models, _gateway = env
    mid = client.post(
        "/api/models",
        json={"alias": "glm", "litellm_model": "x", "api_key": "sk-1"},
    ).json()["id"]

    r = client.patch(f"/api/models/{mid}", json={"api_key": "", "remark": "改备注"})
    assert r.status_code == 200
    assert r.json()["has_key"] is True  # 空串 = 不变
    entry = models.get(mid)
    assert entry is not None and entry.api_key == "sk-1"  # 库里原值还在


def test_补丁显式null一律422(env):
    """显式 null 无契约(null ≠ 未传 ≠ 空串),一律 422;api_key null 不得旁路清除。"""
    client, models, _gateway = env
    mid = client.post(
        "/api/models",
        json={"alias": "glm", "litellm_model": "x", "api_key": "sk-1"},
    ).json()["id"]

    r = client.patch(f"/api/models/{mid}", json={"api_key": None})
    assert r.status_code == 422
    entry = models.get(mid)
    assert entry is not None and entry.api_key == "sk-1"  # 库中密钥未被旁路清除
    assert client.get("/api/models").json()["models"][0]["has_key"] is True

    # 同根:bool 字段显式 null 也会把列写 None(响应校验 500),一并拒绝
    assert client.patch(f"/api/models/{mid}", json={"enabled": None}).status_code == 422
    assert client.patch(f"/api/models/{mid}", json={"is_default": None}).status_code == 422


def test_noop补丁不落库不重启(env):
    """I4:清理后(fields 为空)的 no-op PATCH 直接返回现状,不重启网关。"""
    client, _models, gateway = env
    mid = client.post(
        "/api/models", json={"alias": "glm", "litellm_model": "x", "api_key": "sk-1"}
    ).json()["id"]
    assert gateway.restarts == 1  # POST 触发过一次

    r = client.patch(f"/api/models/{mid}", json={"api_key": ""})  # 空串 = 不变 → no-op
    assert r.status_code == 200
    assert r.json()["alias"] == "glm" and r.json()["has_key"] is True
    assert gateway.restarts == 1  # 未重启


def test_删除后条目消失(env):
    client, models, _gateway = env
    mid = client.post("/api/models", json={"alias": "glm", "litellm_model": "x"}).json()["id"]

    assert client.delete(f"/api/models/{mid}").status_code == 200
    assert models.list_all() == []
    assert client.get("/api/models").json()["models"] == []
    assert client.delete(f"/api/models/{mid}").status_code == 404


def test_每个写操作都热重启(env):
    client, _models, gateway = env
    assert gateway.restarts == 0

    mid = client.post(
        "/api/models", json={"alias": "glm", "litellm_model": "x"}
    ).json()["id"]
    assert gateway.restarts == 1  # POST → restart
    client.patch(f"/api/models/{mid}", json={"remark": "旗舰"})
    assert gateway.restarts == 2  # PATCH → restart
    client.delete(f"/api/models/{mid}")
    assert gateway.restarts == 3  # DELETE → restart
    client.get("/api/models")
    assert gateway.restarts == 3  # GET 不触发


def test_探测不存在_404(env):
    client, _models, _gateway = env
    assert client.post("/api/models/99/probe").status_code == 404


def test_探测透传结果_不触发网关重启(env, monkeypatch):
    client, _models, gateway = env
    mid = client.post(
        "/api/models", json={"alias": "glm", "litellm_model": "anthropic/glm-5.3",
                             "base_url": "https://x.cn", "api_key": "sk-1"}
    ).json()["id"]
    prober = client.app.state.prober
    baseline = gateway.restarts  # 创建条目本身已触发过一次
    r = client.post(f"/api/models/{mid}/probe")
    assert r.status_code == 200
    assert r.json() == {"ok": True, "latency_ms": 12, "detail": "HTTP 200 · glm 链路通"}
    assert prober.probed == ["glm"]  # 探测的是该行条目
    assert gateway.restarts == baseline  # 只读探测不动网关


def test_上游列表_目录空无凭据_400(env):
    client, _models, _gateway = env
    r = client.get("/api/models/upstream")
    assert r.status_code == 400
    assert "先配" in r.json()["detail"] or "种子" in r.json()["detail"]


def test_上游列表_标注已入库与凭据来源(env):
    client, _models, _gateway = env
    client.post("/api/models", json={"alias": "glm-5.3", "litellm_model": "anthropic/glm-5.3",
                                     "base_url": "https://x.cn", "api_key": "sk-1"})
    prober = client.app.state.prober
    prober.upstream = ["glm-5.3", "glm-5.3-flashx"]
    r = client.get("/api/models/upstream")
    assert r.status_code == 200
    body = r.json()
    assert body["base_url"] == "https://x.cn"
    assert body["models"] == [{"id": "glm-5.3", "in_catalog": True},
                              {"id": "glm-5.3-flashx", "in_catalog": False}]
    assert prober.fetched == {"url": "https://x.cn", "key": "sk-1"}  # 用启用条目的凭据


def test_上游列表_上游不可达_502(env):
    client, _models, _gateway = env
    client.post("/api/models", json={"alias": "g", "litellm_model": "anthropic/g",
                                     "base_url": "https://x.cn", "api_key": "sk"})
    import httpx
    client.app.state.prober.error = httpx.ConnectError("refused")
    assert client.get("/api/models/upstream").status_code == 502


def test_网关手动启停_幂等与状态回传(env):
    """start 幂能(running 时 no-op)、stop 真停;端点回传 GatewayStatus 供前端刷新。"""
    client, _models, gateway = env
    # 初始 running:start 应幂等(不重复拉起)
    r = client.post("/api/gateway/start")
    assert r.status_code == 200
    assert r.json() == {"state": "running", "port": 4600}
    assert gateway.starts == 0  # 已在跑,no-op

    r = client.post("/api/gateway/stop")
    assert r.status_code == 200
    assert r.json() == {"state": "off", "port": 4600}
    assert gateway.stops == 1

    # off → start 真启动(litellm 未装/无启用条目时服务端如实落 off,前端照实展示)
    r = client.post("/api/gateway/start")
    assert r.json()["state"] == "running"
    assert gateway.starts == 1


def test_表单直测_不落库不碰网关(env):
    """保存前试连:POST /api/models/probe 用表单值直打上游,零写入零重启。"""
    client, models, gateway = env
    prober = client.app.state.prober
    r = client.post("/api/models/probe", json={
        "alias": "glm-x", "litellm_model": "anthropic/glm-x",
        "base_url": "https://x.cn", "api_key": "sk-draft"})
    assert r.status_code == 200
    assert r.json()["ok"] is True and "glm-x" in prober.probed
    assert all(e.alias != "glm-x" for e in models.list_all())  # 未落库
    assert gateway.restarts == 0  # 未动网关


def test_表单直测_编辑态留空key用库存凭据(env):
    """编辑表单 key 恒从空开始:直测带 id 且 key 空时,用库存 key 打上游。"""
    client, _models, _gateway = env
    prober: FakeProber = client.app.state.prober
    mid = client.post("/api/models", json={
        "alias": "glm", "litellm_model": "anthropic/glm",
        "base_url": "https://x.cn", "api_key": "sk-saved"}).json()["id"]
    prober.probed.clear()
    r = client.post("/api/models/probe", json={
        "id": mid, "alias": "glm", "litellm_model": "anthropic/glm",
        "base_url": "https://x.cn", "api_key": ""})
    assert r.status_code == 200 and r.json()["ok"] is True
    assert prober.creds[-1] == ("glm", "https://x.cn", "sk-saved")


def test_创建时key长得像URL_422(env):
    """11-23 实案:本服务地址被粘进 Key 栏存库,probe 恒 401——入口闭掉。"""
    client, models, _gateway = env
    r = client.post("/api/models", json={
        "alias": "glm-5.4", "litellm_model": "anthropic/glm-5.4",
        "base_url": "https://open.bigmodel.cn/api/anthropic",
        "api_key": "http://8.218.79.152:8300/"})
    assert r.status_code == 422
    assert all(e.alias != "glm-5.4" for e in models.list_all())


def test_补丁时key长得像URL_422(env):
    client, _models, _gateway = env
    mid = client.post("/api/models", json={
        "alias": "glm", "litellm_model": "anthropic/glm",
        "base_url": "https://x.cn", "api_key": "sk-1"}).json()["id"]
    r = client.patch(f"/api/models/{mid}", json={"api_key": "https://x.cn/v1"})
    assert r.status_code == 422
