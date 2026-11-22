#!/usr/bin/env python3
"""兼容 shim(2026-11-22 MCP 域收敛):真身 domains/mcp/infrastructure/approve_bridge.py。

下个版本删除;新代码一律走域门面 `from domains.mcp import ensure_approval_files`。

转发而非 re-export 的原因:旧 approve-mcp.json 的 command 可能仍指向
本路径(服务重启时 ensure_files 会把配置重写为新路径);在被拉起期间,
须以系统 python(/usr/bin/python3,无 venv、无 src 在 path)也能执行——
runpy 直跑真身文件(真身纯 stdlib 自包含),不做任何包 import。
"""
import os
import runpy

_HERE = os.path.dirname(os.path.abspath(__file__))
_REAL = os.path.join(
    _HERE, os.pardir, "domains", "mcp", "infrastructure", "approve_bridge.py")

if __name__ == "__main__":
    runpy.run_path(os.path.abspath(_REAL), run_name="__main__")
else:
    from domains.mcp.infrastructure.approve_bridge import (  # noqa: F401
        CFG_PATH,
        POLL_WAIT,
        ensure_files,
        main,
        serve,
    )
