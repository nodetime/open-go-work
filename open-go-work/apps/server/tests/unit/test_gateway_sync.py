"""GatewaySync 单元用例:httpx 全替身(零真网关),锁三件事:
1) /model/info 只认 db=True(种子条目不碰,db=False 不在清单)
2) reconcile 终态=表的 enabled 投影:不要的下架、想要的先删旧再写
   (防 litellm 同名叠加),全流程请求序可断言
3) 失败不炸穿(D1 b):网关不可达/单条失败收集进 report,由下次对账自愈
"""
from __future__ import annotations

import httpx
import pytest

from domain.model_router import ModelEntry
from infrastructure.gateway_sync import GatewaySync


class FakeClient:
    """AsyncClient 替身:按 (method, path) 路由;记录全部请求供断言。"""

    def __init__(self, handler) -> None:
        self._h = handler

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def request(self, method, url, json=None, headers=None):
        return self._h(method, url.replace("http://gw", ""), json)

    async def get(self, url, timeout=None):
        return self._h("GET", url.replace("http://gw", ""), None)


def _resp(status: int, payload: dict | list | None = None) -> httpx.Response:
    import json as _json

    r = httpx.Response(status, content=_json.dumps(payload).encode()
                       if payload is not None else b"")
    r.request = httpx.Request("POST", "http://gw")
    return r


def _info_payload(db_names: list[str], seed_names: list[str]) -> dict:
    """构造 /model/info 返回:db 条目 uuid 形 id,种子条目 hash 形 id。"""
    data = []
    for n in db_names:
        data.append({"model_name": n, "model_info": {"id": f"uuid-{n}", "db_model": True},
                     "litellm_params": {"model": "x"}})
    for n in seed_names:
        data.append({"model_name": n, "model_info": {"id": f"hash-{n}", "db_model": False},
                     "litellm_params": {"model": "y"}})
    return {"data": data}


def sync() -> GatewaySync:
    return GatewaySync("http://gw", "sk-master")


async def test_网关名单_公开视角解析(monkeypatch):
    seen: list[str] = []

    def h(method, path, body):
        seen.append(path)
        return _resp(200, {"data": [{"id": "glm-5.3"}, {"id": "deepseek-flash"}, {"id": ""}]})

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    # 空 id 条目丢弃(不产生 "" 别名)
    assert await sync().gateway_model_names() == {"glm-5.3", "deepseek-flash"}
    assert seen == ["/v1/models"]


async def test_网关不可达_名单返回None不抛(monkeypatch):
    def h(method, path, body):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    assert await sync().gateway_model_names() is None


async def test_db部署清单_只认db条目_种子不进(monkeypatch):
    def h(method, path, body):
        assert path == "/model/info"
        return _resp(200, _info_payload(["deepseek-flash"], ["glm-5.3", "glm-5.4"]))

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    assert await sync().db_deployments() == [("deepseek-flash", "uuid-deepseek-flash")]


async def test_对账_下架停用_写入想要的_先删后写防叠加(monkeypatch):
    """终态=表:off 不在表→delete;on 在表→先 delete 旧条目再 new。"""
    calls: list[tuple[str, dict | None]] = []

    def h(method, path, body):
        calls.append((path, body))
        if path == "/model/info":
            # 网关现状:deepseek-flash(要保留换血)+ deepseek-v4-pro(要下架)
            return _resp(200, _info_payload(["deepseek-flash", "deepseek-v4-pro"], ["glm-5.3"]))
        return _resp(200, {"model_id": "new-id"})

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    entries = [
        ModelEntry(alias="deepseek-flash", litellm_model="anthropic/deepseek-flash",
                   api_key="sk-1", base_url="https://api.deepseek.com/anthropic"),
        ModelEntry(alias="deepseek-v4-pro", litellm_model="anthropic/deepseek-v4-pro",
                   enabled=False),  # 停用 → 下架
        ModelEntry(alias="glm-5.3", litellm_model="anthropic/glm-5.3",
                   api_key="sk-g", base_url="https://open.bigmodel.cn/api/anthropic"),
    ]
    r = await sync().reconcile(entries)
    assert r.ok() is True
    assert sorted(r.synced) == ["deepseek-flash", "glm-5.3"]
    assert r.removed == ["deepseek-v4-pro"]
    # 请求序:info → 下架 v4-pro → 换血删 flash 旧条 → new flash → new glm
    assert calls == [
        ("/model/info", None),
        ("/model/delete", {"id": "uuid-deepseek-v4-pro"}),
        ("/model/delete", {"id": "uuid-deepseek-flash"}),
        ("/model/new", {"model_name": "deepseek-flash", "litellm_params": {
            "model": "anthropic/deepseek-flash", "api_key": "sk-1",
            "api_base": "https://api.deepseek.com/anthropic"}}),
        ("/model/new", {"model_name": "glm-5.3", "litellm_params": {
            "model": "anthropic/glm-5.3", "api_key": "sk-g",
            "api_base": "https://open.bigmodel.cn/api/anthropic"}}),
    ]


async def test_对账_网关不可达_全失败不抛(monkeypatch):
    def h(method, path, body):
        raise httpx.ConnectError("refused")

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    entries = [ModelEntry(alias="on", litellm_model="x")]
    r = await sync().reconcile(entries)
    assert r.failed == ["on"] and r.synced == [] and r.removed == []


async def test_对账_单条new失败_收进failed其余照写(monkeypatch):
    def h(method, path, body):
        if path == "/model/info":
            return _resp(200, _info_payload([], []))
        if path == "/model/new" and body["model_name"] == "bad":
            return _resp(500, {"error": {"message": "upstream boom"}})
        return _resp(200, {"model_id": "id"})

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    entries = [
        ModelEntry(alias="good", litellm_model="g"),
        ModelEntry(alias="bad", litellm_model="b"),
    ]
    r = await sync().reconcile(entries)
    assert r.synced == ["good"] and r.failed == ["bad"]
    assert r.ok() is False


async def test_对账_种子条目永不触碰(monkeypatch):
    """种子(db=False)不在管辖:既不下架也不换血——它是 config 兜底层。"""
    calls: list[tuple[str, dict | None]] = []

    def h(method, path, body):
        calls.append((path, body))
        if path == "/model/info":
            return _resp(200, _info_payload(["deepseek-flash"], ["glm-5.3"]))
        return _resp(200, {})

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    # 表里只有 deepseek-flash(glm 种子只活在 config.yaml,不在表里)
    r = await sync().reconcile([ModelEntry(alias="deepseek-flash", litellm_model="x")])
    assert r.removed == []  # glm-5.3 是种子:即使表里没有也不下架
    assert [c for c in calls if c[0] == "/model/delete"] == [
        ("/model/delete", {"id": "uuid-deepseek-flash"})]  # 只动了自己


async def test_空表对账_只清不留(monkeypatch):
    def h(method, path, body):
        if path == "/model/info":
            return _resp(200, _info_payload(["deepseek-flash", "deepseek-v4-pro"], []))
        return _resp(200, {})

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    r = await sync().reconcile([])
    assert r.synced == [] and sorted(r.removed) == ["deepseek-flash", "deepseek-v4-pro"]


async def test_无凭据条目_只带model参数(monkeypatch):
    """无凭据条目(如本地 ollama)也允许投影:params 只带 model。"""
    calls: list[tuple[str, dict | None]] = []

    def h(method, path, body):
        calls.append((path, body))
        if path == "/model/info":
            return _resp(200, _info_payload([], []))
        return _resp(200, {})

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    r = await sync().reconcile([ModelEntry(alias="local", litellm_model="ollama/q")])
    assert r.synced == ["local"]
    assert calls[-1] == ("/model/new", {"model_name": "local",
                                        "litellm_params": {"model": "ollama/q"}})


@pytest.mark.parametrize("status", [401, 500])
async def test_名单_非2xx返回None(monkeypatch, status):
    def h(method, path, body):
        return _resp(status, {"error": "x"})

    monkeypatch.setattr("infrastructure.gateway_sync.httpx.AsyncClient",
                        lambda *a, **k: FakeClient(h))
    assert await sync().gateway_model_names() is None
