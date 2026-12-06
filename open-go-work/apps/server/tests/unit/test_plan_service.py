"""PlanService 用例:Web 版 /plan——同步出方案 → 按钮审批 → 异步执行 + 终态落库。

与微信版共享 store 与 runner;执行结果落 plan_request.result(Web 独有,
微信走回复不落库)。状态机:pending → running → done / failed;pending 可
cancelled,running 不可(cancel 返还原状态由路由转 409)。
"""
from __future__ import annotations

import asyncio

from application.plan_service import EXECUTE_PROMPT, PlanService
from application.ports import ClaudeResult
from domain.plan import PlanRequest
from infrastructure.db import make_engine
from infrastructure.repositories import SqlitePlanStore


class FakeClaude:
    """按 permission_mode 分流回答;记录全部调用形状。"""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def run(self, prompt, session_id=None, *, packs=(), cwd=None,
                  model=None, permission_mode=None,
                  recorder=None, approval=False,
                  new_session_id=None, msg_uuid=None, interrupt=False):
        self.calls.append({
            "prompt": prompt, "session_id": session_id, "packs": packs,
            "cwd": cwd, "model": model, "mode": permission_mode,
            "recorder": recorder,
        })
        n = len(self.calls)
        if permission_mode == "plan":
            return ClaudeResult(text=f"方案#{n}", session_id=f"cc-{n}")
        return ClaudeResult(text=f"执行OK#{n}", session_id=session_id or f"cc-{n}")


def make_service() -> tuple[PlanService, FakeClaude, SqlitePlanStore]:
    engine = make_engine("sqlite://")  # 内存库:store 自建表
    plans = SqlitePlanStore(engine)
    claude = FakeClaude()
    return PlanService(claude=claude, plans=plans), claude, plans


async def test_创建走plan模式_落pending带方案与锚点():
    svc, claude, plans = make_service()
    p = await svc.create(sender="web", prompt="调研 X", packs=("p1",),
                         cwd="/w/p1", model="glm-5.3", session_id=None)
    assert isinstance(p, PlanRequest) and p.status == "pending"
    assert p.plan_text == "方案#1" and p.session_id == "cc-1" and p.cwd == "/w/p1"
    c = claude.calls[0]
    assert c["mode"] == "plan" and c["packs"] == ("p1",) and c["model"] == "glm-5.3"
    assert plans.get(p.id) is not None


async def test_批准置running_后台执行终态done带结果():
    svc, claude, plans = make_service()
    p = await svc.create(sender="web", prompt="任务")
    running = svc.approve(p.id)
    assert running is not None and running.status == "running"
    await asyncio.sleep(0.05)  # 等后台任务收口(断言前必让步)
    ex = claude.calls[1]
    assert ex["mode"] == "bypassPermissions" and ex["prompt"] == EXECUTE_PROMPT
    assert ex["session_id"] == "cc-1"  # resume 出方案的同一会话
    done = plans.get(p.id)
    assert done is not None and done.status == "done"
    assert done.result == "执行OK#2"


async def test_重复批准_非pending拒绝():
    svc, _c, _plans = make_service()
    p = await svc.create(sender="web", prompt="任务")
    assert svc.approve(p.id) is not None
    assert svc.approve(p.id) is None  # 已 running:拒绝(路由转 409)


async def test_待审可取消_运行中不可():
    svc, _c, plans = make_service()
    p = await svc.create(sender="web", prompt="任务")
    assert svc.cancel(p.id) is not None
    assert plans.get(p.id).status == "cancelled"  # type: ignore[union-attr]
    p2 = await svc.create(sender="web", prompt="再一个")
    svc.approve(p2.id)
    assert svc.cancel(p2.id) is None  # running:取消被拒


async def test_不存在与查询():
    svc, _c, _plans = make_service()
    assert svc.approve(999) is None and svc.cancel(999) is None
    assert svc.get(999) is None
