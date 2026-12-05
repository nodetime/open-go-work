"""凭证测活探针(ADR-005:测活是一等公民,不只存储)。

三态语义:ok(绿)/ invalid(红,凭证失效)/ blocked(黄,网络或风控受限,
凭证本身未必坏)。zhihu 走 members/self,zhipu 走一发 1-token 补全,
oss 复用 oss-share check(读的正是同步后的 .env,天然闭环)。"""
from __future__ import annotations

import asyncio
import contextlib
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
    """按业务闭环验:打 CC 实际走的智谱 MCP 端点(web_search_prime)。

    端点/厂商是注册数据(本用例知道自己在验哪个连接器);握手机制
    在 MCP 域 connector_probe(机制与实例分离,2026-11-22 域收敛)。"""
    from modules.mcp.infrastructure.connector_probe import probe_mcp_endpoint

    return await probe_mcp_endpoint(
        "https://open.bigmodel.cn/api/mcp/web_search_prime/mcp", key)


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
    except TimeoutError:
        # 12-05 审计修复:超时后子进程不 kill 不 wait,反复测活累积孤儿进程
        p.kill()
        with contextlib.suppress(Exception):
            await p.wait()
        return {"state": "blocked", "detail": "探测超时(25s)"}
    except Exception as e:
        return {"state": "blocked", "detail": f"探测失败:{type(e).__name__}"}
    if re.search(r"ok|正常|通过|✓", text, re.I) and p.returncode == 0:
        return {"state": "ok", "detail": "bucket 可访问(oss-share check 通过)"}
    if "401" in text or "Sign" in text or "AccessDen" in text:
        return {"state": "invalid", "detail": "AK/SK 被拒,建议轮换"}
    return {"state": "blocked", "detail": text.strip()[-160:] or "未知结果"}
