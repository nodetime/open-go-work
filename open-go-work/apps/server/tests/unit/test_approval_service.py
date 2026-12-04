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


def test_结构判据_input带questions即question_抗命名变化():
    """CC 新版可能把 AskUserQuestion 包装成 control_request 等新名字递来:
    分类以结构为准(input.questions 列表),名字兜底——未知名字的问题
    也要弹卡给人,绝不能落进 permission 在 auto 窗被无脑放行。"""

    from application.approval_service import ApprovalService

    svc = ApprovalService(window_sec=1.0)
    aid = svc.create("control_request", {"questions": [
        {"question": "用哪个方案?", "options": [{"label": "A"}, {"label": "B"}]}]})
    item = svc.list()[0]
    assert item["id"] == aid and item["kind"] == "question"  # 结构判据
    assert item["status"] == "pending"  # 永不自动


def test_auto窗只放行白名单写操作_未知请求弹卡问人():
    """计划获批的自动放行窗只对显式执行工具生效;未知 tool_name
    (control_request / 未来新工具)必须弹卡——「无脑 allow」的治根。"""
    from application.approval_service import ApprovalService

    svc = ApprovalService(window_sec=1.0)
    # 模拟计划获批:借 allow 后的 auto 窗
    plan_aid = svc.create("ExitPlanMode", {"plan": "x"})
    svc.decide(plan_aid, "allow", "批")
    # 白名单:Bash 在窗内自动放行(留痕不弹卡)
    assert svc.create("Bash", {"command": "ls"}) in svc._items
    assert svc.list()[0]["status"] == "approved"  # 自动放行留痕
    # 未知工具:窗内也不自动——弹卡等人
    aid2 = svc.create("control_request", {"whatever": 1})
    item2 = next(a for a in svc.list() if a["id"] == aid2)
    assert item2["status"] == "pending"


# --------------------------------------------- ADR-016:归属过滤 + 落库底稿
class _FakeLedger:
    """ApprovalLedger 桩:记录两写调用,mark_final 可断言回填。"""

    def __init__(self) -> None:
        self.pending: list[dict] = []
        self.finals: list[dict] = []

    def insert_pending(self, *, session_id, project_id, sender, kind,
                       tool_name, input_json, question_text) -> int:
        self.pending.append(dict(session_id=session_id, project_id=project_id,
                                 sender=sender, kind=kind, tool_name=tool_name,
                                 input_json=input_json, question_text=question_text))
        return 100 + len(self.pending)

    def mark_final(self, ledger_id, *, status, verdict, answer_message, source) -> None:
        self.finals.append(dict(ledger_id=ledger_id, status=status,
                                verdict=verdict, answer_message=answer_message,
                                source=source))


def test_会话归属_列表带参只回本会话():
    svc = _svc()
    svc.create("AskUserQuestion", {"questions": [{"question": "A?", "header": "h",
                 "options": [{"label": "x"}]}]}, session_id="sid-a")
    svc.create("AskUserQuestion", {"questions": [{"question": "B?"}]}, session_id="sid-b")
    svc.create("Write", {"file_path": "/tmp/a"})  # 无归属(旧桥)=全局
    a = svc.list("sid-a")
    assert len(a) == 1 and a[0]["session_id"] == "sid-a"
    assert len(svc.list()) == 3  # 无参=全量(控制台视角)


def test_落库底稿_创建即pending行_裁决回填终态():
    led = _FakeLedger()
    svc = _svc(ledger=led)
    aid = svc.create("AskUserQuestion", {"questions": [
        {"question": "选哪些平台?", "header": "平台",
         "options": [{"label": "iOS"}, {"label": "Web"}], "multiSelect": True}]},
        session_id="sid-1", project_id=2, sender="u1")
    assert len(led.pending) == 1
    row = led.pending[0]
    assert row["kind"] == "question" and row["session_id"] == "sid-1"
    assert "multiSelect" in row["input_json"]  # 原始载荷全量入库
    assert "平台" in row["question_text"] and "选哪些平台" in row["question_text"]
    svc.decide(aid, "answer", "用户已选择:iOS、Web")
    assert led.finals[-1]["ledger_id"] == 101
    assert led.finals[-1]["verdict"] == "deny"  # answer=deny 语义带答案
    assert led.finals[-1]["answer_message"] == "用户已选择:iOS、Web"
    assert led.finals[-1]["source"] == "web"


def test_落库底稿_超时回填auto_timeout():
    led = _FakeLedger()
    svc = _svc(ledger=led, window_sec=0.01)
    svc.create("Write", {"file_path": "/tmp/b"}, session_id="sid-2")
    asyncio.run(svc.await_verdict(svc.list("sid-2")[0]["id"]))
    assert led.finals[-1]["source"] == "auto_timeout"
    assert led.finals[-1]["status"] == "timeout"


def test_落库失败不阻塞裁决链():
    class _Boom:
        def insert_pending(self, **kw):
            raise RuntimeError("db down")

        def mark_final(self, *a, **kw):
            raise RuntimeError("db down")

    svc = _svc(ledger=_Boom())
    aid = svc.create("Write", {"file_path": "/tmp/c"})
    v = svc.decide(aid, "deny", "用户已拒绝")
    assert v is not None and v["behavior"] == "deny"  # 内存裁决照常
