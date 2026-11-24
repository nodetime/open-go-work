"""上游探测用例:按 provider 前缀构造请求(纯函数)+ 探测/拉列表的传输层行为。

MockTransport 假上游:探测 2xx 即通(思考模型 max_tokens=1 不吐字也算链路通)、
非 2xx/网络错不通;拉列表解析 data[].id。
"""
from __future__ import annotations

import httpx
import pytest

from domain.model_router import ModelEntry
from infrastructure.model_probe import (
    build_probe_request,
    fetch_upstream,
    probe_model,
)


def test_anthropic前缀_走v1_messages与x_api_key():
    req = build_probe_request("anthropic/glm-5.3", "https://open.bigmodel.cn/api/anthropic",
                              api_key="sk-1")
    assert req.url == "https://open.bigmodel.cn/api/anthropic/v1/messages"
    assert req.headers["x-api-key"] == "sk-1"
    assert req.headers["anthropic-version"]  # anthropic 协议必备头
    assert req.json_body["model"] == "glm-5.3"  # 前缀剥掉,上游只认裸名
    assert req.json_body["max_tokens"] == 1


def test_openai前缀_走chat_completions与Bearer():
    req = build_probe_request("openai/glm-4.7", "https://api.example.com/v4",
                              api_key="sk-2")
    assert req.url == "https://api.example.com/v4/chat/completions"
    assert req.headers["authorization"] == "Bearer sk-2"
    assert req.json_body["model"] == "glm-4.7"


def test_裸模型名_当openai风格处理():
    req = build_probe_request("glm-4.7", "https://api.example.com", api_key="sk-3")
    assert req.url.endswith("/chat/completions")
    assert req.json_body["model"] == "glm-4.7"


def _client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_探测2xx即通_带延迟():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"content": []})  # 思考截断也算通
    async with _client(handler) as c:
        r = await probe_model(
            ModelEntry(alias="glm-5.3", litellm_model="anthropic/glm-5.3",
                       base_url="https://x.cn", api_key="sk-1"), client=c)
    assert r.ok is True and r.latency_ms >= 0 and "200" in r.detail


async def test_探测401不通_带错误摘要():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})
    async with _client(handler) as c:
        r = await probe_model(
            ModelEntry(alias="glm-5.3", litellm_model="anthropic/glm-5.3",
                       base_url="https://x.cn", api_key="sk-bad"), client=c)
    assert r.ok is False and "401" in r.detail and "bad key" in r.detail


async def test_探测缺凭据_不发网络请求():
    r = await probe_model(
        ModelEntry(alias="m", litellm_model="anthropic/m", base_url="", api_key=""))
    assert r.ok is False and "base_url" in r.detail


async def test_探测网络错_异常转结果不炸穿():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")
    async with _client(handler) as c:
        r = await probe_model(
            ModelEntry(alias="m", litellm_model="anthropic/m",
                       base_url="https://x.cn", api_key="sk"), client=c)
    assert r.ok is False and "refused" in r.detail


async def test_拉上游列表_解析id():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/v1/models")
        return httpx.Response(200, json={"data": [{"id": "glm-5.3"}, {"id": "glm-5.3-flash"}]})
    async with _client(handler) as c:
        ids = await fetch_upstream("https://x.cn", "sk-1", client=c)
    assert ids == ["glm-5.3", "glm-5.3-flash"]


async def test_拉上游列表_网络错上抛():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")
    with pytest.raises(httpx.HTTPError):
        async with _client(handler) as c:
            await fetch_upstream("https://x.cn", "sk-1", client=c)
