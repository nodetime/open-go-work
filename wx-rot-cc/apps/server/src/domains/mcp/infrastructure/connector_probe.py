"""通用 MCP 端点握手探测(机制层,零厂商耦合)。

(2026-11-22 MCP 域收敛:自 cred_probe._zhipu 泛化迁入——端点与凭证由
调用方作为数据传入,本模块不认识任何具体厂商;实现 domain.ports.McpProber。)

输入任意 Streamable HTTP MCP 端点 + 凭证,按 MCP 2.0 语义 initialize
握手,返回与凭证探测对齐的三态:ok / invalid(凭证坏)/ blocked(网络
或风控受限,凭证未必坏)。
"""
from __future__ import annotations

import contextlib
import json


async def probe_mcp_endpoint(endpoint: str, credential: str) -> dict:
    """{"state": "ok"|"invalid"|"blocked", "detail": str}

    MCP 2.0 语义:客户端以最新 protocolVersion 握手,服务器协商回落属
    正常;成败看 SSE 帧 body 的 result/error,不看裸 HTTP 码——200 也
    可能包着 JSON-RPC error。握手成功回报协商版本与 serverInfo。
    """
    import httpx

    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(
                endpoint,
                headers={"Authorization": f"Bearer {credential}",
                         "Accept": "application/json, text/event-stream"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                      "params": {"protocolVersion": "2025-06-18",
                                 "capabilities": {},
                                 "clientInfo": {"name": "wxrot-mcp-probe",
                                                "version": "1.0"}}},
            )
    except Exception as e:
        return {"state": "blocked", "detail": f"网络不通:{type(e).__name__}"}
    if r.status_code in (401, 403):
        return {"state": "invalid", "detail": "key 无效或已过期"}
    if r.status_code == 429:
        return {"state": "blocked", "detail": "限流中(429),key 未必失效"}
    if r.status_code != 200:
        return {"state": "blocked", "detail": f"HTTP {r.status_code}"}
    # Streamable HTTP:解析 SSE 帧里的 JSON-RPC 结果
    payload: dict = {}
    for line in r.text.splitlines():
        if line.startswith("data:"):
            with contextlib.suppress(Exception):
                payload = json.loads(line[5:].strip())
    result = payload.get("result") or {}
    if result.get("serverInfo"):
        proto = result.get("protocolVersion", "?")
        srv = result["serverInfo"]
        return {"state": "ok",
                "detail": f"MCP 握手成功 · 协商协议 {proto} · "
                          f"{srv.get('name', '?')} v{srv.get('version', '?')}"}
    err = payload.get("error") or {}
    if err:
        return {"state": "invalid",
                "detail": f"MCP 握手被拒:{err.get('message', '?')}"}
    return {"state": "blocked", "detail": "响应无 result/error,形态未知"}
