#!/usr/bin/env python3
"""审批桥:CC(--permission-prompt-tool)子进程里的 MCP stdio server。

(2026-11-22 MCP 域收敛:自 infrastructure/approve_bridge.py 整文件迁入;
本文件必须保持纯 stdlib 自包含——被 CC 以系统 python 绝对路径拉起,
不可用 venv、不可 import 本仓任何包。)

纯 stdlib 零依赖(被 CC 以系统 python 拉起,不可用 venv);职责一件事:
收到 approve 调用 → 提交主 server 内存审批表 → long-poll 等裁决 → 回 CC。
通道故障/超时一律自 deny——审批链断了不能让 CC 干等,deny 后 CC 文本收尾,
两段式兜底(specs/2026-10-12-hot-approval-design 降级链)。

配置 ~/.config/open-go-work/approve-bridge.json {"url","token"}(server 启动时生成);
OGW_BRIDGE_CFG 环境变量可覆盖路径(测试/多实例)。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

CFG_PATH = os.environ.get(
    "OGW_BRIDGE_CFG", os.path.expanduser("~/.config/open-go-work/approve-bridge.json"))
POLL_WAIT = 105  # 单次 long-poll 上限(服务端窗口 110s,留 5s 余量)


def _load_cfg() -> dict:
    with open(CFG_PATH, encoding="utf-8") as f:
        return json.load(f)


def _http_post(url: str, token: str, body: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "X-Bridge-Token": token})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _http_poll(url: str, token: str, aid: int, wait: int) -> dict:
    req = urllib.request.Request(
        f"{url}/{aid}/verdict?wait={wait}",
        headers={"X-Bridge-Token": token})
    with urllib.request.urlopen(req, timeout=wait + 10) as r:
        return json.loads(r.read())


def _deny(msg: str) -> str:
    return json.dumps({"behavior": "deny", "message": msg}, ensure_ascii=False)


def serve(lines, cfg: dict, http, send) -> None:
    """MCP JSON-RPC 主循环;lines/send/http 全注入(单测不碰真 IO)。"""
    for raw in lines:
        try:
            req = json.loads(raw)
        except Exception:
            continue
        method, rid = req.get("method"), req.get("id")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "open-go-work-pilot", "version": "1.0"}}})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": rid, "result": {"tools": [{
                "name": "approve",
                "description": "宿主审批:Web 审批卡裁决 CC 的权限/计划/提问",
                "inputSchema": {"type": "object", "properties": {
                    "tool_name": {"type": "string"},
                    "input": {"type": "object"}},
                    "required": ["tool_name"]}}]}})
        elif method == "tools/call":
            args = (req.get("params") or {}).get("arguments") or {}
            send({"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": _bridge(
                    cfg, http, args.get("tool_name", ""), args.get("input") or {})}],
                "isError": False}})
        elif method:
            send({"jsonrpc": "2.0", "id": rid, "result": {}})


def _bridge(cfg: dict, http, tool_name: str, tool_input: dict) -> str:
    """提交 + 等裁决;任何故障 → deny(宁拒不悬)。"""
    url, token = cfg["url"], cfg["token"]
    try:
        # ADR-016 D2:带上宿主 CC 进程的会话标识(env 由平台 _spawn 注入),
        # 服务端据此归会话/项目——跨会话不串卡;独立跑桥时为空=全局审批
        aid = http.post(url, token, {
            "tool_name": tool_name, "input": tool_input,
            "session_id": os.environ.get("OGW_CC_SID", "")})["id"]
    except Exception as e:
        return _deny(f"审批通道不可达(提交失败:{type(e).__name__}),已自动拒绝")
    try:
        v = http.poll(url, token, aid, POLL_WAIT)
        return json.dumps(
            {"behavior": v.get("behavior", "deny"),
             "message": v.get("message", "")},
            ensure_ascii=False)
    except Exception as e:
        return _deny(f"审批通道不可达(等待裁决失败:{type(e).__name__}),已自动拒绝")


def main() -> None:
    cfg = _load_cfg()
    http = type("H", (), {"post": staticmethod(_http_post),
                          "poll": staticmethod(_http_poll)})()
    out = sys.stdout

    def send(obj: dict) -> None:
        out.write(json.dumps(obj, ensure_ascii=False) + "\n")
        out.flush()

    # stderr 不接(keep silent):CC 会把桥的 stderr 混进自己日志
    serve(sys.stdin, cfg, http, send)


def ensure_files(cfg_dir, *, port: int = 8300) -> tuple[str, str]:
    """生成桥两配置,返回 (mcp_json_path, token);幂等(token 复用,轮换=删文件重启)。

    - approve-bridge.json:{"url","token"}——桥进程读,600(token 是内部口令)
    - approve-mcp.json:--mcp-config 挂载配置,command 指向本脚本绝对路径
    """
    import secrets
    from pathlib import Path

    d = Path(cfg_dir)
    d.mkdir(parents=True, exist_ok=True)
    bridge_cfg = d / "approve-bridge.json"
    mcp_cfg = Path(os.environ.get(
        "OGW_APPROVE_MCP", str(d / "approve-mcp.json")))
    if bridge_cfg.exists():
        token = json.loads(bridge_cfg.read_text(encoding="utf-8"))["token"]
    else:
        token = secrets.token_urlsafe(24)
        bridge_cfg.write_text(json.dumps({
            "url": f"http://127.0.0.1:{port}/api/internal/approvals",
            "token": token}), encoding="utf-8")
        os.chmod(bridge_cfg, 0o600)
    script = os.path.abspath(__file__)
    mcp_cfg.write_text(json.dumps({"mcpServers": {"pilot": {
        "command": "/usr/bin/python3",  # 桥纯 stdlib:系统 python 即可,不绑 venv
        "args": [script]}}}), encoding="utf-8")
    return str(mcp_cfg), token


if __name__ == "__main__":
    main()
