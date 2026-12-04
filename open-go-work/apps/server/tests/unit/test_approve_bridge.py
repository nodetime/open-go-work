"""approve_bridge:CC 子进程里的 MCP stdio 审批桥(纯 stdlib,零依赖)。

核心循环函数化,HTTP/IO 全注入;真实链路(urllib/stdin)不在单测范围
(E2E 手测盖)。覆盖:握手、tools 声明、裁决往返、通道故障自 deny。
"""
from __future__ import annotations

import json

from modules.mcp.infrastructure.approve_bridge import serve


class FakeHttp:
    def __init__(self, verdict=None, fail=False):
        self.verdict = verdict or {"behavior": "deny", "message": "用户已拒绝"}
        self.fail = fail
        self.posts: list[dict] = []

    def post(self, url, token, body):
        if self.fail:
            raise OSError("connection refused")
        self.posts.append({"url": url, "token": token, **body})
        return {"id": 7}

    def poll(self, url, token, aid, wait):
        if self.fail:
            raise OSError("poll failed")
        return self.verdict


def _lines(*objs) -> list[str]:
    return [json.dumps(o) for o in objs]


CFG = {"url": "http://127.0.0.1:8300/api/internal/approvals", "token": "t0ken"}


def run_bridge(http, *reqs) -> list[dict]:
    out: list[dict] = []
    serve(_lines(*reqs), CFG, http, out.append)
    return out


def test_握手与工具声明():
    resp = run_bridge(FakeHttp(), {"method": "initialize", "id": 1})
    assert resp[0]["result"]["serverInfo"]["name"] == "open-go-work-pilot"
    resp = run_bridge(FakeHttp(), {"method": "tools/list", "id": 2})
    assert resp[0]["result"]["tools"][0]["name"] == "approve"


def test_裁决往返_提交并取回behavior():
    http = FakeHttp(verdict={"behavior": "allow", "message": "用户已批准"})
    resp = run_bridge(
        http,
        {"method": "initialize", "id": 1},
        {"method": "tools/call", "id": 2, "params": {"arguments": {
            "tool_name": "Write", "input": {"file_path": "/tmp/a"}}}})
    # 提交带了 tool_name 与 input
    assert http.posts[0]["tool_name"] == "Write"
    assert http.posts[0]["token"] == "t0ken"
    # 返回给 CC 的是裁决 JSON
    text = resp[-1]["result"]["content"][0]["text"]
    assert json.loads(text)["behavior"] == "allow"


def test_通道故障_自deny不悬挂():
    resp = run_bridge(
        FakeHttp(fail=True),
        {"method": "tools/call", "id": 1, "params": {"arguments": {
            "tool_name": "Write", "input": {}}}})
    text = resp[-1]["result"]["content"][0]["text"]
    verdict = json.loads(text)
    assert verdict["behavior"] == "deny"
    assert "不可达" in verdict["message"]


def test_通知与未知方法不炸():
    resp = run_bridge(FakeHttp(), {"method": "notifications/initialized"})
    assert resp == []  # 通知无响应


def test_提交带宿主会话标识_env透传(monkeypatch):
    """ADR-016 D2:桥从宿主 CC 进程 env 读 OGW_CC_SID 随 post 透传。"""
    monkeypatch.setenv("OGW_CC_SID", "sid-from-env")
    http = FakeHttp(verdict={"behavior": "deny", "message": "x"})
    run_bridge(
        http,
        {"method": "initialize", "id": 1},
        {"method": "tools/call", "id": 2, "params": {"arguments": {
            "tool_name": "Write", "input": {"file_path": "/tmp/a"}}}})
    assert http.posts[0]["session_id"] == "sid-from-env"


def test_无env时session_id为空_全局审批兼容(monkeypatch):
    monkeypatch.delenv("OGW_CC_SID", raising=False)
    http = FakeHttp(verdict={"behavior": "deny", "message": "x"})
    run_bridge(
        http,
        {"method": "initialize", "id": 1},
        {"method": "tools/call", "id": 2, "params": {"arguments": {
            "tool_name": "Write", "input": {}}}})
    assert http.posts[0]["session_id"] == ""
