"""一键接入任务编排:假的 SSH 连接器按阶段返回预置输出与退出码,不碰网络。"""

from __future__ import annotations

import asyncio
import hashlib
import json
import tarfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import pytest

from modules.open_workd.application.enroll_job_service import EnrollJobService
from modules.open_workd.domain.enroll_job import (
    BundleMissing,
    EnrollJobSpec,
    JobState,
    JobView,
    TooManyJobs,
)
from modules.open_workd.domain.node import AssessmentRecord, NodeNameTaken, SshTargetInfo
from modules.open_workd.domain.protocol import EnrollTokenResponse
from modules.open_workd.domain.ssh import (
    HostKeyChanged,
    SshAuthFailed,
    SshConnectionLost,
    SshCredential,
    SshTarget,
    SshUnreachable,
)
from modules.open_workd.infrastructure.bundle_store import BundleStore

TOKEN = "owt_secret-token-value"
NODE_BIN = "/opt/node/bin/node"
BUNDLE_DIR = "/home/u/.open-workd/versions/0.1.0-abc1234"


# --- 假的 SSH ---


@dataclass
class Stage:
    lines: list[str] = field(default_factory=list)
    code: int = 0
    raises: Exception | None = None  # 打印完 lines 之后抛出,模拟中途断线


def _happy() -> dict[str, Stage]:
    return {
        "check": Stage(["OGW-STEP preflight 检查系统", "系统: Linux x86_64 glibc=2.39"]),
        "upload": Stage(),
        "prepare": Stage(
            [
                "OGW-STEP node 查找 Node",
                f"OGW-NODE path={NODE_BIN} version=24.9.0 source=path",
                "OGW-STEP bundle 解压",
                f"OGW-BUNDLE dir={BUNDLE_DIR}",
            ]
        ),
        "install": Stage(
            [
                "OGW-STEP doctor 环境检查",
                "OGW-STEP enroll 已注册为 box-1",
                "OGW-ENROLLED node_id=7",
                "OGW-STEP supervise 安装常驻托管",
                "OGW-STEP done 完成",
            ]
        ),
    }


class FakeSession:
    def __init__(
        self,
        stages: dict[str, Stage],
        calls: list[tuple[str, bytes | None]],
        events: list[str] | None = None,
    ) -> None:
        self._stages, self._calls, self._events = stages, calls, events
        self.closed = False

    async def run(
        self, command: str, *, stdin: bytes | None, on_line: Callable[[str], None]
    ) -> int:
        self._calls.append((command, stdin))
        if command.startswith("sh -s -- check"):
            key = "check"
        elif command.startswith("mkdir -p"):
            key = "upload"
        elif command.startswith("sh -s -- prepare"):
            key = "prepare"
        else:
            key = "install"
            if self._events is not None:
                self._events.append("install")
        stage = self._stages[key]
        for line in stage.lines:
            on_line(line)
            await asyncio.sleep(0)
        if stage.raises is not None:
            raise stage.raises
        return stage.code

    async def close(self) -> None:
        self.closed = True


class FakeConnector:
    def __init__(self) -> None:
        self.stages = _happy()
        self.calls: list[tuple[str, bytes | None]] = []
        self.connect_error: Exception | None = None
        self.sessions: list[FakeSession] = []
        self.replace_flags: list[bool] = []
        self.hang_on: str | None = None
        self.events: list[str] | None = None

    async def connect(
        self, target: SshTarget, credential: SshCredential, *, replace_host_key: bool
    ) -> FakeSession:
        self.replace_flags.append(replace_host_key)
        if self.connect_error is not None:
            raise self.connect_error
        session = FakeSession(self.stages, self.calls, self.events)
        self.sessions.append(session)
        return session


# --- 假的 open-workd 服务 ---


class FakeHost:
    def __init__(self) -> None:
        self.names: set[str] = set()
        self.replaceable: set[str] = set()  # 同名、SSH 目标一致(不论在线)的节点
        self.revoked: list[str] = []
        self.events: list[str] = []
        self.old_node_ids: list[int] = []  # 同一 SSH 目标上已吊销的旧节点
        self.resumable: set[str] = set()  # 同名、离线、来自同一 SSH 目标的节点
        self.saved: dict[int, SshTargetInfo] = {}
        self.online_after_polls = 2
        self.polls = 0
        self.resume_queries: list[tuple[str, str, int, str]] = []
        self.assess_error: Exception | None = None
        self.assessed: list[int] = []
        self.record: AssessmentRecord | None = AssessmentRecord(
            checked_at=datetime(2026, 12, 11, tzinfo=UTC),
            verdict="ready",
            items_json=json.dumps([{"id": "os", "level": "hard", "ok": True, "detail": "x"}]),
        )

    def issue_enroll_token(self, name: str) -> EnrollTokenResponse:
        return EnrollTokenResponse(token=TOKEN, expires_at=datetime(2026, 12, 11, tzinfo=UTC))

    def has_node_named(self, name: str) -> bool:
        return name in self.names

    def can_resume(self, name: str, host: str, port: int, user: str) -> bool:
        self.resume_queries.append((name, host, port, user))
        return name in self.resumable

    def can_replace(self, name: str, host: str, port: int, user: str) -> bool:
        return name in self.replaceable

    async def revoke_for_reinstall(self, name: str) -> None:
        self.events.append("revoke")
        self.revoked.append(name)

    def revoked_node_ids_at(self, host: str, port: int, user: str) -> list[int]:
        return list(self.old_node_ids)

    def record_ssh_target(self, node_id: int, target: SshTargetInfo) -> None:
        self.saved[node_id] = target

    def node_online(self, node_id: int) -> bool:
        self.polls += 1
        return self.polls > self.online_after_polls

    async def assess_node(self, node_id: int) -> object:
        self.assessed.append(node_id)
        if self.assess_error is not None:
            raise self.assess_error
        return object()

    def latest_assessment(self, node_id: int) -> AssessmentRecord | None:
        return self.record


# --- 夹具 ---


def _make_dist(directory: Path) -> Path:
    directory.mkdir(parents=True)
    tarball = directory / "open-workd-node.tar.gz"
    with tarfile.open(tarball, "w:gz") as archive:
        archive.add(directory, arcname="open-workd", recursive=False)
    (directory / "bootstrap.sh").write_text('main() { :; }\nmain "$@"\n', encoding="utf-8")
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "version": "0.1.0",
                "commit": "abc1234",
                "built_at": "2026-12-11T00:00:00+00:00",
                "platform": "linux-x64",
                "glibc": "2.39",
                "file": tarball.name,
                "sha256": hashlib.sha256(tarball.read_bytes()).hexdigest(),
                "size": tarball.stat().st_size,
                "source_digest": "d" * 64,
            }
        ),
        encoding="utf-8",
    )
    return directory


@dataclass
class Rig:
    service: EnrollJobService
    host: FakeHost
    connector: FakeConnector
    dist: Path

    async def run_job(self, spec: EnrollJobSpec | None = None) -> JobView:
        job_id = self.service.start(spec or _spec())
        return await self.wait(job_id)

    async def wait(self, job_id: str) -> JobView:
        for _ in range(500):
            view = self.service.get(job_id)
            assert view is not None
            if view.state in {JobState.DONE, JobState.FAILED, JobState.CANCELLED}:
                return view
            await asyncio.sleep(0.01)
        raise AssertionError(f"job did not finish: {self.service.get(job_id)}")


def _spec(name: str = "box-1", work_dir: str = "~/workspace") -> EnrollJobSpec:
    return EnrollJobSpec(
        name=name,
        label="remote",
        target=SshTarget("203.0.113.9", 22, "root"),
        credential=SshCredential(password="pw"),
        work_dir=work_dir,
        server_url="https://ogw.example.com",
    )


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    host, connector, dist = FakeHost(), FakeConnector(), _make_dist(tmp_path / "dist")
    service = EnrollJobService(
        host,
        connector,
        BundleStore(dist),
        poll_interval=0.01,
        online_timeout=0.4,
        job_timeout=5.0,
    )
    return Rig(service, host, connector, dist)


def _error_code(view: JobView) -> str | None:
    return view.error.code if view.error else None


# --- 成功路径 ---


async def test_should_complete_job_and_save_ssh_target_when_all_stages_succeed(rig: Rig) -> None:
    view = await rig.run_job()
    assert view.state is JobState.DONE
    assert view.node_id == 7
    assert view.assessment is not None and view.assessment["verdict"] == "ready"
    assert rig.host.assessed == [7]
    saved = rig.host.saved[7]
    assert (saved.host, saved.port, saved.user, saved.auth) == (
        "203.0.113.9",
        22,
        "root",
        "password",
    )
    assert "pw" not in json.dumps(saved.__dict__)
    assert rig.connector.sessions[0].closed


async def test_should_run_four_stages_in_order_and_feed_token_only_via_stdin(rig: Rig) -> None:
    await rig.run_job()
    commands = [command for command, _stdin in rig.connector.calls]
    assert [c.split(" ")[0] + " " + c.split(" ")[1] for c in commands[:2]] == ["sh -s", "mkdir -p"]
    assert commands[2].startswith("sh -s -- prepare 0.1.0-abc1234 ")
    install_command, install_stdin = rig.connector.calls[3]
    assert install_command.startswith(f"{NODE_BIN} {BUNDLE_DIR}/src/cli.ts install ")
    assert "--work-dir '~/workspace'" in install_command  # shlex.quote 之后 shell 不会展开 ~
    assert install_stdin == f"{TOKEN}\n".encode()
    assert all(TOKEN not in command for command in commands)  # 令牌不进命令行


async def test_should_expose_current_step_from_ogw_step_lines(rig: Rig) -> None:
    view = await rig.run_job()
    assert view.step == "done"


async def test_should_forward_extra_installer_args(tmp_path: Path) -> None:
    host, connector = FakeHost(), FakeConnector()
    service = EnrollJobService(
        host,
        connector,
        BundleStore(_make_dist(tmp_path / "dist")),
        poll_interval=0.01,
        installer_extra_args=("--supervisor", "process"),
    )
    job_id = service.start(_spec())
    for _ in range(300):
        view = service.get(job_id)
        if view and view.state is JobState.DONE:
            break
        await asyncio.sleep(0.01)
    assert connector.calls[3][0].endswith("--supervisor process")


# --- 阶段失败的错误码映射 ---


async def test_should_fail_with_unsupported_platform_when_check_exits_4(rig: Rig) -> None:
    rig.connector.stages["check"] = Stage(["系统: Darwin arm64"], code=4)
    view = await rig.run_job()
    assert view.state is JobState.FAILED and _error_code(view) == "unsupported_platform"
    assert len(rig.connector.calls) == 1  # 自检不过就不上传运行包


async def test_should_fail_with_install_failed_when_check_passes_without_preflight_marker(
    rig: Rig,
) -> None:
    """脚本被截断恰好少了最后一行时会静默退出 0:没有 preflight 标记不能当通过。"""
    rig.connector.stages["check"] = Stage([])
    view = await rig.run_job()
    assert _error_code(view) == "install_failed"


async def test_should_fail_with_node_unavailable_when_prepare_exits_6(rig: Rig) -> None:
    rig.connector.stages["prepare"] = Stage(
        ["OGW-STEP node 查找 Node", "无法访问 nodejs.org"], code=6
    )
    view = await rig.run_job()
    assert _error_code(view) == "node_unavailable"


async def test_should_fail_with_install_failed_when_prepare_passes_without_markers(
    rig: Rig,
) -> None:
    rig.connector.stages["prepare"] = Stage(["OGW-STEP node 查找 Node"])
    assert _error_code(await rig.run_job()) == "install_failed"


async def test_should_fail_with_env_blocked_and_expose_assessment_when_installer_exits_2(
    rig: Rig,
) -> None:
    assessment = {
        "verdict": "blocked",
        "checked_at": "2026-12-11T00:00:00+00:00",
        "items": [
            {
                "id": "docker",
                "level": "hard",
                "ok": False,
                "detail": "未安装",
                "fix": "安装 Docker",
            },
        ],
    }
    rig.connector.stages["install"] = Stage(
        ["OGW-STEP doctor 环境检查", "OGW-ASSESSMENT " + json.dumps(assessment)],
        code=2,
    )
    view = await rig.run_job()
    assert _error_code(view) == "env_blocked"
    assert view.assessment == assessment
    assert view.node_id is None and not rig.host.saved


async def test_should_fail_with_already_enrolled_when_installer_exits_3(rig: Rig) -> None:
    rig.connector.stages["install"] = Stage(
        ["OGW-ERROR already enrolled name=old node_id=3"], code=3
    )
    view = await rig.run_job()
    assert _error_code(view) == "already_enrolled"
    assert view.error is not None and "name=old" in view.error.message


async def test_should_fail_with_enroll_failed_and_reason_when_installer_exits_5(rig: Rig) -> None:
    rig.connector.stages["install"] = Stage(
        ["OGW-ERROR token invalid, already used or expired"], code=5
    )
    view = await rig.run_job()
    assert _error_code(view) == "enroll_failed"
    assert view.error is not None and "token invalid" in view.error.message


async def test_should_fail_with_install_failed_when_installer_exits_other_code(rig: Rig) -> None:
    rig.connector.stages["install"] = Stage(["OGW-ERROR unit refused"], code=1)
    view = await rig.run_job()
    assert _error_code(view) == "install_failed"
    assert view.error is not None and "unit refused" in view.error.message


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (SshUnreachable("refused"), "ssh_unreachable"),
        (SshAuthFailed("denied"), "ssh_auth_failed"),
        (HostKeyChanged("SHA256:new"), "host_key_changed"),
    ],
)
async def test_should_map_ssh_exceptions_to_error_codes(
    rig: Rig, error: Exception, code: str
) -> None:
    rig.connector.connect_error = error
    view = await rig.run_job()
    assert view.state is JobState.FAILED and _error_code(view) == code


async def test_should_pass_replace_host_key_flag_to_connector(rig: Rig) -> None:
    spec = _spec()
    await rig.run_job(EnrollJobSpec(**{**spec.__dict__, "replace_host_key": True}))
    assert rig.connector.replace_flags == [True]


async def test_should_fail_with_install_failed_when_connection_lost_before_enrolled(
    rig: Rig,
) -> None:
    rig.connector.stages["install"] = Stage(
        ["OGW-STEP doctor 环境检查"], raises=SshConnectionLost("reset")
    )
    view = await rig.run_job()
    assert _error_code(view) == "install_failed" and not rig.host.saved


async def test_should_continue_to_waiting_online_when_connection_lost_after_enrolled_line(
    rig: Rig,
) -> None:
    """[RF-2] 注册已成功、SSH 此后才断:不能报失败让用户重复注册,应继续等节点上线。"""
    rig.connector.stages["install"] = Stage(
        ["OGW-STEP enroll 已注册", "OGW-ENROLLED node_id=7"],
        raises=SshConnectionLost("reset"),
    )
    view = await rig.run_job()
    assert view.state is JobState.DONE and view.node_id == 7
    assert 7 in rig.host.saved


async def test_should_fail_with_online_timeout_when_node_never_connects(rig: Rig) -> None:
    rig.host.online_after_polls = 10**9
    view = await rig.run_job()
    assert _error_code(view) == "online_timeout"
    assert view.node_id == 7 and 7 in rig.host.saved  # 节点已装好,只是没连上


async def test_should_use_latest_assessment_when_reassess_fails(rig: Rig) -> None:
    rig.host.assess_error = RuntimeError("node dropped")
    view = await rig.run_job()
    assert view.state is JobState.DONE
    assert view.assessment is not None and view.assessment["verdict"] == "ready"


# --- 令牌、日志 ---


async def test_should_redact_token_in_log_when_remote_echoes_it(rig: Rig) -> None:
    """[RF-4]"""
    rig.connector.stages["install"] = Stage(
        [f"debug: got token {TOKEN} from stdin", "OGW-ERROR rejected " + TOKEN],
        code=5,
    )
    view = await rig.run_job()
    dumped = json.dumps([line.text for line in view.log]) + (
        view.error.message if view.error else ""
    )
    assert TOKEN not in dumped and "***" in dumped


async def test_should_keep_only_last_300_log_lines(rig: Rig) -> None:
    rig.connector.stages["check"] = Stage(
        [f"line {n}" for n in range(450)] + ["OGW-STEP preflight x"]
    )
    view = await rig.run_job()
    assert len(view.log) == 300
    assert [line.seq for line in view.log] == sorted(line.seq for line in view.log)
    assert view.log[0].seq > 1  # 旧的被挤掉了,序号不重排


# --- 并发、取消、清理 ---


async def test_should_raise_name_taken_when_node_with_same_name_exists(rig: Rig) -> None:
    """[RF-5]"""
    rig.host.names.add("box-1")
    with pytest.raises(NodeNameTaken):
        rig.service.start(_spec())


async def test_should_reject_second_concurrent_job_with_same_name(rig: Rig) -> None:
    """[RF-5]"""
    rig.host.online_after_polls = 10**9
    first = rig.service.start(_spec())
    with pytest.raises(NodeNameTaken):
        rig.service.start(_spec())
    rig.service.cancel(first)
    await rig.wait(first)


async def test_should_raise_too_many_jobs_when_limit_reached(tmp_path: Path) -> None:
    host, connector = FakeHost(), FakeConnector()
    host.online_after_polls = 10**9
    service = EnrollJobService(
        host,
        connector,
        BundleStore(_make_dist(tmp_path / "dist")),
        poll_interval=0.01,
        online_timeout=30,
        max_concurrent=2,
    )
    ids = [service.start(_spec(f"box-{n}")) for n in range(2)]
    with pytest.raises(TooManyJobs):
        service.start(_spec("box-9"))
    for job_id in ids:
        service.cancel(job_id)


async def test_should_cancel_running_job_and_close_session(rig: Rig) -> None:
    rig.host.online_after_polls = 10**9
    job_id = rig.service.start(_spec())
    for _ in range(200):
        view = rig.service.get(job_id)
        if view and view.state is JobState.WAITING_ONLINE:
            break
        await asyncio.sleep(0.01)
    assert rig.service.cancel(job_id) is True
    view = await rig.wait(job_id)
    assert view.state is JobState.CANCELLED
    assert rig.connector.sessions[0].closed
    assert rig.service.cancel(job_id) is False  # 已是终态


async def test_should_purge_terminal_jobs_after_ttl(tmp_path: Path) -> None:
    now = [1000.0]
    host, connector = FakeHost(), FakeConnector()
    service = EnrollJobService(
        host,
        connector,
        BundleStore(_make_dist(tmp_path / "dist")),
        poll_interval=0.01,
        clock=lambda: now[0],
        terminal_ttl=1800.0,
    )
    job_id = service.start(_spec())
    for _ in range(300):
        view = service.get(job_id)
        if view and view.state is JobState.DONE:
            break
        await asyncio.sleep(0.01)
    assert service.get(job_id) is not None
    now[0] += 1801
    assert service.get(job_id) is None


async def test_should_raise_bundle_missing_when_dist_has_no_manifest(tmp_path: Path) -> None:
    service = EnrollJobService(FakeHost(), FakeConnector(), BundleStore(tmp_path / "empty"))
    with pytest.raises(BundleMissing):
        service.start(_spec())


async def test_should_fail_job_when_overall_timeout_exceeded(tmp_path: Path) -> None:
    host, connector = FakeHost(), FakeConnector()
    host.online_after_polls = 10**9
    service = EnrollJobService(
        host,
        connector,
        BundleStore(_make_dist(tmp_path / "dist")),
        poll_interval=0.01,
        online_timeout=60,
        job_timeout=0.2,
    )
    job_id = service.start(_spec())
    for _ in range(300):
        view = service.get(job_id)
        if view and view.state is JobState.FAILED:
            break
        await asyncio.sleep(0.01)
    assert view is not None and view.error is not None and view.error.code == "install_failed"


async def test_should_allow_same_name_job_when_existing_node_is_resumable(rig: Rig) -> None:
    """注册成功但托管/上线失败的机器,用户点「重新检查并接入」时同名节点已存在:
    只要它离线且来自同一 SSH 目标,就应当放行去续装,而不是 409 把人堵死。"""
    rig.host.names.add("box-1")
    rig.host.resumable.add("box-1")
    view = await rig.run_job()
    assert view.state is JobState.DONE
    assert rig.host.resume_queries == [("box-1", "203.0.113.9", 22, "root")]


async def test_should_still_raise_name_taken_when_existing_node_is_not_resumable(rig: Rig) -> None:
    rig.host.names.add("box-1")  # 同名,但不是这个 SSH 目标装出来的
    with pytest.raises(NodeNameTaken):
        rig.service.start(_spec())
    assert rig.host.resume_queries  # 确实问过「能不能续装」


def _reinstall_spec() -> EnrollJobSpec:
    base = _spec()
    return EnrollJobSpec(**{**base.__dict__, "reinstall": True})


async def test_should_revoke_existing_node_after_ssh_checks_and_before_installer(rig: Rig) -> None:
    """吊销是破坏性的:必须等 SSH 连上、自检和解压都过了、马上要装的时候才做,
    否则连不上机器时用户白白丢了一个好节点。"""
    events: list[str] = []
    rig.host.events = events
    rig.connector.events = events
    rig.host.names.add("box-1")
    rig.host.replaceable.add("box-1")
    view = await rig.run_job(_reinstall_spec())
    assert view.state is JobState.DONE
    assert rig.host.revoked == ["box-1"]
    assert events == ["revoke", "install"]
    assert rig.connector.calls[3][0].endswith("--reinstall")


async def test_should_not_revoke_when_ssh_fails_before_installer(rig: Rig) -> None:
    rig.host.names.add("box-1")
    rig.host.replaceable.add("box-1")
    rig.connector.connect_error = SshUnreachable("refused")
    view = await rig.run_job(_reinstall_spec())
    assert view.state is JobState.FAILED and rig.host.revoked == []


async def test_should_not_revoke_when_prepare_stage_fails(rig: Rig) -> None:
    rig.host.names.add("box-1")
    rig.host.replaceable.add("box-1")
    rig.connector.stages["prepare"] = Stage(["boom"], code=6)
    view = await rig.run_job(_reinstall_spec())
    assert view.state is JobState.FAILED and rig.host.revoked == []


async def test_should_reject_reinstall_when_existing_node_has_other_ssh_target(rig: Rig) -> None:
    """同名节点不是这个 SSH 目标装出来的:持有 SSH 凭据不等于有权吊销别的机器的节点。"""
    rig.host.names.add("box-1")
    with pytest.raises(NodeNameTaken):
        rig.service.start(_reinstall_spec())


async def test_should_install_fresh_when_reinstall_requested_but_no_node_exists(rig: Rig) -> None:
    view = await rig.run_job(_reinstall_spec())
    assert view.state is JobState.DONE and rig.host.revoked == []
    assert rig.connector.calls[3][0].endswith("--reinstall")  # 清远端旧身份仍然需要


async def test_should_not_pass_reinstall_flag_when_not_requested(rig: Rig) -> None:
    await rig.run_job()
    assert "--reinstall" not in rig.connector.calls[3][0]


async def test_should_move_projects_from_revoked_nodes_to_new_node_after_reinstall(
    tmp_path: Path,
) -> None:
    moved: list[tuple[int, int]] = []
    host, connector = FakeHost(), FakeConnector()
    host.old_node_ids = [3, 5]
    service = EnrollJobService(
        host,
        connector,
        BundleStore(_make_dist(tmp_path / "dist")),
        poll_interval=0.01,
        node_replaced=lambda old, new: moved.append((old, new)),
    )
    job_id = service.start(_reinstall_spec())
    for _ in range(300):
        view = service.get(job_id)
        if view and view.state is JobState.DONE:
            break
        await asyncio.sleep(0.01)
    assert moved == [(3, 7), (5, 7)]


async def test_should_not_move_projects_when_not_reinstall(tmp_path: Path) -> None:
    moved: list[tuple[int, int]] = []
    host, connector = FakeHost(), FakeConnector()
    host.old_node_ids = [3]
    service = EnrollJobService(
        host,
        connector,
        BundleStore(_make_dist(tmp_path / "dist")),
        poll_interval=0.01,
        node_replaced=lambda old, new: moved.append((old, new)),
    )
    job_id = service.start(_spec())
    for _ in range(300):
        view = service.get(job_id)
        if view and view.state is JobState.DONE:
            break
        await asyncio.sleep(0.01)
    assert moved == []
