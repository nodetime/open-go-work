"""热审批用例(specs/2026-10-12-hot-approval-design):内存审批表。

桥(CC 子进程)提交权限请求 → 前端裁决(allow/deny/answer)→ 桥 long-poll
取裁决;窗口内无人应答自动 deny(降级链:plan 段文本收尾 → 两段式接住)。
纯内存:重启丢 pending → 桥取不到裁决自动超时,自洽,不入库。
"""
from __future__ import annotations

import asyncio
import itertools
import time

from application.ports import Redactor

_KIND = {"ExitPlanMode": "plan", "AskUserQuestion": "question"}
_KEEP = 20  # 已决留最近 20 条(前端反馈「刚才批了什么」)
# 执行段自动放行白名单:显式写/执行工具。未知 tool_name(control_request
# 等新版包装与未来新工具)永不自动——一律弹卡问人(用户实报「无脑 allow」)
_AUTO_TOOLS = {
    "Bash", "Write", "Edit", "MultiEdit", "NotebookEdit",
    "WebFetch", "WebSearch", "KillShell", "BashOutput",
}


def _kind_of(tool_name: str, tool_input: dict) -> str:
    """分类:结构判据优先于名字(抗命名变化——新版可能把提问包装成
    control_request 等新名递来,questions/plan 结构是不会骗人的)。"""
    if isinstance(tool_input.get("questions"), list) and tool_input["questions"]:
        return "question"
    if isinstance(tool_input.get("plan"), str):
        return "plan"
    return _KIND.get(tool_name, "permission")


class ApprovalService:
    """redact 为脱敏端口(Redactor,组装根注入 infrastructure 实现)。"""

    def __init__(self, *, redact: Redactor | None = None, window_sec: float = 110.0,
                 auto_window_sec: float = 1800.0) -> None:
        self._redact: Redactor = redact or (lambda s: s)
        self._window = window_sec
        self._auto_window = auto_window_sec
        self._auto_until = 0.0  # 计划获批后的执行段自动放行窗口
        self._ids = itertools.count(1)
        self._items: dict[int, dict] = {}
        self._events: dict[int, asyncio.Event] = {}

    # ---- 桥侧 ------------------------------------------------------------
    def create(self, tool_name: str, tool_input: dict) -> int:
        aid = next(self._ids)
        redacted = self._redact_json(tool_input or {})
        self._items[aid] = {
            "id": aid,
            "kind": _kind_of(tool_name, redacted),
            "tool_name": tool_name,
            "input": redacted,
            "status": "pending",
            "created_at": time.time(),
            "decided_at": None,
            "verdict": None,
        }
        # 计划获批后的执行段放行窗内:白名单执行工具自动批(等效两段式的
        # acceptEdits;plan/question/未知工具永不自动),留痕不弹卡
        if (self._items[aid]["kind"] == "permission"
                and tool_name in _AUTO_TOOLS and time.time() < self._auto_until):
            self._settle(aid, "allow", "计划已获批,执行段自动放行")
        return aid

    async def await_verdict(self, aid: int) -> dict:
        """桥的 long-poll:窗口内等裁决;超时自动 deny「用户未响应」。"""
        item = self._items.get(aid)
        if item is None:
            return {"behavior": "deny", "message": "审批记录不存在(服务可能重启)"}
        if item["status"] == "pending":
            ev = asyncio.Event()
            self._events[aid] = ev
            try:
                await asyncio.wait_for(ev.wait(), timeout=self._window)
            except TimeoutError:
                if item["status"] == "pending":
                    self._settle(aid, "deny", "审批超时(用户未响应),已自动拒绝")
            finally:
                self._events.pop(aid, None)
        v = item["verdict"]
        assert v is not None  # settle 后必有
        return v

    # ---- 前端侧 ----------------------------------------------------------
    def list(self) -> list[dict]:
        """新→旧;已决仅留最近 _KEEP 条(顺带清扫)。"""
        done = [a for a in self._items.values() if a["status"] != "pending"]
        if len(done) > _KEEP:
            for a in sorted(done, key=lambda x: x["decided_at"] or 0)[:-_KEEP]:
                self._items.pop(a["id"], None)
        return sorted(
            ({"verdict" if k == "verdict" else k: v for k, v in a.items()
              if k != "verdict"} | {"verdict": a["verdict"]["behavior"]
                                    if a["verdict"] else None}
             for a in self._items.values()),
            key=lambda x: -x["id"])

    def decide(self, aid: int, verdict: str, message: str = "") -> dict | None:
        """allow / deny / answer(answer=代答:deny 语义带答案 message)。"""
        item = self._items.get(aid)
        if item is None or item["status"] != "pending":
            return None
        if verdict == "allow":
            self._settle(aid, "allow", message or "用户已批准")
            if item["tool_name"] == "ExitPlanMode":
                # 批准计划 = 授权执行该计划:开执行段自动放行窗
                self._auto_until = time.time() + self._auto_window
        elif verdict == "deny":
            self._settle(aid, "deny", message or "用户已拒绝")
        elif verdict == "answer":
            self._settle(aid, "deny", message or "用户未作答")
        else:
            return None
        return self._items[aid]["verdict"]

    def last_verdict(self, tool_name: str) -> dict | None:
        """该工具最近一次裁决(plan 热路径收尾判定「桥内批没批过」)。"""
        for a in sorted(self._items.values(), key=lambda x: -x["id"]):
            if a["tool_name"] == tool_name and a["verdict"] is not None:
                return a["verdict"]
        return None

    # ---- 内部 ------------------------------------------------------------
    def _settle(self, aid: int, behavior: str, message: str) -> None:
        item = self._items[aid]
        item["status"] = {"allow": "approved", "deny": "timeout"
                          if message.startswith("审批超时") else "denied"}[behavior]
        item["decided_at"] = time.time()
        item["verdict"] = {"behavior": behavior, "message": message}
        ev = self._events.get(aid)
        if ev is not None:
            ev.set()

    def _redact_json(self, obj):
        """深脱敏:字符串过 redact,容器递归(审批卡要展示参数全貌)。"""
        if isinstance(obj, str):
            return self._redact(obj)
        if isinstance(obj, dict):
            return {k: self._redact_json(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._redact_json(v) for v in obj]
        return obj
