"""Workflow 防腐层用例(ADR-003 D2):locate 兜底 / 增量 / 降级 / 快照。

CC 产物格式无契约保证——本层的行为底线:格式不识别时 warning + 尽力,
绝不抛异常(降级链 D5)。
"""
from __future__ import annotations

import json
from pathlib import Path

from infrastructure.claude_code_journal import ClaudeCodeJournalAdapter


def _make_session(tmp_path: Path, sid: str = "sess-1") -> Path:
    """伪造 CC 产物目录:projects/<munged>/<sid>/。"""
    d = tmp_path / ".claude" / "projects" / "-home-x-work-p1" / sid
    (d / "subagents" / "workflows" / "wf_test01").mkdir(parents=True)
    (d / "workflows").mkdir()
    (d / "workflows" / "wf_test01.json").write_text(json.dumps({
        "runId": "wf_test01", "status": "running", "workflowName": "audit",
        "phases": [{"title": "审查"}, {"title": "复核"}], "agentCount": 3,
    }), encoding="utf-8")
    return d


def _journal_line(rtype: str, **kw) -> str:
    base = {"type": rtype, "key": "v2:abc", "agentId": "a1"}
    base.update(kw)
    return json.dumps(base, ensure_ascii=False)


def test_locate用glob兜底_不依赖munge规则(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    _make_session(tmp_path)
    ad = ClaudeCodeJournalAdapter()
    hit = ad.locate("/home/x/work/p1", "sess-1")
    assert hit is not None and hit.name == "sess-1"
    assert ad.locate("/anywhere", "ghost-sid") is None
    assert ad.locate("/anywhere", None) is None


def test_events增量与游标(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    d = _make_session(tmp_path)
    j = d / "subagents" / "workflows" / "wf_test01" / "journal.jsonl"
    j.write_text(_journal_line("launched") + "\n"
                 + _journal_line("started", label="audit:one", phase="审查") + "\n",
                 encoding="utf-8")
    ad = ClaudeCodeJournalAdapter()
    evs, cur = ad.events(d, since=0)
    assert cur == 2
    assert [e.kind for e in evs] == ["agent_started"]
    assert evs[0].label == "audit:one" and evs[0].phase == "审查"

    # 追加 result(含 findings):增量读,since 之后只有新行
    j.write_text(j.read_text(encoding="utf-8") + _journal_line(
        "result", result={"findings": [{"severity": "high", "file": "a.py",
                                        "desc": "x", "fix": "y"}],
                          "summary": "一轮完成"}) + "\n", encoding="utf-8")
    evs2, cur2 = ad.events(d, since=cur)
    assert cur2 == 3 and len(evs2) == 1 and evs2[0].kind == "agent_result"


def test_坏行与未知指纹_降级不炸(tmp_path: Path, monkeypatch, caplog):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    d = _make_session(tmp_path)
    j = d / "subagents" / "workflows" / "wf_test01" / "journal.jsonl"
    j.write_text("not-json\n"
                 + _journal_line("started", key="v9:future", label="a", phase="p") + "\n",
                 encoding="utf-8")
    ad = ClaudeCodeJournalAdapter()
    evs, _ = ad.events(d)
    assert len(evs) == 1  # 坏行跳过,好行尽力解析
    assert ad.last_fingerprint_warning is True  # 版本指纹告警(可观察标志)


def test_snapshot取最新快照(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    d = _make_session(tmp_path)
    ad = ClaudeCodeJournalAdapter()
    snap = ad.snapshot(d)
    assert snap["workflowName"] == "audit" and snap["status"] == "running"
    # 目录不存在:安静 None,不抛
    assert ad.snapshot(tmp_path / "void") is None


def test_result增量反查label_started在窗口外(tmp_path, monkeypatch):
    """label 映射全量预扫:started 已消费后,result 仍能拿到强 label。"""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    d = _make_session(tmp_path)
    j = d / "subagents" / "workflows" / "wf_test01" / "journal.jsonl"
    j.write_text(
        _journal_line("started", agentId="a1", label="audit:chat-sync", phase="审查") + "\n",
        encoding="utf-8")
    ad = ClaudeCodeJournalAdapter()
    evs1, cur = ad.events(d)          # 消费掉 started
    assert evs1[0].label == "audit:chat-sync"
    j.write_text(j.read_text(encoding="utf-8") + _journal_line(
        "result", agentId="a1",
        result={"findings": [{"severity": "high", "file": "x", "desc": "d", "fix": "f"}],
                "summary": "一轮完成"}) + "\n", encoding="utf-8")
    evs2, _ = ad.events(d, since=cur)  # 增量只有 result,started 已在窗口外
    assert evs2[0].label == "audit:chat-sync"  # 反查命中,不再是"agent 完成"
    assert evs2[0].agent_id == "a1"


def test_should_locate_the_session_dir_under_a_given_root_when_reading_a_mirror(tmp_path):
    """远端项目的产物在转录副本里:同样的目录形状,只是根不同。"""
    from infrastructure.claude_code_journal import ClaudeCodeJournalAdapter

    session_dir = tmp_path / "node1-work-p5" / "sid-9"
    session_dir.mkdir(parents=True)
    adapter = ClaudeCodeJournalAdapter(projects_root=tmp_path)
    assert adapter.locate("/srv/work/app", "sid-9") == session_dir
