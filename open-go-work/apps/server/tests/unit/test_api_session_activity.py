"""会话活动端点:侧栏「运行中 / 待审批」状态点的数据口,纯内存读。

running = 长驻池里在途/排队的 CC 会话;waiting = 有待决审批的 CC 会话。
两者都以 cc_session_id 为键(侧栏的会话行本来就带它,免一次库内反查)。
"""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes import router
from application.approval_service import ApprovalService
from config import Settings
from infrastructure.claude_runner import ClaudeCliRunner, _PooledSession


class _Turn:  # busy 只看 _current 是否为空
    pass


def _client():
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    runner = ClaudeCliRunner(Settings(_env_file=None))
    app.state.claude = runner
    app.state.approvals = ApprovalService()
    return TestClient(app, headers={"x-admin-key": "k"}), runner, app.state.approvals


def test_should_report_empty_activity_when_nothing_is_running() -> None:
    client, _, _ = _client()
    assert client.get("/api/session-activity").json() == {"running": [], "waiting": []}


def test_should_list_only_busy_pooled_sessions_as_running() -> None:
    client, runner, _ = _client()
    busy = _PooledSession("cc-busy", ("fp",), None)
    busy._current = _Turn()  # type: ignore[assignment]
    runner._pool["cc-busy"] = busy
    runner._pool["cc-idle"] = _PooledSession("cc-idle", ("fp",), None)
    closed = _PooledSession("cc-closed", ("fp",), None)
    closed._current = _Turn()  # type: ignore[assignment]
    closed.closed = True
    runner._pool["cc-closed"] = closed
    assert client.get("/api/session-activity").json()["running"] == ["cc-busy"]


def test_should_list_sessions_with_pending_approvals_as_waiting() -> None:
    client, _, approvals = _client()
    pending = approvals.create("Bash", {"command": "ls"}, session_id="cc-wait")
    decided = approvals.create("Bash", {"command": "pwd"}, session_id="cc-done")
    approvals.decide(decided, "allow")
    approvals.create("Bash", {"command": "x"}, session_id="")  # 无归属:不挂任何会话
    assert pending
    assert client.get("/api/session-activity").json()["waiting"] == ["cc-wait"]


def test_should_require_admin_key_for_activity() -> None:
    client, _, _ = _client()
    assert client.get("/api/session-activity", headers={"x-admin-key": "bad"}).status_code == 401
