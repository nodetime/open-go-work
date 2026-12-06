"""凭证测活探针(ADR-005:测活是一等公民,不只存储)。

三态语义:ok(绿)/ invalid(红,凭证失效)/ blocked(黄,网络或风控受限,
凭证本身未必坏)。zhihu 走 members/self,zhipu 走一发 1-token 补全,
oss 走 OssAdmin.run_cli("check"):与设置页测通路、业务分享同一脚本同一配置源。"""
from __future__ import annotations

import json
import re

from infrastructure.oss_admin import OssAdmin

_OSS_PROBE_TIMEOUT_SEC = 25.0
_OSS_DENIED_MARKERS = ("401", "Sign", "AccessDen")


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
    """OSS 测活:统一入口 run_cli("check"),超时/拒绝/通过三态映射。"""
    admin = OssAdmin()
    if not admin.configured():
        return {"state": "unset", "detail": "OSS 未配置(设置页 OSS 卡片填写)"}
    try:
        text = await admin.run_cli("check", timeout=_OSS_PROBE_TIMEOUT_SEC)
    except RuntimeError as e:  # 非零退出 / 超时(run_cli 内已收尸)
        message = str(e)
        if "超时" in message:
            return {"state": "blocked", "detail": message[-160:]}
        if any(marker in message for marker in _OSS_DENIED_MARKERS):
            return {"state": "invalid", "detail": "AK/SK 被拒,建议轮换"}
        return {"state": "blocked", "detail": message[-160:] or "未知结果"}
    if re.search(r"ok|正常|通过|✓", text, re.I):
        return {"state": "ok", "detail": "bucket 可访问(oss-share check 通过)"}
    return {"state": "blocked", "detail": text.strip()[-160:] or "未知结果"}
