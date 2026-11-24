"""pilot 审批桥契约常量:server 名 / 工具名 / CC 引用全名,全域唯一出处。

此前三处字面量分居(wiring/registry_service/approve_bridge),漂移即
热审批静默断裂——收拢(2026-11-23)。approve_bridge 真身是纯 stdlib
自包含文件(被系统 python 拉起,不可 import 本包),字面量只能在其
内部硬编码,以本文件为对账基准。
"""

PILOT_SERVER_NAME = "pilot"
PILOT_TOOL_NAME = "approve"
# CC 子进程的 --permission-prompt-tool 引用全名
PILOT_TOOL_REF = f"mcp__{PILOT_SERVER_NAME}__{PILOT_TOOL_NAME}"
