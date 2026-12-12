"""远端项目:HTTP 聊天入口到节点子进程再到回合账本,仅替换模型程序。"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from test_open_workd_e2e import (
    ADMIN_KEY,
    ControlPlane,
    _cli,
    _node_env,
    _node_process,
    _wait_running,
    _wait_stale,
    _wait_until,
)
from test_open_workd_e2e import (
    pytestmark as node_required,
)
from websockets.sync.client import connect

from api.routes import router
from infrastructure import transcript as transcript_module
from infrastructure.claude_runner import ClaudeCliRunner
from infrastructure.gitops import GitError, GitOps
from infrastructure.pty_terminal import TerminalManager
from infrastructure.repositories import (
    SqliteMessageLedger,
    SqliteModelStore,
    SqlitePlanStore,
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
    SqliteTurnEventStore,
)
from infrastructure.transcripts import read_history
from modules.open_workd import RemoteTranscriptMirror

pytestmark = node_required


@pytest.fixture(params=[False, True], ids=["one-shot", "pooled"])
def project_plane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[ControlPlane]:
    monkeypatch.setenv("OGW_DB_PATH", str(tmp_path / "e2e.db"))
    plane = ControlPlane(tmp_path)
    plane.app.include_router(router)
    state = plane.app.state
    state.settings = state.settings.model_copy(update={"cc_persistent": request.param})
    state.git_error = GitError
    state.remote_gitops = lambda node_id: GitOps(runner=plane.service.remote.git_runner(node_id))
    state.terminals = TerminalManager()
    state.claude = ClaudeCliRunner(state.settings, remote=plane.service.remote)
    state.projects = SqliteProjectStore(plane.engine, work_root=tmp_path / "control-work")
    state.sessions = SqliteSessionStore(plane.engine)
    state.models = SqliteModelStore(plane.engine)
    state.plans = SqlitePlanStore(plane.engine)
    state.skill_packs = SqliteSkillPackStore(plane.engine)
    state.turn_events = SqliteTurnEventStore(plane.engine)
    state.ledger = SqliteMessageLedger(plane.engine)
    state.transcript_exists = lambda cwd, sid: False
    state.read_history = read_history
    state.rewind_transcript = transcript_module
    state.remote_transcripts = RemoteTranscriptMirror(
        plane.service.remote.transport, tmp_path / "mirror")
    plane.start()
    try:
        yield plane
    finally:
        try:
            asyncio.run_coroutine_threadsafe(state.claude.close_pool(), plane.loop).result(10)
            asyncio.run_coroutine_threadsafe(state.terminals.shutdown(), plane.loop).result(10)
        finally:
            plane.stop()
            plane.engine.dispose()


def enroll_worker(api: httpx.Client, tmp_path: Path, work: Path) -> tuple[int, dict[str, str]]:
    home = tmp_path / "worker"
    env = {
        key: value
        for key, value in _node_env(home).items()
        if key in {"PATH", "LANG", "OPEN_WORKD_HOME", "OPEN_WORKD_DOCTOR_FAKE"}
    }
    env["HOME"] = str(tmp_path)
    token = api.post("/api/open-workd/enroll-tokens", json={"name": "worker"})
    token.raise_for_status()
    enrolled = _cli(
        env,
        "enroll",
        "--server",
        str(api.base_url),
        "--name",
        "worker",
        "--token",
        token.json()["token"],
        "--work-dir",
        str(work),
    )
    assert enrolled.returncode == 0, enrolled.stderr
    command = tmp_path / "remote-chat.mjs"
    shutil.copyfile(Path(__file__).parent / "fixtures" / command.name, command)
    command.chmod(0o700)
    config = home / "config.json"
    settings = json.loads(config.read_text())
    config.write_text(json.dumps({**settings, "claude_command": str(command)}))
    node_id = api.get("/api/open-workd/nodes").json()[0]["id"]
    return node_id, env


def init_repo_in_terminal(plane: ControlPlane, project_id: int) -> None:
    with connect(f"ws://127.0.0.1:{plane.port}/ws/terminal/{project_id}") as ws:
        ws.send(json.dumps({"type": "auth", "key": ADMIN_KEY, "rows": 24, "cols": 80}))
        assert json.loads(ws.recv(timeout=5))["type"] == "replay"
        # 拆分标记:PTY 回显输入本身不是命令已在节点执行的证据。
        ws.send(json.dumps({"type": "input", "data": "git init -q && printf 'repo-%s\\n' ready\n"}))
        text = ""
        deadline = time.monotonic() + 5
        while "repo-ready" not in text:
            frame = json.loads(ws.recv(timeout=max(0, deadline - time.monotonic())))
            assert frame["type"] == "output", frame
            text += frame["data"]


def completed_turn(api: httpx.Client, session_id: int) -> dict[str, Any] | None:
    response = api.get(f"/api/sessions/{session_id}/turns")
    response.raise_for_status()
    return next((b for b in response.json()["blocks"] if b["state"] == "done"), None)


def test_should_record_edit_and_reply_when_chat_runs_on_enrolled_node(
    project_plane: ControlPlane,
    tmp_path: Path,
) -> None:
    work = tmp_path / "node-work"
    work.mkdir()
    with httpx.Client(base_url=project_plane.base_url, headers={"X-Admin-Key": ADMIN_KEY}) as api:
        node_id, env = enroll_worker(api, tmp_path, work)
        with _node_process(env):
            _wait_running(project_plane, node_id)
            api.patch(
                f"/api/open-workd/machines/{node_id}", json={"model_source": "subscription"}
            ).raise_for_status()
            project = api.post(
                "/api/projects",
                params={
                    "sender": "e2e", "slug": "demo", "name": "demo",
                    "node_id": node_id, "cwd": str(work),
                },
            )
            project.raise_for_status()
            project_id = project.json()["project"]["id"]
            base = f"/api/projects/{project_id}"
            api.put(
                f"{base}/file", json={"path": "note.txt", "content": "before\n"}
            ).raise_for_status()
            chat = {"project_id": project_id, "text": "edit note"}
            api.post("/api/chat", json=chat).raise_for_status()
            session_id = api.get(f"{base}/sessions").json()[0]["id"]
            turn = _wait_until(lambda: completed_turn(api, session_id), 15, "remote edit turn")
            assert turn["reply"] == "Edited on the node", turn["reply"]
            (changed,) = turn["changed_files"]
            assert (changed["added"], changed["removed"], changed["partial"]) == (1, 1, False)
            diff = api.get(
                f"/api/sessions/{session_id}/turns/1/diff", params={"path": changed["path"]}
            )
            assert diff.json()["hunks"][0]["lines"] == ["-before", "+after"]
            content = api.get(f"{base}/file", params={"path": "note.txt"})
            assert content.json()["content"] == "after\n"
            assert (work / "note.txt").read_text() == "after\n"
            init_repo_in_terminal(project_plane, project_id)
            status = api.get(f"{base}/git/status")
            status.raise_for_status()
            assert {"mark": "?", "path": "note.txt"} in status.json()["entries"]
        _wait_stale(project_plane, node_id)
        refused = api.post("/api/chat", json=chat)
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "machine_unavailable"


CC_SID = "3f2b8c1e-9a4d-4e7b-b1c2-5d6e7f8a9b0c"


def _cc_line(cwd: Path, kind: str, text: str) -> str:
    """CC 的会话行:每行都记着会话的 cwd,节点据此确认会话跑在 work_dirs 内才肯给。"""
    content: Any = text if kind == "user" else [{"type": "text", "text": text}]
    return json.dumps({
        "type": kind, "cwd": str(cwd), "message": {"role": kind, "content": content},
    }) + "\n"


def test_should_read_history_and_rewind_on_the_node_when_the_transcript_lives_there(
    project_plane: ControlPlane,
    tmp_path: Path,
) -> None:
    """转录类能力走真实链路:节点 transcript.* -> 控制面副本 -> 历史解析 / 回退截断回写节点。"""
    work = tmp_path / "node-work"
    work.mkdir()
    with httpx.Client(base_url=project_plane.base_url, headers={"X-Admin-Key": ADMIN_KEY}) as api:
        node_id, env = enroll_worker(api, tmp_path, work)
        with _node_process(env):
            _wait_running(project_plane, node_id)
            project = api.post(
                "/api/projects",
                params={
                    "sender": "e2e", "slug": "demo", "name": "demo",
                    "node_id": node_id, "cwd": str(work),
                },
            )
            project.raise_for_status()
            project_id = project.json()["project"]["id"]
            sessions = project_plane.app.state.sessions
            session = sessions.ensure_current(project_id, "e2e")
            sessions.save_cc_session(session.id, CC_SID, "e2e")
            # 节点进程的 HOME 是 tmp_path:CC 在那台机器上把转录写在这里
            cc_dir = (tmp_path / ".claude" / "projects"
                      / re.sub(r"[^A-Za-z0-9]", "-", str(work.resolve())))
            cc_dir.mkdir(parents=True)
            transcript = cc_dir / f"{CC_SID}.jsonl"
            kept = _cc_line(work, "user", "first") + _cc_line(work, "assistant", "one")
            transcript.write_text(
                kept + _cc_line(work, "user", "second") + _cc_line(work, "assistant", "two"))

            history = api.get(f"/api/sessions/{session.id}/history")
            history.raise_for_status()
            assert [m["text"] for m in history.json()] == ["first", "one", "second", "two"]

            rewound = api.post(f"/api/sessions/{session.id}/rewind", json={"turn_no": 2})
            assert rewound.status_code == 200, rewound.text
            assert transcript.read_text() == kept
            assert list(cc_dir.glob(f"{CC_SID}.rewind-*.bak"))
