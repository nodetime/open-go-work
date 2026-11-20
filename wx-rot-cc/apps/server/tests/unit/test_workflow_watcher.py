"""Workflow Watcher 用例(ADR-003 一期):事件搬运 / 终态交付 / 降级。"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from application.ports import WorkflowEvent
from infrastructure.workflow_watcher import WorkflowWatcher, watching_workflow


class _Rec:
    """recorder 桩:记录 append 调用。"""

    def __init__(self) -> None:
        self.events: list[dict] = []

    def begin(self) -> int:
        return 1

    def append(self, *, kind: str, tool: str = "", text: str = "", payload: str = "") -> None:
        self.events.append(dict(kind=kind, tool=tool, text=text, payload=payload))


class _FakeAdapter:
    """adapter 桩:预置事件列表,collect 一次性吐出。"""

    adapter_version = "fake-v1"

    def __init__(self, events: list[WorkflowEvent], snap: dict | None = None) -> None:
        self._events = events
        self._snap = snap
        self.located = False

    def locate(self, cwd: str, sid) -> Path | None:
        self.located = True
        return Path("/fake") if self._events else None

    def events(self, session_dir: Path, *, since: int = 0):
        out = self._events[since:]
        return out, len(self._events)

    def snapshot(self, session_dir: Path) -> dict | None:
        return self._snap


def test_collect搬运事件为steps_不碰reply语义():
    started = WorkflowEvent("agent_started", "wf_1", "审查:登录", "审查", "{}")
    result = WorkflowEvent(
        "agent_result", "wf_1", "2 条发现(high, low)", "",
        json.dumps({"result": {"findings": [
            {"severity": "high", "file": "a.py", "line": "1", "desc": "d", "fix": "f"},
            {"severity": "low", "file": "b.py", "line": "2", "desc": "d2", "fix": "f2"},
        ], "summary": "完成"}}))
    rec = _Rec()
    w = WorkflowWatcher(_FakeAdapter([started, result]), rec, "/tmp/x", "sid")
    w.collect()
    kinds = [(e["kind"], e["tool"]) for e in rec.events]
    assert kinds == [("tool_use", "agent"), ("tool_result", "")]
    assert rec.events[0]["text"] == "[审查] 审查:登录"
    assert "2 条发现" in rec.events[1]["text"]
    # payload 带结构化标记:前端据此渲染战役卡片
    assert json.loads(rec.events[0]["payload"])["workflow"] is True


def test_终态交付_报告落deliver并归档留痕(tmp_path: Path):
    started = WorkflowEvent("agent_started", "wf_1", "审查:登录", "审查", "{}")
    result = WorkflowEvent(
        "agent_result", "wf_1", "汇总", "",
        json.dumps({"result": {"findings": [
            {"severity": "high", "file": "a.py", "line": "10", "desc": "严重", "fix": "改"}],
            "summary": "完成"}}))
    rec = _Rec()
    snap = {"workflowName": "登录审查", "status": "done",
            "phases": [{"title": "审查"}], "agentCount": 1}
    w = WorkflowWatcher(_FakeAdapter([started, result], snap), rec,
                        str(tmp_path), "sid")
    w.collect()
    asyncio.run(w._finalize())
    report = tmp_path / "deliver" / "workflow-wf_1-report.md"
    assert report.is_file()
    body = report.read_text(encoding="utf-8")
    assert "登录审查" in body and "[high]" in body and "a.py:10" in body
    # 归档事件:时间线上可见战报位置
    archived = [e for e in rec.events if "Workflow 报告已归档" in e["text"]]
    assert archived and "deliver/workflow-wf_1-report.md" in archived[0]["text"]


def test_无产物与无recorder_全程no_op不炸(tmp_path: Path):
    # 空 adapter(locate None):collect/finalize 安静通过
    rec = _Rec()
    w = WorkflowWatcher(_FakeAdapter([]), rec, str(tmp_path), "sid")
    w.collect()
    asyncio.run(w._finalize())
    assert rec.events == []
    # recorder 为 None:工厂返回 nullcontext(run 流程不受影响)
    import contextlib
    ctx = watching_workflow(None, "/x", "sid")
    assert isinstance(ctx, contextlib.nullcontext)
    # adapter 抛异常:collect 不外抛(降级链)
    class _Boom:
        def locate(self, *a):
            raise RuntimeError("格式又变了")
    w2 = WorkflowWatcher(_Boom(), rec, "/x", "sid")  # type: ignore[arg-type]
    w2.collect()  # 不炸即通过


def test_nudge注册表_运行中命中_退出后忽略():
    """hook 唤醒(ADR-003 二期):只对运行中的 watcher 生效。"""
    from infrastructure import workflow_watcher as ww

    rec = _Rec()
    ad = _FakeAdapter([])
    w = WorkflowWatcher(ad, rec, "/tmp/x", "sid-9")
    assert ww.nudge("sid-9") is False  # 未运行:忽略
    asyncio.run(_run_ctx(w, ad))
    assert rec.events, "ctx 内 collect 应被轮询/hook 触发过"


async def _run_ctx(w, ad):
    from infrastructure import workflow_watcher as ww

    async with w:
        if ad is not None:
            ad._events.append(
                WorkflowEvent("agent_started", "wf_1", "a", "p", "{}"))
        assert ww.nudge("sid-9") is True  # 运行中:命中并立即 collect
    assert ww.nudge("sid-9") is False  # 退出后:忽略


def test_baseline跳过历史run_只收本场新增():
    """ADR-003 修:同会话先前的战役 journal 不再堆进本轮(0/12 呼吸根因)。"""
    history = [WorkflowEvent("agent_started", "wf_old", "旧agent", "旧phase", "{}")]
    rec = _Rec()
    ad = _FakeAdapter(list(history))  # locate 有目录;events 会吐历史
    w = WorkflowWatcher(ad, rec, "/tmp/x", "sid-b")
    asyncio.run(_baseline_ctx(w, ad))
    texts = [e["text"] for e in rec.events]
    assert not any("旧agent" in t for t in texts), "历史事件不得进本轮"
    assert any("新agent" in t for t in texts), "本场事件要收"


async def _baseline_ctx(w, ad):
    async with w:
        ad._events.append(WorkflowEvent("agent_started", "wf_new", "新agent", "新phase", "{}"))
        w.collect()
