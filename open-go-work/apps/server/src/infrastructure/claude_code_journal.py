"""CC Workflow 产物防腐层(ADR-003 D2):CC 文件格式只许出现在本文件。

上游事实(2026-10-07,CC 2.2.x 本机实测),无契约保证——格式演进时只改这里:

    ~/.claude/projects/<munged-cwd>/<cc-session-id>/
      workflows/wf_<runId>.json                      运行快照
      subagents/workflows/wf_<runId>/journal.jsonl   编排事件流
      subagents/workflows/wf_<runId>/agent-*.jsonl   子代理 transcript

纪律(ADR D4/D5):版本指纹只认特征、不认承诺;解析尽力 + warning,
绝不抛异常——外化层失败只损失可见性,不阻塞执行。
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from application.ports import WorkflowEvent

logger = logging.getLogger(__name__)

# 版本指纹:当前 journal 记录的 key 带 v2: 前缀(实测 foundation-audit 战役)
KNOWN_KEY_PREFIX = "v2:"
PAYLOAD_CAP = 256 * 1024  # findings 可能很大,入库上限对齐 runner 纪律


class ClaudeCodeJournalAdapter:
    """WorkflowAdapter 实现:读 ~/.claude/ 产物,翻译成统一事件。

    无状态、可重入;locate 用 glob 兜底(不依赖 munge 规则推导,
    CC 改目录命名法也不受影响)。
    """

    adapter_version = "cc-journal-v1"
    # 诊断标志(最近一次 events 是否遇到未知指纹;测试与排障用)
    last_fingerprint_warning = False

    def __init__(self, projects_root: Path | None = None) -> None:
        # None = 本机 ~/.claude/projects;远端项目传转录副本的根(同一目录形状)
        self._projects_root = projects_root

    def locate(self, project_cwd: str, cc_session_id: str | None) -> Path | None:
        if not cc_session_id:
            return None
        projects_root = self._projects_root or Path.home() / ".claude" / "projects"
        try:
            hits = sorted(projects_root.glob(f"*/{cc_session_id}"))
        except OSError:
            return None
        if not hits:
            return None
        if len(hits) > 1:
            logger.warning("workflow 产物目录命中 %d 个,取首个(会话 id 撞名)", len(hits))
        return hits[0]

    def events(self, session_dir: Path, *, since: int = 0) -> tuple[list[WorkflowEvent], int]:
        """增量读全部 run 的 journal;since/返回游标都是"已消费总行数"。

        多个 wf_* 并存时按目录序拼接计数——游标跨 run 单调,重入安全。
        result 自身不带 label:journal 先 started 后 result,这里对每个
        run 全量预扫 agentId→label 映射(journal 体积 KB 级,成本可忽略),
        增量窗口里的 result 也能反查到强 label。
        """
        out: list[WorkflowEvent] = []
        cursor = 0
        consumed = 0
        wf_root = session_dir / "subagents" / "workflows"
        try:
            run_dirs = sorted(wf_root.glob("wf_*")) if wf_root.is_dir() else []
            for run_dir in run_dirs:
                journal = run_dir / "journal.jsonl"
                if not journal.is_file():
                    continue
                lines = journal.read_text(encoding="utf-8", errors="replace").splitlines()
                labels = self._label_map(lines)
                total = consumed + len(lines)
                if total > since:
                    out.extend(self._parse_lines(
                        run_dir.name, lines[max(0, since - consumed):], labels))
                consumed = total
                cursor = max(cursor, consumed)
        except OSError as e:
            logger.warning("workflow journal 读取失败(降级): %s", e)
        return out, cursor

    @staticmethod
    def _label_map(lines: list[str]) -> dict[str, str]:
        """全量预扫 started 行:agentId → label。"""
        out: dict[str, str] = {}
        for ln in lines:
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if isinstance(rec, dict) and rec.get("type") == "started":
                aid = str(rec.get("agentId") or "")
                if aid:
                    out[aid] = str(rec.get("label") or "")
        return out

    def snapshot(self, session_dir: Path) -> dict | None:
        """运行快照:workflows/wf_*.json(name/status/phases/agentCount)。"""
        try:
            snaps = sorted((session_dir / "workflows").glob("wf_*.json"))
            if not snaps:
                return None
            d = json.loads(snaps[-1].read_text(encoding="utf-8", errors="replace"))
            if not isinstance(d, dict):
                return None
            return d
        except (OSError, json.JSONDecodeError) as e:
            logger.warning("workflow 快照读取失败(降级): %s", e)
            return None

    # ---- 内部:单 run 的 journal 行解析(尽力 + 指纹告警) ----

    def _parse_lines(self, run_id: str, lines: list[str],
                     labels: dict[str, str] | None = None) -> list[WorkflowEvent]:
        labels = labels or {}
        out: list[WorkflowEvent] = []
        warned = False
        for ln in lines:
            ln = ln.strip()
            if not ln:
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                logger.warning("workflow journal 坏行已跳过: %r", ln[:120])
                continue
            if not isinstance(rec, dict):
                continue
            key = str(rec.get("key") or "")
            if key and not key.startswith(KNOWN_KEY_PREFIX) and not warned:
                warned = True  # 版本指纹不匹配:告警一次,尽力解析不阻断
                self.last_fingerprint_warning = True
                logger.warning(
                    "journal key 指纹非 %s(CC 格式可能已演进),按尽力模式解析",
                    KNOWN_KEY_PREFIX)
            rtype = rec.get("type")
            if rtype == "started":
                out.append(WorkflowEvent(
                    kind="agent_started", run_id=run_id,
                    label=str(rec.get("label") or "?"),
                    phase=str(rec.get("phase") or ""),
                    payload=json.dumps(rec, ensure_ascii=False)[:PAYLOAD_CAP],
                    agent_id=str(rec.get("agentId") or "")))
            elif rtype == "result":
                aid = str(rec.get("agentId") or "")
                out.append(WorkflowEvent(
                    kind="agent_result", run_id=run_id,
                    label=labels.get(aid) or self._label_of(rec),
                    phase="",
                    payload=json.dumps(rec, ensure_ascii=False)[:PAYLOAD_CAP],
                    agent_id=aid))
        return out

    @staticmethod
    def _label_of(rec: dict) -> str:
        """result 记录自身不带 label(实测):从 summary 里借一句可读文本。"""
        r = rec.get("result")
        if isinstance(r, dict) and r.get("summary"):
            return str(r["summary"])[:80]
        return "agent 完成"
