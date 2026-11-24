"""技能包 .mcp.json 的连接器扫描(通用机制,厂商无关)。

(2026-11-22 MCP 域收敛:自 infrastructure/packs.py 的 connectors 段抽出。)

读任意 pack 目录的 .mcp.json mcpServers,产出 McpConnector 注册条目;
扫描本身即通用机制——任何 pack 的任何连接器(任意厂商)都经此入表。
"""
from __future__ import annotations

import contextlib
import json
from pathlib import Path

from modules.mcp.domain.connector import McpConnector


def read_connectors(pack_dir: Path, *, source_pack: str = "") -> list[McpConnector]:
    """读 pack 目录 .mcp.json 的 mcpServers → McpConnector 列表。

    文件不存在/坏 JSON/字段异常一律宽容返回(部分条目或空表)——
    连接器描述是展示数据,不因杂音炸包详情读取。
    """
    mcpf = Path(pack_dir) / ".mcp.json"
    if not mcpf.is_file():
        return []
    with contextlib.suppress(json.JSONDecodeError, OSError):
        servers = json.loads(mcpf.read_text(encoding="utf-8")).get(
            "mcpServers", {})
        out: list[McpConnector] = []
        for key, cfg in servers.items():
            headers = cfg.get("headers")
            auth = (headers.get("Authorization", "") if isinstance(
                headers, dict) else "")
            desc = " ".join(filter(None, [
                str(cfg.get("command", "")),
                " ".join(cfg.get("args", [])) if isinstance(
                    cfg.get("args"), list) else "",
                str(cfg.get("url", "")),
                str(auth),  # ${ENV} 引用字面量,非明文
            ])).strip()
            out.append(McpConnector(
                name=key,
                description=desc or "mcp server",
                endpoint=str(cfg.get("url", "") or ""),
                source_pack=source_pack,
            ))
        return out
    return []
