"""凭证测活探针(ADR-005:测活是一等公民,不只存储)。

三态语义:ok(绿)/ invalid(红,凭证失效)/ blocked(黄,网络或风控受限,
凭证本身未必坏)。zhihu 走 members/self,zhipu 走一发 1-token 补全,
oss 复用 oss-share check(读的正是同步后的 .env,天然闭环)。"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path


async def probe(name: str) -> dict:
    """{"state": "ok"|"invalid"|"blocked"|"unset", "detail": str}"""
    from infrastructure.cred_store import read_credential

    value = read_credential(name)
    if not value:
        return {"state": "unset", "detail": "未配置"}
    if name == "zhihu_zc0":
        return await _zhihu(value)
    if name == "zhipu_key":
        return await _zhipu(value)
    if name == "oss_ak":
        return await _oss()
    return {"state": "unset", "detail": "该键无需测活"}


async def _zhihu(zc0: str) -> dict:
    import httpx

    try:
        async with httpx.AsyncClient(timeout=12) as c:
            r = await c.get(
                "https://www.zhihu.com/api/v4/members/self",
                headers={"Cookie": f"z_c0={zc0}", "User-Agent": "Mozilla/5.0"},
            )
    except Exception as e:
        return {"state": "blocked", "detail": f"网络不通:{type(e).__name__}"}
    if r.status_code == 200:
        try:
            name = json.loads(r.text).get("name", "")
            return {"state": "ok", "detail": f"登录态有效(@{name})"}
        except Exception:
            return {"state": "ok", "detail": "登录态有效"}
    if r.status_code == 401:
        return {"state": "invalid", "detail": "z_c0 已失效,请重新粘贴"}
    if r.status_code == 403:
        return {"state": "blocked", "detail": "被风控拦截(香港 IP 常见),凭证未必失效"}
    return {"state": "blocked", "detail": f"HTTP {r.status_code}"}


async def _zhipu(key: str) -> dict:
    """按业务闭环验:打 CC 实际走的 MCP 端点(Streamable HTTP)。

    MCP 2.0 语义:客户端以最新 protocolVersion 握手,服务器协商回落属
    正常;成败看 SSE 帧 body 的 result/error,不看裸 HTTP 码——200 也
    可能包着 JSON-RPC error。握手成功回报协商版本与 serverInfo。"""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(
                "https://open.bigmodel.cn/api/mcp/web_search_prime/mcp",
                headers={"Authorization": f"Bearer {key}",
                         "Accept": "application/json, text/event-stream"},
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                      "params": {"protocolVersion": "2025-06-18",
                                 "capabilities": {},
                                 "clientInfo": {"name": "wxrot-cred-probe",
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
    import json as _json

    payload = {}
    for line in r.text.splitlines():
        if line.startswith("data:"):
            try:
                payload = _json.loads(line[5:].strip())
            except Exception:
                pass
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


async def _oss() -> dict:
    """复用 oss-share check(用户级 python + 它自己的 .env,同步闭环)。"""
    envp = Path.home() / ".claude/skills/oss-share/scripts/.env"
    if not envp.exists():
        return {"state": "unset", "detail": "oss-share 未配置"}
    try:
        p = await asyncio.create_subprocess_exec(
            "/usr/bin/python3",
            str(Path.home() / ".claude/skills/oss-share/scripts/oss-share.py"),
            "check",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(p.communicate(), timeout=25)
        text = (out or b"").decode(errors="replace")
    except Exception as e:
        return {"state": "blocked", "detail": f"探测失败:{type(e).__name__}"}
    if re.search(r"ok|正常|通过|✓", text, re.I) and p.returncode == 0:
        return {"state": "ok", "detail": "bucket 可访问(oss-share check 通过)"}
    if "401" in text or "Sign" in text or "AccessDen" in text:
        return {"state": "invalid", "detail": "AK/SK 被拒,建议轮换"}
    return {"state": "blocked", "detail": text.strip()[-160:] or "未知结果"}
