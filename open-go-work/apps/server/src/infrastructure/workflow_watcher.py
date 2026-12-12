"""Workflow 外化 Watcher(ADR-003 一期):run 期间轮询产物 → turn_event。

用法(async context,包住 claude.run):

    async with watching_workflow(recorder, project.cwd, session.cc_session_id,
                                  sharer=sharer) as wf:
        result = await claude.run(...)

约定:
- 编排事件全部落 steps(tool_use/tool_result),不碰 prompt/text/result
  ——reply 语义不动,前端只是多了一组带结构化 payload 的步骤;
- 任何异常静默降级(与 recorder 同纪律):外化失败绝不阻塞执行;
- 终态(finally_collect)汇总 findings 落项目 deliver/ 并附分享链。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from application.ports import WorkflowAdapter, WorkflowEvent
from infrastructure.claude_code_journal import ClaudeCodeJournalAdapter

logger = logging.getLogger(__name__)

Refresh = Callable[[bool], Awaitable[None]]  # final -> 同步远端副本
ReportWriter = Callable[[str, str], Awaitable[None]]  # (项目内相对路径, 内容) -> 写到归属机器

POLL_SEC = 2.0
DELIVER_DIR = "deliver"
REPORT_FINDING_CAP = 400  # 报告里每条 finding 的字段截断(防巨 payload 撑爆 md)

# 活跃注册表(ADR-003 二期):cc_session_id → 运行中的 watcher。
# hook 事件按此寻址唤醒 collect——hook 只是秒级提示,轮询仍是兜底真相;
# 不在注册表(无战役在跑)则忽略,产物由 run 结束的末拍收。
_ACTIVE: dict[str, WorkflowWatcher] = {}


def nudge(cc_session_id: str | None) -> bool:
    """hook 通道入口:唤醒该 CC 会话的 watcher 立即 collect。返回是否命中。"""
    if not cc_session_id:
        return False
    w = _ACTIVE.get(cc_session_id)
    if w is None:
        return False
    w.collect()
    return True


def watching_workflow(recorder, project_cwd: str, cc_session_id: str | None,
                      *, sharer=None, adapter: WorkflowAdapter | None = None,
                      refresh: Refresh | None = None,
                      report_writer: ReportWriter | None = None):
    """工厂:无 recorder / 无会话锚点时返回 no-op 上下文(零开销降级)。

    远端项目(产物在归属机器上)另传两项:refresh 在每次读产物前把副本同步到本地
    (final=True 为收尾全量同步),report_writer 把报告写回归属机器的项目 deliver/。
    """
    if recorder is None or not cc_session_id:
        return contextlib.nullcontext()
    return WorkflowWatcher(
        adapter or ClaudeCodeJournalAdapter(), recorder, project_cwd,
        cc_session_id, sharer=sharer, refresh=refresh, report_writer=report_writer)


class WorkflowWatcher:
    """轮询 adapter 增量事件 → recorder 落 turn_event;终态汇总交付。"""

    def __init__(self, adapter: WorkflowAdapter, recorder, project_cwd: str,
                 cc_session_id: str, *, sharer=None, refresh: Refresh | None = None,
                 report_writer: ReportWriter | None = None) -> None:
        self._adapter = adapter
        self._refresh = refresh
        self._report_writer = report_writer
        self._recorder = recorder
        self._cwd = project_cwd
        self._cc_sid = cc_session_id
        self._sharer = sharer
        self._cursor = 0
        self._started: list[WorkflowEvent] = []
        self._results: list[WorkflowEvent] = []
        self._task: asyncio.Task | None = None

    # ---- 生命周期 ----

    async def __aenter__(self) -> WorkflowWatcher:
        # 基线游标:跳过历史 run 的事件(同会话先前的战役 journal 还在盘上,
        # 从 0 读会把历代 agent 全量堆进本轮——卡片 0/12 呼吸不灭的根因)。
        # 只取游标丢弃事件;本 run 的新事件都在基线之后,一条不漏。
        await self._refresh_quietly(final=False)  # 远端:基线必须建在最新副本上
        try:
            session_dir = self._adapter.locate(self._cwd, self._cc_sid)
            if session_dir is not None:
                _, self._cursor = self._adapter.events(session_dir, since=0)
        except Exception:
            logger.warning("workflow baseline 失败(按 0 起,可能混入历史)", exc_info=True)
        self._task = asyncio.get_running_loop().create_task(self._loop())
        _ACTIVE[self._cc_sid] = self  # hook 寻址注册
        return self

    async def __aexit__(self, *exc) -> None:
        _ACTIVE.pop(self._cc_sid, None)
        if self._task is not None:
            self._task.cancel()
            # CancelledError 是 BaseException 系,suppress(Exception) 关不住;
            # 不接住会把宿主请求连带取消(实测教训)
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
        await self._refresh_quietly(final=True)  # 远端:收尾全量同步(含子代理转录,用量据此计)
        self.collect()          # 末拍:run 结束后的尾部事件
        await self._finalize()  # 汇总交付(内部全兜底,不抛)

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(POLL_SEC)
            await self._refresh_quietly(final=False)
            self.collect()

    async def _refresh_quietly(self, *, final: bool) -> None:
        """同步失败(节点离线、超时)只降级:按已有副本继续,与 collect 同一纪律。"""
        if self._refresh is None:
            return
        try:
            await self._refresh(final)
        except Exception:
            logger.warning("workflow 产物同步失败(降级,按已有副本继续)", exc_info=True)

    # ---- 事件搬运 ----

    def collect(self) -> None:
        # 降级链(ADR D5):adapter 任何异常只记日志,绝不外抛
        try:
            session_dir = self._adapter.locate(self._cwd, self._cc_sid)
            if session_dir is None:
                return
            events, cursor = self._adapter.events(session_dir, since=self._cursor)
        except Exception:
            logger.warning("workflow collect 失败(降级)", exc_info=True)
            return
        for ev in events:
            if ev.kind == "agent_started":
                self._started.append(ev)
                self._recorder.append(
                    kind="tool_use", tool="agent",
                    text=f"[{ev.phase}] {ev.label}"[:200],
                    payload=json.dumps({
                        "workflow": True, "run_id": ev.run_id,
                        "agent_id": ev.agent_id,  # 前端配对键:result 按它归位
                        "phase": ev.phase, "label": ev.label, "status": "running",
                        "adapter": getattr(self._adapter, "adapter_version", "?"),
                    }, ensure_ascii=False))
            elif ev.kind == "agent_result":
                self._results.append(ev)
                self._recorder.append(
                    kind="tool_result",
                    text=self._result_headline(ev),
                    payload=ev.payload or "{}")
        self._cursor = cursor

    @staticmethod
    def _result_headline(ev: WorkflowEvent) -> str:
        """纯摘要(agent 行已显示 label,这里不再重复前缀)。"""
        try:
            r = json.loads(ev.payload).get("result") or {}
        except (json.JSONDecodeError, AttributeError):
            r = {}
        findings = r.get("findings")
        if isinstance(findings, list):
            sev = [str(f.get("severity", "?")) for f in findings if isinstance(f, dict)]
            return f"{len(findings)} 条发现({', '.join(sev[:8])}{'…' if len(sev) > 8 else ''})"
        return str(r.get("summary") or "完成")[:120]

    # ---- 终态交付(ADR D6:三流出口) ----

    async def _finalize(self) -> None:
        try:
            if not self._results and not self._started:
                return  # 本轮没有编排产物:常态,安静退出
            report = self._report_text()
            rel = await self._deliver(report)
            link = await self._share(report)
            where = f"deliver/{rel}" + (f" · {link}" if link else "")
            self._recorder.append(
                kind="tool_result",
                text=f"Workflow 报告已归档:{where}",
                payload=json.dumps({"workflow": True, "report": rel, "link": link or ""},
                                   ensure_ascii=False))
        except Exception:
            logger.warning("workflow 终态汇总失败(降级,不影响执行)", exc_info=True)

    def _report_text(self) -> str:
        session_dir = self._adapter.locate(self._cwd, self._cc_sid)
        snap = self._adapter.snapshot(session_dir) if session_dir else None
        name = (snap or {}).get("workflowName") or "workflow"
        status = (snap or {}).get("status") or "done"
        phases = " / ".join(str(p.get("title")) for p in (snap or {}).get("phases") or [])
        lines = [f"# Workflow 报告:{name}", ""]
        lines.append(f"> 状态 {status} · {len(self._started)} 个 agent · "
                     + (f"phases: {phases}" if phases else "phases 未知"))
        lines.append("")
        for ev in self._results:
            lines.append(f"## {ev.label}")
            lines.append("")
            try:
                findings = json.loads(ev.payload).get("result", {}).get("findings") or []
            except (json.JSONDecodeError, AttributeError):
                findings = []
            if not findings:
                lines.append("(无结构化 findings)")
            for f in findings:
                if not isinstance(f, dict):
                    continue
                lines.append(
                    f"- **[{f.get('severity', '?')}]** `{str(f.get('file', ''))[:120]}"
                    f"{(':' + str(f['line'])) if f.get('line') else ''}` "
                    + str(f.get("desc", ""))[:REPORT_FINDING_CAP])
                if f.get("fix"):
                    lines.append(f"  - 修法:{str(f['fix'])[:REPORT_FINDING_CAP]}")
            lines.append("")
        return "\n".join(lines)

    def _report_name(self) -> str:
        src = self._results or self._started
        run_id = src[0].run_id if src else "run"
        return f"workflow-{run_id}-report.md"

    async def _deliver(self, report: str) -> str:
        """报告落项目 deliver/:本机直接写;远端经 report_writer 写到归属机器上的项目里。"""
        rel = self._report_name()
        if self._report_writer is not None:
            await self._report_writer(f"{DELIVER_DIR}/{rel}", report)
        else:
            self._save_report(rel, report)
        return rel

    def _save_report(self, rel: str, report: str) -> None:
        deliver = Path(self._cwd) / DELIVER_DIR
        deliver.mkdir(parents=True, exist_ok=True)
        (deliver / rel).write_text(report, encoding="utf-8")

    async def _share(self, report: str) -> str | None:
        if self._sharer is None:
            return None
        with contextlib.suppress(Exception):
            return await self._sharer.share(report, forever=True)
        return None
