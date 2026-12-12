"""控制面执行路由(接口层):远端项目的文件/git/终端/对话入口按归属机器路由,
不可用 409 machine_unavailable;转录类经节点 transcript.* 同步到控制面副本后复用。

节点用真实握手的测试 WS 连接保持在线(可用性判定走真实路径),节点侧 RPC 应答由
替换 registry.request 的假节点给出(节点处理器由并行任务实现)。
"""
from __future__ import annotations

import base64
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_open_workd_server import ADMIN, Env, FakeClock, FakeMonotonic, Node, rpc

from api.routes import router as api_router
from application.schedule_service import ScheduleService
from config import Settings
from domain.execution import MachineUnavailable
from infrastructure.db import make_engine
from infrastructure.files import SafeFileBrowser
from infrastructure.gitops import GitOps
from infrastructure.pty_terminal import TerminalManager
from infrastructure.repositories import (
    SqliteProjectStore,
    SqliteSessionStore,
    SqliteSkillPackStore,
)
from infrastructure.schedule_store import SchedulerRunner, SqliteScheduleStore, engine_for
from infrastructure.transcripts import read_history
from modules.open_workd import (
    OpenWorkdService,
    RemoteTranscriptMirror,
    RpcRemoteError,
    RpcTimeout,
    SqliteOpenWorkdStore,
    open_workd_router,
)

WORK_DIR = "/srv/work"
REMOTE_CWD = f"{WORK_DIR}/r1"


class FakeNodeRpc:
    """替换 registry.request:按方法给协议形状的应答并记录调用。"""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.answers: dict[str, Any] = {}

    async def __call__(
        self, node_id: int, method: str, params: dict[str, Any], timeout: float
    ) -> Any:
        self.calls.append((method, params))
        answer = self.answers.get(method, {"ok": True})
        if isinstance(answer, Exception):
            raise answer
        return answer(params) if callable(answer) else answer

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]


class _NoLedger:
    def list_recent(self, **_: Any) -> list[Any]:
        return []


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[Env]:
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    service = OpenWorkdService(SqliteOpenWorkdStore(engine), clock=FakeClock(), server_name="srv")
    app = FastAPI()
    app.include_router(open_workd_router)
    app.include_router(api_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.open_workd = service
    app.state.projects = SqliteProjectStore(engine, work_root=tmp_path / "work")
    app.state.sessions = SqliteSessionStore(engine)
    app.state.skill_packs = SqliteSkillPackStore(engine)
    app.state.make_browser = SafeFileBrowser
    app.state.gitops = GitOps()
    app.state.remote_gitops = lambda node_id: GitOps(
        runner=service.remote.git_runner(node_id))
    app.state.terminals = TerminalManager()
    app.state.read_history = read_history
    app.state.ledger = _NoLedger()  # 历史接口给 assistant 条目附 IM 回执;此处无出站流水
    app.state.remote_transcripts = RemoteTranscriptMirror(
        service.remote.transport, tmp_path / "mirror")
    with TestClient(app) as client:
        yield Env(client, service, engine, service._clock, FakeMonotonic())  # type: ignore[arg-type]


@contextmanager
def remote_project(env: Env) -> Iterator[tuple[int, FakeNodeRpc]]:
    """节点在线 + 远端项目 + 假节点应答;退出上下文即节点断线。"""
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        response = env.client.post(
            "/api/projects",
            params={"sender": "u1", "slug": "r1", "name": "r1", "node_id": node.node_id,
                    "cwd": REMOTE_CWD},
            headers=ADMIN)
        assert response.status_code == 200, response.text
        fake = FakeNodeRpc()
        env.service.registry.request = fake  # type: ignore[method-assign]
        yield response.json()["project"]["id"], fake


def offline_project(env: Env) -> tuple[int, Node]:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    response = env.client.post(
        "/api/projects",
        params={"sender": "u1", "slug": "r1", "name": "r1", "node_id": node.node_id,
                "cwd": REMOTE_CWD},
        headers=ADMIN)
    return response.json()["project"]["id"], node


def fs_entry(name: str, kind: str = "file") -> dict[str, Any]:
    return {"name": name, "path": f"{REMOTE_CWD}/{name}", "kind": kind, "size": 1, "mtime_ms": 0}


# ---------------------------------------------------------------- 文件
def test_should_list_files_through_node_when_project_is_remote(env: Env) -> None:
    with remote_project(env) as (pid, fake):
        fake.answers["fs.list"] = {"entries": [fs_entry("a.txt"), fs_entry("src", "dir")]}
        response = env.client.get(f"/api/projects/{pid}/files", headers=ADMIN)
    assert response.status_code == 200
    assert [e["name"] for e in response.json()] == ["src", "a.txt"]
    assert fake.calls[0] == ("fs.list", {"path": REMOTE_CWD, "depth": 1})


def test_should_upload_through_node_when_project_is_remote(env: Env) -> None:
    with remote_project(env) as (pid, fake):
        fake.answers["fs.stat"] = RpcRemoteError(-32000, "ENOENT: no such file")  # 目标名未被占
        response = env.client.post(
            f"/api/projects/{pid}/upload", files={"file": ("a.txt", b"hi")}, headers=ADMIN)
    assert response.status_code == 200, response.text
    write = next(p for m, p in fake.calls if m == "fs.write")
    assert base64.b64decode(write["data_base64"]) == b"hi"
    assert write["path"].startswith(f"{REMOTE_CWD}/uploads/")


def test_should_return_409_remote_unsupported_when_grepping_remote_project(env: Env) -> None:
    with remote_project(env) as (pid, _):
        response = env.client.get(f"/api/projects/{pid}/file-grep?q=needle", headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "remote_unsupported"


def test_should_return_409_machine_unavailable_when_remote_machine_offline(env: Env) -> None:
    pid, _ = offline_project(env)
    response = env.client.get(f"/api/projects/{pid}/files", headers=ADMIN)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["code"] == "machine_unavailable"
    assert (detail["machine"], detail["state"]) == ("n1", "stale")
    assert detail["message"]


def test_should_return_504_when_node_does_not_answer_in_time(env: Env) -> None:
    with remote_project(env) as (pid, fake):
        fake.answers["fs.list"] = RpcTimeout("slow")
        response = env.client.get(f"/api/projects/{pid}/files", headers=ADMIN)
    assert response.status_code == 504


def test_should_keep_local_file_listing_when_project_is_on_server(env: Env) -> None:
    created = env.client.post(
        "/api/projects", params={"sender": "u1", "slug": "srv", "name": "srv"},
        headers=ADMIN).json()
    response = env.client.get(f"/api/projects/{created['project']['id']}/files", headers=ADMIN)
    assert response.status_code == 200
    assert "uploads" in {e["name"] for e in response.json()}


# ---------------------------------------------------------------- git
def test_should_run_git_status_on_node_without_config_overrides_when_remote(env: Env) -> None:
    def git(params: dict[str, Any]) -> dict[str, Any]:
        args = params["args"]
        if args[:2] == ["rev-parse", "--show-toplevel"]:
            return {"code": 0, "stdout": REMOTE_CWD + "\n", "stderr": ""}
        if args[0] == "status":
            return {"code": 0, "stdout": "## main\n M a.py\n", "stderr": ""}
        return {"code": 0, "stdout": "", "stderr": ""}

    with remote_project(env) as (pid, fake):
        fake.answers["git.run"] = git
        response = env.client.get(f"/api/projects/{pid}/git/status", headers=ADMIN)
    assert response.status_code == 200, response.text
    assert response.json()["branch"] == "main"
    assert all("-c" not in p["args"] and p["cwd"] == REMOTE_CWD for _, p in fake.calls)


def test_should_reject_git_commit_when_remote_machine_offline(env: Env) -> None:
    pid, _ = offline_project(env)
    response = env.client.post(
        f"/api/projects/{pid}/git/commit", json={"message": "m", "paths": []}, headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "machine_unavailable"


# ---------------------------------------------------------------- 对话 / 转录类
def test_should_return_409_machine_unavailable_when_chatting_on_offline_machine(env: Env) -> None:
    pid, _ = offline_project(env)
    response = env.client.post(
        "/api/chat", json={"project_id": pid, "text": "hi"}, headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "machine_unavailable"


CC_SID = "3f2b8c1e-9a4d-4e7b-b1c2-5d6e7f8a9b0c"
TRANSCRIPT = (
    b'{"type":"user","message":{"role":"user","content":"hello"},"timestamp":"t1"}\n'
    b'{"type":"assistant","message":{"content":[{"type":"text","text":"hi there"}]},'
    b'"timestamp":"t2"}\n'
)


def _session_with_anchor(env: Env, pid: int) -> int:
    sessions = env.client.app.state.sessions  # type: ignore[attr-defined]
    session = sessions.ensure_current(pid, "t")
    sessions.save_cc_session(session.id, CC_SID, "t")
    return int(session.id)


def _serve_transcript(fake: FakeNodeRpc) -> None:
    fake.answers["transcript.list"] = {
        "files": [{"rel": f"{CC_SID}.jsonl", "size": len(TRANSCRIPT), "mtime_ms": 0}],
        "truncated": False,
    }
    fake.answers["transcript.read"] = lambda params: {
        "data_base64": base64.b64encode(
            TRANSCRIPT[params["offset"]:params["offset"] + params["length"]]).decode(),
        "total_size": len(TRANSCRIPT),
    }


def test_should_read_history_from_the_owning_machine_when_it_is_online(env: Env) -> None:
    with remote_project(env) as (pid, fake):
        _serve_transcript(fake)
        sid = _session_with_anchor(env, pid)
        response = env.client.get(f"/api/sessions/{sid}/history", headers=ADMIN)
    assert response.status_code == 200, response.text
    assert [(m["role"], m["text"]) for m in response.json()] == [
        ("user", "hello"), ("assistant", "hi there")]
    assert fake.methods()[:2] == ["transcript.list", "transcript.read"]


def test_should_serve_the_cached_copy_when_the_owning_machine_is_offline(env: Env) -> None:
    pid, _ = offline_project(env)
    sid = _session_with_anchor(env, pid)
    response = env.client.get(f"/api/sessions/{sid}/history", headers=ADMIN)
    assert response.status_code == 200, response.text
    assert response.json() == []


def test_should_ask_to_upgrade_when_the_node_lacks_transcript_methods(env: Env) -> None:
    with remote_project(env) as (pid, fake):
        fake.answers["transcript.list"] = RpcRemoteError(-32601, "method not found")
        sid = _session_with_anchor(env, pid)
        response = env.client.get(f"/api/sessions/{sid}/history", headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "remote_unsupported"


def test_should_return_409_machine_unavailable_when_rewinding_on_offline_machine(
    env: Env,
) -> None:
    pid, _ = offline_project(env)
    sid = _session_with_anchor(env, pid)
    response = env.client.post(
        f"/api/sessions/{sid}/rewind", json={"turn_no": 1}, headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "machine_unavailable"


def test_should_return_409_remote_unsupported_when_setting_plan_dir_on_remote(env: Env) -> None:
    pid, _ = offline_project(env)
    response = env.client.get(f"/api/projects/{pid}/plan-dir", headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["detail"]["feature"] == "plan_dir"


# ---------------------------------------------------------------- 终端
def test_should_send_machine_unavailable_frame_when_terminal_opened_on_offline_machine(
    env: Env,
) -> None:
    pid, _ = offline_project(env)
    with env.client.websocket_connect(f"/ws/terminal/{pid}") as ws:
        ws.send_json({"type": "auth", "key": "k", "rows": 24, "cols": 80})
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["detail"]["code"] == "machine_unavailable"


def test_should_open_pty_on_node_when_terminal_opened_on_remote_project(env: Env) -> None:
    with remote_project(env) as (pid, fake):
        with env.client.websocket_connect(f"/ws/terminal/{pid}") as ws:
            ws.send_json({"type": "auth", "key": "k", "rows": 30, "cols": 100})
            assert ws.receive_json() == {"type": "replay", "data": ""}
        opened = next(p for m, p in fake.calls if m == "pty.open")
    assert (opened["cwd"], opened["rows"], opened["cols"]) == (REMOTE_CWD, 30, 100)


# ---------------------------------------------------------------- 机器级终端(不绑项目)
@contextmanager
def live_machine(
    env: Env, *, work_dirs: list[str] | None = None
) -> Iterator[tuple[int, FakeNodeRpc]]:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR] if work_dirs is None else work_dirs):
        fake = FakeNodeRpc()
        env.service.registry.request = fake  # type: ignore[method-assign]
        yield node.node_id, fake


def test_should_open_pty_in_first_work_dir_when_machine_terminal_opened(env: Env) -> None:
    with live_machine(env) as (node_id, fake):
        with env.client.websocket_connect(f"/ws/machine-terminal/{node_id}") as ws:
            ws.send_json({"type": "auth", "key": "k", "rows": 30, "cols": 100})
            assert ws.receive_json() == {"type": "replay", "data": ""}
        opened = next(p for m, p in fake.calls if m == "pty.open")
    assert (opened["cwd"], opened["rows"], opened["cols"]) == (WORK_DIR, 30, 100)


def test_should_reject_machine_terminal_when_unauthorized(env: Env) -> None:
    with (
        live_machine(env) as (node_id, fake),
        env.client.websocket_connect(f"/ws/machine-terminal/{node_id}") as ws,
    ):
        ws.send_json({"type": "auth", "key": "wrong", "rows": 24, "cols": 80})
        assert ws.receive_json() == {"type": "error", "detail": "unauthorized"}
    assert "pty.open" not in fake.methods()


def test_should_send_machine_unavailable_when_machine_terminal_target_offline(env: Env) -> None:
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]):
        pass
    with env.client.websocket_connect(f"/ws/machine-terminal/{node.node_id}") as ws:
        ws.send_json({"type": "auth", "key": "k", "rows": 24, "cols": 80})
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert frame["detail"]["code"] == "machine_unavailable"


def test_should_refuse_machine_terminal_for_server_and_unknown_machine(env: Env) -> None:
    for target in ("server", "999"):
        with env.client.websocket_connect(f"/ws/machine-terminal/{target}") as ws:
            ws.send_json({"type": "auth", "key": "k", "rows": 24, "cols": 80})
            assert ws.receive_json() == {"type": "error", "detail": "machine not found"}


def test_should_report_no_work_dir_when_node_has_not_reported_any(env: Env) -> None:
    with (
        live_machine(env, work_dirs=[]) as (node_id, fake),
        env.client.websocket_connect(f"/ws/machine-terminal/{node_id}") as ws,
    ):
        ws.send_json({"type": "auth", "key": "k", "rows": 24, "cols": 80})
        frame = ws.receive_json()
    assert frame["type"] == "error"
    assert "work_dirs" in frame["detail"]
    assert "pty.open" not in fake.methods()


# ---------------------------------------------------------------- 入站:节点会话 -> ExecHub
def test_should_route_session_output_and_exit_to_subscriber_when_node_sends_them(
    env: Env,
) -> None:
    got: list[str] = []
    exits: list[str] = []
    node = env.enroll("n1")
    with env.live(node, work_dirs=[WORK_DIR]) as ws:
        env.service.exec_hub.subscribe_session(node.node_id, "cc-x", type("Sink", (), {
            "on_output": staticmethod(got.append),
            "on_exit": staticmethod(lambda params: exits.append(params.stderr_tail)),
        })())
        ws.send_json({"jsonrpc": "2.0", "method": "session.output",
                      "params": {"channel": "cc-x", "seq": 1, "ts": 1, "data": "line"}})
        ws.send_json({"jsonrpc": "2.0", "method": "session.exit",
                      "params": {"channel": "cc-x", "code": 0, "signal": None,
                                 "stderr_tail": "tail"}})
        # 往返一个请求,确保前两条通知已被会话循环处理
        reply = rpc(ws, "hb-1", "node.heartbeat", {
            "state": "running", "active_channels": 0, "max_concurrency": 1,
            "load": [0, 0, 0]})
        assert "result" in reply
    assert got == ["line"] and exits == ["tail"]


# ---------------------------------------------------------------- 定时任务归属项目
class _RecordingClaude:
    def __init__(self) -> None:
        self.kwargs: list[dict[str, Any]] = []

    async def run(self, prompt: str, session_id: str | None = None, **kw: Any) -> Any:
        self.kwargs.append(kw)
        return type("R", (), {"text": "ok", "session_id": None})()


async def test_should_run_scheduled_prompt_on_owner_machine_when_job_has_project(
    tmp_path: Path,
) -> None:
    store = SqliteScheduleStore(engine_for(tmp_path / "schedule.db"))
    projects = SqliteProjectStore(make_engine(f"sqlite:///{tmp_path}/p.db"),
                                  work_root=tmp_path / "work")
    remote = projects.create("u1", "r1", node_id=5, cwd=REMOTE_CWD)
    claude = _RecordingClaude()
    gated: list[int] = []
    svc = ScheduleService(store, SchedulerRunner(), claude=claude,  # type: ignore[arg-type]
                          projects=projects, machine_gate=lambda p: gated.append(p.id))
    svc.start()
    try:
        job = svc.create("j", "0 8 * * *", "早报", project_id=remote.id)
        await svc._fire(job["id"])
    finally:
        svc.shutdown()
    assert gated == [remote.id]
    assert (claude.kwargs[0]["cwd"], claude.kwargs[0]["node_id"]) == (REMOTE_CWD, 5)


async def test_should_record_failure_when_owner_machine_unavailable_at_fire(
    tmp_path: Path,
) -> None:
    store = SqliteScheduleStore(engine_for(tmp_path / "schedule.db"))
    projects = SqliteProjectStore(make_engine(f"sqlite:///{tmp_path}/p.db"),
                                  work_root=tmp_path / "work")
    remote = projects.create("u1", "r1", node_id=5, cwd=REMOTE_CWD)
    claude = _RecordingClaude()

    def gate(project: Any) -> None:
        raise MachineUnavailable("n1", "stale", "机器离线,项目只读")

    svc = ScheduleService(store, SchedulerRunner(), claude=claude,  # type: ignore[arg-type]
                          projects=projects, machine_gate=gate)
    svc.start()
    try:
        job = svc.create("j", "0 8 * * *", "早报", project_id=remote.id)
        await svc._fire(job["id"])
    finally:
        svc.shutdown()
    assert claude.kwargs == []
    assert store.runs_of(job["id"])[0].status == "failed"


class _IdleRunner:
    def is_busy(self, sid: str) -> bool:
        return False

    async def close_session(self, sid: str) -> None:
        return None


def test_should_delete_the_control_plane_copy_when_a_remote_session_is_deleted(env: Env) -> None:
    env.client.app.state.claude = _IdleRunner()  # type: ignore[attr-defined]
    with remote_project(env) as (pid, fake):
        _serve_transcript(fake)
        sid = _session_with_anchor(env, pid)
        assert env.client.get(f"/api/sessions/{sid}/history", headers=ADMIN).status_code == 200
        mirror = env.client.app.state.remote_transcripts  # type: ignore[attr-defined]
        copies = list(mirror.root.rglob(f"{CC_SID}.jsonl"))
        assert copies
        response = env.client.delete(f"/api/sessions/{sid}", headers=ADMIN)
    assert response.status_code == 200, response.text
    assert not any(path.exists() for path in copies)


def test_should_return_409_when_the_session_id_is_not_a_uuid(env: Env) -> None:
    with remote_project(env) as (pid, _):
        sessions = env.client.app.state.sessions  # type: ignore[attr-defined]
        session = sessions.ensure_current(pid, "t")
        sessions.save_cc_session(session.id, "../../escape", "t")
        response = env.client.get(f"/api/sessions/{session.id}/history", headers=ADMIN)
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "remote_unsupported"
