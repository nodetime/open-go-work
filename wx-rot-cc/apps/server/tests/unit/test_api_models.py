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


class FakeGateway:
    """网关替身:记录 restart 次数;state 恒 running。"""

    def __init__(self) -> None:
        self.restarts = 0

    def state(self) -> str:
        return "running"

    async def restart(self) -> None:
        self.restarts += 1


@pytest.fixture()
def env(tmp_path: Path):
    """app + 模型 store(文件 SQLite)+ FakeGateway 注入 app.state。"""
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    models = SqliteModelStore(engine)
    gateway = FakeGateway()
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k", gateway_port=4600)
    app.state.models = models
    app.state.gateway = gateway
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
