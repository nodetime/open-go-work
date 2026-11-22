"""CC 子进程 MCP 接线用例:启动参数与随行环境的唯一出处。

(2026-11-22 MCP 域收敛:自 claude_runner._approval_args/_assemble 的
MCP 段收拢;2026-11-23 自 application 层移入 domain——纯策略常量非用例,
且消掉 claude_runner(infra)→域 application 的反向边。)

凭证集合随行(机制与实例分离):本模块只认「调用方装配好的凭证表」,
不认识任何具体厂商 key 名;厂商实例(key 名单)由调用方从 settings/
凭证域读出后照单传入。
"""
from __future__ import annotations


def approval_args(mcp_config_path: str) -> tuple[list[str], dict[str, str]]:
    """热审批三件套 + MCP_TIMEOUT 抬高。

    (2026-10-12 spike 实证 CC 默认肯等完整窗口;MCP_TIMEOUT 再垫 10 分钟,
    防 CC 升级收紧默认。)
    """
    from modules.mcp.domain.constants import PILOT_TOOL_REF

    return (
        ["--strict-mcp-config",
         "--mcp-config", str(mcp_config_path),
         "--permission-prompt-tool", PILOT_TOOL_REF],
        {"MCP_TIMEOUT": "600000"},
    )


def passthrough_env(credentials: dict[str, str]) -> dict[str, str]:
    """连接器凭证集合随行:插件 .mcp.json 的 ${ENV} 在 CC 子进程展开。

    入参是「凭证名 → 值」的装配结果(装配在调用方);空表返回空表,
    调用方据此跳过 env 合并。
    """
    return dict(credentials)
