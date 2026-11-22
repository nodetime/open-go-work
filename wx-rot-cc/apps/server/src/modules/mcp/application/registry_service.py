"""服务清单用例:/api/mcp 的数据形状(观测面)。

(2026-11-22 MCP 域收敛:自 api/routes.py 的 /api/mcp 段收拢;行为零变化。)

聚合平台自产 server 条目(现役:审批桥;扩展位:站点工具暴露、出站
消息)+ 最近审批。外部连接器清单的扩展位在 overview 的调用侧——连接
器是注册数据(packs 扫描/凭证域),非本模块硬编码。
"""
from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from modules.mcp.domain.registry import (
    HealthStatus,
    McpServiceEntry,
    McpToolRef,
)


def bridge_entry(bridge_cfg_path: Path) -> McpServiceEntry:
    """审批桥条目:读 approve-bridge.json 判健康(url+token 齐 = healthy)。"""
    healthy = False
    detail = ""
    try:
        cfg = json.loads(Path(bridge_cfg_path).read_text(encoding="utf-8"))
        healthy = bool(cfg.get("url") and cfg.get("token"))
        detail = (f"桥→主服务:{cfg.get('url', '?')}(token 已配)"
                  if healthy else "配置不完整")
    except FileNotFoundError:
        detail = f"桥配置未生成({bridge_cfg_path}),首次热审批时自动生成"
    except Exception as e:
        detail = f"桥配置读取失败:{e}"
    from modules.mcp.domain.constants import PILOT_SERVER_NAME

    return McpServiceEntry(
        name=PILOT_SERVER_NAME,
        title="Pilot · 审批通道",
        description="CC 子进程的权限/计划/提问经此递到网页审批卡;"
        "通道故障或超时(无人应答)自动拒绝,降级两段式兜底",
        transport="stdio · /usr/bin/python3(纯标准库,零依赖)",
        health=HealthStatus(
            "healthy" if healthy else "degraded", detail),
        tools=(McpToolRef(
            "approve", "宿主审批:tool_name + input 提交,行为=allow/deny/answer"),),
    )


def overview(
    entries: Iterable[McpServiceEntry], recent: list[dict], *,
    window_sec: int,
) -> dict:
    """/api/mcp 响应体:McpServiceEntry 聚合 → API 形状 + 最近审批。"""
    return {
        "servers": [{
            "name": e.name,
            "title": e.title,
            "description": e.description,
            "transport": e.transport,
            "status": e.health.state,
            "detail": e.health.detail,
            "window_sec": window_sec,
            "tools": [
                {"name": t.name, "description": t.description}
                for t in e.tools
            ],
        } for e in entries],
        "recent": recent,
    }
