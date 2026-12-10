"""控制面执行路由(IM 链):远端项目的派任务入口先过归属机器闸门,参数带归属机器。"""
from __future__ import annotations

from dataclasses import replace
from typing import Any

from test_process_message import (
    FakeLedger,
    FakeModels,
    FakeProjects,
    FakeReplier,
    FakeSessions,
    FakeSharer,
    make_msg,
    proj,
)

from application.ports import ClaudeResult
from application.process_message import ProcessMessage
from domain.execution import MachineUnavailable
from domain.project import Project
from domain.reply_policy import ReplyPolicy

NODE = 9


class KwClaude:
    def __init__(self) -> None:
        self.kwargs: list[dict[str, Any]] = []

    def is_busy(self, session_id: str) -> bool:
        return False

    async def run(self, prompt: str, session_id: str | None = None, **kw: Any) -> ClaudeResult:
        self.kwargs.append(kw)
        return ClaudeResult(text="好", session_id="cc-1")


def make(gate: Any) -> tuple[ProcessMessage, FakeReplier, KwClaude]:
    remote = replace(proj(1), cwd="/srv/work/r1", node_id=NODE)
    claude, replier = KwClaude(), FakeReplier()
    uc = ProcessMessage(
        policy=ReplyPolicy(max_chars=100, head_chars=20), claude=claude,  # type: ignore[arg-type]
        replier=replier, sharer=FakeSharer(), ledger=FakeLedger(),
        projects=FakeProjects([remote]), sessions=FakeSessions(), models=FakeModels(),
        reply_session_tag=False, machine_gate=gate,
    )
    return uc, replier, claude


async def test_should_pass_owner_machine_to_runner_when_im_message_targets_remote_project() -> None:
    gated: list[Project] = []
    uc, _, claude = make(gated.append)
    assert await uc.execute(make_msg("hi")) == "replied"
    assert claude.kwargs[0]["node_id"] == NODE and claude.kwargs[0]["cwd"] == "/srv/work/r1"
    assert [p.node_id for p in gated] == [NODE]


async def test_should_reply_reason_without_running_when_owner_machine_unavailable() -> None:
    def gate(project: Project) -> None:
        raise MachineUnavailable("n1", "stale", "机器离线,项目只读")

    uc, replier, claude = make(gate)
    assert await uc.execute(make_msg("hi")) == "failed"
    assert claude.kwargs == []
    assert any("机器离线" in text for text in replier.replies)
