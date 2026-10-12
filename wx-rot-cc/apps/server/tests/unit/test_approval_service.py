"""ApprovalService:热审批内存表——桥提交/前端裁决/long-poll 超时/脱敏。

纯内存(重启丢 pending → 桥自动超时 deny,自洽);kind 三态:
plan(ExitPlanMode)/question(AskUserQuestion)/permission(其余)。
"""
from __future__ import annotations

import asyncio

from application.approval_service import ApprovalService


def _svc(**kw) -> ApprovalService:
    return ApprovalService(**kw)


def test_创建即pending且kind三分():
    svc = _svc()
    svc.create("ExitPlanMode", {"plan": "# 计划"})
    svc.create("AskUserQuestion", {"questions": []})
    svc.create("Write", {"file_path": "/tmp/a"})
    kinds = {a["tool_name"]: a["kind"] for a in svc.list()}
    assert kinds == {
        "ExitPlanMode": "plan",
        "AskUserQuestion": "question",
        "Write": "permission",
    }
    assert all(a["status"] == "pending" for a in svc.list())


def test_裁决allow_桥侧拿到behavior():
    svc = _svc()
    aid = svc.create("ExitPlanMode", {"plan": "# 计划"})
    svc.decide(aid, "allow")
    v = asyncio.run(svc.await_verdict(aid))
    assert v["behavior"] == "allow"


def test_代答answer_语义为deny带message():
    svc = _svc()
    aid = svc.create("AskUserQuestion", {"questions": [{"options": [{"label": "a.txt"}]}]})
    svc.decide(aid, "answer", "用户已选择:a.txt")
    v = asyncio.run(svc.await_verdict(aid))
    assert v["behavior"] == "deny"
    assert "a.txt" in v["message"]


def test_裁决拒绝_桥侧拿到deny():
    svc = _svc()
    aid = svc.create("Write", {"file_path": "/tmp/a", "content": "x"})
    svc.decide(aid, "deny", "不需要这个文件")
    v = asyncio.run(svc.await_verdict(aid))
    assert v == {"behavior": "deny", "message": "不需要这个文件"}


def test_无人应答_超时自动deny():
    async def main():
        svc = _svc(window_sec=0.05)
        aid = svc.create("Write", {"file_path": "/tmp/a"})
        v = await svc.await_verdict(aid)
        assert v["behavior"] == "deny"
        assert "未响应" in v["message"]
        assert next(a for a in svc.list() if a["id"] == aid)["status"] == "timeout"

    asyncio.run(main())


def test_桥等待期间裁决_立刻返回不等满():
    async def main():
        svc = _svc(window_sec=10)
        aid = svc.create("Write", {"file_path": "/tmp/a"})
        await asyncio.sleep(0.02)
        svc.decide(aid, "allow")
        v = await asyncio.wait_for(svc.await_verdict(aid), timeout=1)
        assert v["behavior"] == "allow"

    asyncio.run(main())


def test_敏感参数脱敏后入表():
    import re

    svc = _svc(redact=lambda s: re.sub(
        r"(OSS_SECRET_ACCESS_KEY=)[^\s]+", r"\1***REDACTED***", s))
    svc.create("Write", {
        "file_path": "/tmp/a",
        "content": "OSS_SECRET_ACCESS_KEY=abc123def456ghi789"})
    item = svc.list()[0]
    assert "REDACTED" in item["input"]["content"]
    assert "abc123" not in item["input"]["content"]


def test_最近ExitPlanMode裁决_plan降级判定用():
    svc = _svc()
    assert svc.last_verdict("ExitPlanMode") is None
    aid = svc.create("ExitPlanMode", {"plan": "# x"})
    svc.decide(aid, "allow")
    assert svc.last_verdict("ExitPlanMode")["behavior"] == "allow"


def test_重复裁决与不存在_拒绝():
    svc = _svc()
    aid = svc.create("Write", {"file_path": "/tmp/a"})
    assert svc.decide(aid, "allow") is not None
    assert svc.decide(aid, "deny") is None  # 已决再裁 → None(路由转 409)
    assert svc.decide(9999, "allow") is None


def test_已决列表有界():
    svc = _svc()
    for i in range(30):
        svc.decide(svc.create("Write", {"file_path": f"/tmp/{i}"}), "deny")
    assert len(svc.list()) <= 20


def test_计划获批后执行段自动放行():
    async def main():
        svc = _svc()
        # 批准前:permission 照旧 pending
        pre = svc.create("Write", {"file_path": "/tmp/pre"})
        assert next(a for a in svc.list() if a["id"] == pre)["status"] == "pending"
        # 批准计划 → 开放行窗
        pid = svc.create("ExitPlanMode", {"plan": "# x"})
        svc.decide(pid, "allow")
        # 执行段写操作:立即 auto-approved,桥拿 allow 不等
        w = svc.create("Write", {"file_path": "/tmp/post"})
        v = await asyncio.wait_for(svc.await_verdict(w), timeout=1)
        assert v["behavior"] == "allow" and "自动放行" in v["message"]
        # question 永不自动:仍 pending
        q = svc.create("AskUserQuestion", {"questions": []})
        assert next(a for a in svc.list() if a["id"] == q)["status"] == "pending"

    asyncio.run(main())


def test_计划被拒不放行执行段():
    svc = _svc()
    pid = svc.create("ExitPlanMode", {"plan": "# x"})
    svc.decide(pid, "deny")
    w = svc.create("Write", {"file_path": "/tmp/x"})
    assert next(a for a in svc.list() if a["id"] == w)["status"] == "pending"
