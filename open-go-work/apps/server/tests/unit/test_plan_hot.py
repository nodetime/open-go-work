"""PlanService 热审批路径:后台 run(approval=True)+桥内裁决分流。

- 批准过(桥内 ExitPlanMode=allow)→ done,result=执行结果
- 没批(超时/拒绝)→ 降级两段式:pending + 方案文本回填 plan_text
- 新 CC 会话锚点回写 plan 行(resume 兜底用)
"""
from __future__ import annotations

import asyncio

from application.approval_service import ApprovalService
from application.plan_service import PlanService
from application.ports import ClaudeResult
from domain.plan import PlanRequest


class HotClaude:
    """supports_approval=True;可编程:桥内批/不批/新会话。"""

    supports_approval = True

    def __init__(self, *, approve_in_bridge=True, new_sid=None) -> None:
        self.calls: list[dict] = []
        self.last_prompt = ""
        self.approve_in_bridge = approve_in_bridge
        self.new_sid = new_sid
        self.approvals: ApprovalService | None = None

    async def run(self, prompt, session_id=None, *, packs=(), cwd=None,
                  model=None, permission_mode=None,
                  recorder=None, approval=False,
                  new_session_id=None, interrupt=False):
        self.calls.append({"mode": permission_mode, "approval": approval,
                           "session_id": session_id})
        self.last_prompt = prompt
        # 模拟桥:ExitPlanMode 提交后用户点批准
        if approval and self.approve_in_bridge and self.approvals:
            # 12-05 对齐生产:桥提交带会话归属(生产走 OGW_CC_SID 注入)
            aid = self.approvals.create(
                "ExitPlanMode", {"plan": "# 计划"}, session_id=self.new_sid)
            self.approvals.decide(aid, "allow")
        text = "执行完毕:已创建文件" if self.approve_in_bridge else "计划:第一步…"
        return ClaudeResult(text=text, session_id=self.new_sid or session_id)


class FakePlans:
    """最小 PlanStore:状态机 + plan_text/result/session 三列。"""

    def __init__(self) -> None:
        self.rows: dict[int, dict] = {}
        self._n = 0

    def create_pending(self, sender, plan_text, session_id, cwd) -> int:
        self._n += 1
        self.rows[self._n] = {"sender": sender, "plan_text": plan_text,
                              "result": "", "status": "pending",
                              "session_id": session_id, "cwd": cwd}
        return self._n

    def get(self, pid):
        r = self.rows.get(pid)
        if r is None:
            return None
        return PlanRequest(id=pid, sender=r["sender"], plan_text=r["plan_text"],
                           session_id=r["session_id"], cwd=r["cwd"],
                           status=r["status"], result=r["result"])

    def update_status(self, pid, status, result=None) -> bool:
        r = self.rows.get(pid)
        if not r:
            return False
        r["status"] = status
        if result is not None:
            r["result"] = result
        return True

    def update_text(self, pid, plan_text) -> bool:
        r = self.rows.get(pid)
        if not r:
            return False
        r["plan_text"] = plan_text
        return True

    def update_session(self, pid, session_id) -> bool:
        r = self.rows.get(pid)
        if not r:
            return False
        r["session_id"] = session_id
        return True


async def _drain():
    for _ in range(5):
        await asyncio.sleep(0)


def test_热能力开关_需桥注入且runner支持():
    plans = FakePlans()
    assert not PlanService(claude=HotClaude(), plans=plans).hot_ok  # 无桥
    svc = PlanService(claude=HotClaude(), plans=plans,
                      approvals=ApprovalService(window_sec=1))
    assert svc.hot_ok is True  # 桥+支持审批的 runner


def test_桥内批准_done带执行结果():
    async def main():
        approvals = ApprovalService(window_sec=1)
        claude = HotClaude(approve_in_bridge=True, new_sid="cc-hot-1")
        claude.approvals = approvals
        svc = PlanService(claude=claude, plans=FakePlans(), approvals=approvals)
        plan = await svc.create_hot(sender="web", prompt="任务A")
        assert plan.status == "running"  # 立即返回,不等后台
        await _drain()
        assert claude.calls[0]["approval"] is True
        assert claude.calls[0]["mode"] == "plan"
        assert claude.calls[0]["session_id"] is None  # 热线独立:新会话(模式粘滞所迫)
        rows = svc._plans.rows
        assert rows[1]["status"] == "done"
        assert "执行完毕" in rows[1]["result"]
        assert rows[1]["session_id"] == "cc-hot-1"

    asyncio.run(main())


def test_桥内未批_降级两段式pending回填方案():
    async def main():
        approvals = ApprovalService(window_sec=1)
        claude = HotClaude(approve_in_bridge=False)
        claude.approvals = approvals
        svc = PlanService(claude=claude, plans=FakePlans(), approvals=approvals)
        await svc.create_hot(sender="web", prompt="任务B")
        await _drain()
        row = svc._plans.rows[1]
        assert row["status"] == "pending"  # 两段式接住
        assert "计划" in row["plan_text"]  # 方案文本回填
        assert row["result"] == ""

    asyncio.run(main())


def test_热路径prompt带ExitPlanMode引导():
    async def main():
        approvals = ApprovalService(window_sec=1)
        claude = HotClaude()
        claude.approvals = approvals
        svc = PlanService(claude=claude, plans=FakePlans(), approvals=approvals)
        await svc.create_hot(sender="web", prompt="装个东西")
        await _drain()
        assert "ExitPlanMode" in claude.last_prompt

    asyncio.run(main())


def test_热路径平台派id_预检注入即派():
    """ADR-007:create_hot 独立线也平台派(transcript_exists 注入时)。"""
    async def main():
        approvals = ApprovalService(window_sec=1)
        claude = HotClaude(approve_in_bridge=False)
        claude.approvals = approvals
        claude.supports_session_id = True
        claude.new_sids = []
        orig = claude.run

        async def run2(prompt, session_id=None, **kw):
            claude.new_sids.append(kw.get("new_session_id"))
            return await orig(prompt, session_id, **{
                k: v for k, v in kw.items() if k != "new_session_id"})

        claude.run = run2
        svc = PlanService(claude=claude, plans=FakePlans(), approvals=approvals,
                          transcript_exists=lambda cwd, s: False)
        await svc.create_hot(sender="web", prompt="任务X")
        await _drain()
        sid = claude.new_sids[0]
        assert sid and claude.calls[0]["session_id"] is None
        assert svc._plans.rows[1]["session_id"] == sid  # plan 行先锚

    asyncio.run(main())


def test_热路径未注入预检_零变化():
    async def main():
        approvals = ApprovalService(window_sec=1)
        claude = HotClaude()
        claude.approvals = approvals
        svc = PlanService(claude=claude, plans=FakePlans(), approvals=approvals)
        await svc.create_hot(sender="web", prompt="任务Y")
        await _drain()
        assert svc._plans.rows[1]["session_id"] in (None, "cc-hot-1")

    asyncio.run(main())
