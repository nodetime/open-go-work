"""上游探测:单模型可用性验证 + 拉上游模型列表(均直打上游,不依赖网关状态)。

直连而非走自家网关的理由:网关 failed 时恰要靠它定位是配置问题还是链路问题。
判定口径:2xx 即通——思考模型 max_tokens=1 不吐字(finish=length)也证明链路通。
组装根(main.py)实例化 HttpProber 注入 app.state.prober,routes 只见协议。
"""
from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from domain.model_probe import ProbeResult
from domain.model_router import ModelEntry

TIMEOUT_SEC = 15.0


@dataclass(frozen=True, slots=True)
class ProbeRequest:
    """一次探测的完整请求(url/headers/body 纯数据,便于直测)。"""

    url: str
    headers: dict[str, str]
    json_body: dict[str, object]


def build_probe_request(
    litellm_model: str, base_url: str, *, api_key: str
) -> ProbeRequest:
    """按 provider 前缀构造极小探测请求;裸名当 openai 风格处理。"""
    name = litellm_model.split("/", 1)[1] if "/" in litellm_model else litellm_model
    if litellm_model.startswith("anthropic/"):
        return ProbeRequest(
            url=base_url.rstrip("/") + "/v1/messages",
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
            json_body={"model": name, "max_tokens": 1,
                       "messages": [{"role": "user", "content": "hi"}]},
        )
    return ProbeRequest(
        url=base_url.rstrip("/") + "/chat/completions",
        headers={"authorization": f"Bearer {api_key}"},
        json_body={"model": name, "max_tokens": 1,
                   "messages": [{"role": "user", "content": "hi"}]},
    )


async def probe_model(
    entry: ModelEntry, *, client: httpx.AsyncClient | None = None
) -> ProbeResult:
    """探测单条目录条目:2xx 通;非 2xx/网络错/缺凭据不通,一律不炸穿。"""
    if not entry.base_url or not entry.api_key:
        return ProbeResult(False, 0, "缺 base_url/api_key,无法探测(编辑补全凭据)")
    req = build_probe_request(
        entry.litellm_model, entry.base_url, api_key=entry.api_key)
    t0 = time.perf_counter()
    try:
        if client is not None:
            r = await client.post(req.url, headers=req.headers, json=req.json_body,
                                  timeout=TIMEOUT_SEC)
        else:
            async with httpx.AsyncClient() as c:
                r = await c.post(req.url, headers=req.headers, json=req.json_body,
                                 timeout=TIMEOUT_SEC)
    except httpx.HTTPError as e:
        return ProbeResult(False, int((time.perf_counter() - t0) * 1000),
                           f"{type(e).__name__}: {e}")
    latency = int((time.perf_counter() - t0) * 1000)
    if r.is_success:
        return ProbeResult(True, latency, f"HTTP {r.status_code} · {entry.alias} 链路通")
    return ProbeResult(False, latency,
                       f"HTTP {r.status_code}: {r.text[:120]}")


async def fetch_upstream(
    base_url: str, api_key: str, *, client: httpx.AsyncClient | None = None
) -> list[str]:
    """拉上游模型列表(GET /v1/models);两种鉴权头同时带,网络错原样上抛由路由转 502。"""
    headers = {"x-api-key": api_key, "authorization": f"Bearer {api_key}",
               "anthropic-version": "2023-06-01"}
    url = base_url.rstrip("/") + "/v1/models"
    if client is not None:
        r = await client.get(url, headers=headers, timeout=TIMEOUT_SEC)
    else:
        async with httpx.AsyncClient() as c:
            r = await c.get(url, headers=headers, timeout=TIMEOUT_SEC)
    r.raise_for_status()
    data = r.json().get("data", [])
    return [m.get("id", "") for m in data if m.get("id")]


class HttpProber:
    """ModelProber 协议(application.ports)的 httpx 实现:薄壳,行为在模块函数。"""

    async def probe(
        self, entry: ModelEntry
    ) -> ProbeResult:
        return await probe_model(entry)

    async def fetch_models(self, base_url: str, api_key: str) -> list[str]:
        return await fetch_upstream(base_url, api_key)
