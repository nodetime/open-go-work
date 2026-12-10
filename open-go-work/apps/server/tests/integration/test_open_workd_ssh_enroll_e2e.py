"""一键接入端到端:真实控制面 + 进程内真 SSH 服务端 + 真实引导脚本 + 真实安装器 + 真实节点。

远端是「本机的一个临时 HOME」:SSH 服务端把命令交给本机真实 sh 执行,环境只给
HOME / PATH / OPEN_WORKD_DOCTOR_FAKE(绕过 Docker 检查,CI 常没有 Docker)。

安全守卫:安装器强制 `--supervisor process`,测试绝不能写开发机的 systemd unit 或真实 ~/.open-workd;
收尾只终止命令行里带本次临时目录的节点进程,不用宽泛的 pkill -f。
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import asyncssh
import httpx
import pytest
from test_open_workd_e2e import (  # type: ignore[import-not-found]
    ADMIN_KEY,
    CLI_TIMEOUT_SEC,
    ControlPlane,
    _wait_until,
)
from test_open_workd_e2e import (  # type: ignore[import-not-found]
    pytestmark as node_required,
)

from modules.open_workd.application.enroll_job_service import EnrollJobService
from modules.open_workd.infrastructure.bundle_store import BundleStore
from modules.open_workd.infrastructure.ssh_connector import AsyncsshConnector
from modules.open_workd.infrastructure.ssh_host_keys import HostKeyStore

REPO = Path(__file__).resolve().parents[4]
DEPLOY = REPO / "deploy"
APP = REPO / "apps" / "open-workd"
sys.path.insert(0, str(DEPLOY))
import node_bundle  # noqa: E402

# 继承既有端到端的标记:e2e + 需要 Node >= 24(没有就整体 skip,而不是失败)
pytestmark = node_required

PASSWORD = "e2e-pw"
SSH_USER = "e2e"
JOB_TIMEOUT_SEC = 90.0
ADMIN = {"X-Admin-Key": ADMIN_KEY}


def _copy_installed_modules(stage: Path) -> None:
    """离线「npm install」:把开发机已装好的 node_modules 复制进暂存区(含编译好的 node-pty)。

    协议包在开发树里是指向 packages/ 的符号链接;换成指向暂存区 vendor/protocol 的相对链接,
    与真实 npm_install 的产出同形(Node 只对 node_modules 之外的真实路径做类型剥离)。
    """
    import shutil

    shutil.copytree(APP / "node_modules", stage / "node_modules", symlinks=True)
    link = stage / "node_modules" / "@ogw" / "open-workd-protocol"
    link.unlink()
    link.symlink_to("../../vendor/protocol")


class _SshWorld:
    """进程内 SSH 服务端:把每条命令交给本机真实 sh,HOME 指向临时「远端家目录」。"""

    def __init__(self, tmp_path: Path) -> None:
        self.remote_home = tmp_path / "remote home"  # 含空格:顺带验证引号处理
        self.remote_home.mkdir()
        self.host_key = asyncssh.generate_private_key("ssh-ed25519")
        self.loop = asyncio.new_event_loop()
        self.port = 0
        self.commands: list[str] = []
        self._server: asyncssh.SSHAcceptor | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="e2e-ssh-server", daemon=True)

    def _env(self) -> dict[str, str]:
        return {
            "HOME": str(self.remote_home),
            "PATH": os.environ["PATH"],
            "SHELL": "/bin/sh",
            "OPEN_WORKD_DOCTOR_FAKE": "ready",
        }

    async def _handle(self, process: asyncssh.SSHServerProcess) -> None:
        self.commands.append(process.command or "")
        child = await asyncio.create_subprocess_exec(
            "/bin/sh",
            "-c",
            process.command or "true",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=self._env(),
        )

        async def pump_in() -> None:
            assert child.stdin is not None
            while chunk := await process.stdin.read(65536):
                child.stdin.write(chunk)
                await child.stdin.drain()
            child.stdin.close()

        async def pump_out() -> None:
            assert child.stdout is not None
            while chunk := await child.stdout.read(65536):
                process.stdout.write(chunk)

        await asyncio.gather(pump_in(), pump_out())
        process.exit(await child.wait())

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)

        class Server(asyncssh.SSHServer):
            def begin_auth(self, username: str) -> bool:
                return True

            def password_auth_supported(self) -> bool:
                return True

            def validate_password(self, username: str, password: str) -> bool:
                return username == SSH_USER and password == PASSWORD

        async def start() -> None:
            self._server = await asyncssh.create_server(
                Server,
                "127.0.0.1",
                0,
                server_host_keys=[self.host_key],
                process_factory=self._handle,
                # 二进制安全:运行包经标准输入传输,不能被当成 utf-8 文本
                encoding=None,
            )
            self.port = self._server.get_port()
            self._ready.set()

        self.loop.run_until_complete(start())
        self.loop.run_forever()

    def start(self) -> None:
        self._thread.start()
        assert self._ready.wait(10), "ssh server did not start"

    def stop(self) -> None:
        async def close() -> None:
            assert self._server is not None
            self._server.close()
            await self._server.wait_closed()

        asyncio.run_coroutine_threadsafe(close(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=10)
        self.loop.close()

    def kill_remote_nodes(self) -> None:
        """只终止命令行带本次临时家目录的进程(/proc 扫描),不用宽泛的 pkill -f。"""
        marker = str(self.remote_home).encode()
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cmdline = (entry / "cmdline").read_bytes()
            except OSError:
                continue
            if marker in cmdline and int(entry.name) != os.getpid():
                try:
                    os.kill(int(entry.name), signal.SIGTERM)
                except ProcessLookupError:
                    continue


@pytest.fixture()
def world(tmp_path: Path) -> Iterator[_SshWorld]:
    ssh = _SshWorld(tmp_path)
    ssh.start()
    try:
        yield ssh
    finally:
        ssh.kill_remote_nodes()
        ssh.stop()


@pytest.fixture(scope="module")
def bundle_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """运行包只读,整个模块构建一次(每次约 20 秒:复制 node_modules + 打包)。"""
    if not (APP / "node_modules").is_dir():
        pytest.skip("需要先在 apps/open-workd 里 npm ci(运行包要复制它的 node_modules)")
    out = tmp_path_factory.mktemp("node-bundle") / "dist"
    node_bundle.build_bundle(REPO, out, install=_copy_installed_modules)
    return out


@pytest.fixture()
def plane(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    world: _SshWorld,
    bundle_dir: Path,
) -> Iterator[ControlPlane]:
    monkeypatch.setenv("OGW_DB_PATH", str(tmp_path / "e2e.db"))
    control = ControlPlane(tmp_path)
    jobs = EnrollJobService(
        control.service,
        AsyncsshConnector(HostKeyStore(tmp_path / "known_hosts"), connect_timeout=10.0),
        BundleStore(bundle_dir),
        poll_interval=0.2,
        online_timeout=30.0,
        job_timeout=JOB_TIMEOUT_SEC,
        # 安全守卫:不写开发机的 systemd unit
        installer_extra_args=("--supervisor", "process"),
    )
    control.app.state.enroll_jobs = jobs
    control.start()
    try:
        yield control
    finally:
        control.stop()


def _body(plane: ControlPlane, world: _SshWorld, name: str = "ssh-box") -> dict[str, Any]:
    return {
        "name": name,
        "label": "remote",
        "work_dir": "~/workspace",
        "server_url": plane.base_url,
        "ssh": {
            "host": "127.0.0.1",
            "port": world.port,
            "user": SSH_USER,
            "auth": {"method": "password", "password": PASSWORD},
        },
    }


def _start_job(plane: ControlPlane, body: dict[str, Any]) -> str:
    response = httpx.post(f"{plane.base_url}/api/open-workd/enroll-jobs", json=body, headers=ADMIN)
    assert response.status_code == 200, response.text
    return str(response.json()["job_id"])


def _wait_job(plane: ControlPlane, job_id: str) -> dict[str, Any]:
    def probe() -> dict[str, Any] | None:
        data = httpx.get(
            f"{plane.base_url}/api/open-workd/enroll-jobs/{job_id}",
            headers=ADMIN,
        ).json()
        return dict(data) if data["state"] in {"done", "failed", "cancelled"} else None

    return _wait_until(probe, JOB_TIMEOUT_SEC, "enroll job to finish")


def _node_home(world: _SshWorld) -> Path:
    return world.remote_home / ".open-workd"


def test_should_enroll_remote_node_end_to_end_when_ssh_credentials_valid(
    plane: ControlPlane,
    world: _SshWorld,
) -> None:
    job = _wait_job(plane, _start_job(plane, _body(plane, world)))
    assert job["state"] == "done", json.dumps(job, ensure_ascii=False)[:2000]
    node_id = job["node_id"]
    assert isinstance(node_id, int)

    home = _node_home(world)
    versions = list((home / "versions").iterdir())
    assert len(versions) == 1 and (home / "current").resolve() == versions[0].resolve()
    assert (home / "supervisor").read_text(encoding="utf-8").strip() == "process"
    assert (world.remote_home / "workspace").is_dir()  # 工作目录由安装器创建
    assert not (home / "incoming").exists()
    assert job["assessment"] is not None

    nodes = httpx.get(f"{plane.base_url}/api/open-workd/nodes", headers=ADMIN).json()
    row = next(n for n in nodes if n["id"] == node_id)
    assert row["online"] is True and row["name"] == "ssh-box"

    record = plane.service._store.get_node(node_id)
    assert record is not None and record.ssh_target is not None
    assert (record.ssh_target.host, record.ssh_target.user) == ("127.0.0.1", SSH_USER)
    assert PASSWORD not in json.dumps(record.ssh_target.__dict__)

    dumped = json.dumps(job, ensure_ascii=False)
    assert "owt_" not in dumped, "令牌不能出现在任务日志里"
    assert PASSWORD not in dumped


def test_should_run_cli_from_extracted_bundle_when_bundle_is_built(
    plane: ControlPlane,
    world: _SshWorld,
) -> None:
    """漏带 drizzle/ 或协议包被放进 node_modules,这里启动即崩。"""
    job = _wait_job(plane, _start_job(plane, _body(plane, world)))
    assert job["state"] == "done"
    cli = _node_home(world) / "current" / "src" / "cli.ts"
    env = {**os.environ, "OPEN_WORKD_HOME": str(_node_home(world))}
    version = subprocess.run(
        ["node", str(cli), "version"],
        env=env,
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_SEC,
        check=False,
    )
    status = subprocess.run(
        ["node", str(cli), "status"],
        env=env,
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_SEC,
        check=False,
    )
    assert version.returncode == 0 and version.stdout.strip()
    assert status.returncode == 0 and "node_id:" in status.stdout, status.stderr


def test_should_fail_with_already_enrolled_when_same_machine_is_enrolled_twice(
    plane: ControlPlane,
    world: _SshWorld,
) -> None:
    first = _wait_job(plane, _start_job(plane, _body(plane, world)))
    assert first["state"] == "done"
    current_before = (_node_home(world) / "current").resolve()

    second = _wait_job(plane, _start_job(plane, _body(plane, world, name="ssh-box-2")))
    assert second["state"] == "failed"
    assert second["error"]["code"] == "already_enrolled"
    assert (_node_home(world) / "current").resolve() == current_before


def test_should_fail_with_host_key_changed_when_server_key_rotates_and_succeed_with_replace(
    plane: ControlPlane,
    world: _SshWorld,
    tmp_path: Path,
) -> None:
    HostKeyStore(tmp_path / "known_hosts").remember("127.0.0.1", world.port, "SHA256:old-machine")
    refused = _wait_job(plane, _start_job(plane, _body(plane, world)))
    assert refused["state"] == "failed" and refused["error"]["code"] == "host_key_changed"

    body = {**_body(plane, world), "replace_host_key": True}
    accepted = _wait_job(plane, _start_job(plane, body))
    assert accepted["state"] == "done", json.dumps(accepted, ensure_ascii=False)[:2000]


def test_should_never_touch_real_systemd_or_real_home_when_installing(
    plane: ControlPlane,
    world: _SshWorld,
) -> None:
    """[RF-5] 安全守卫:托管强制 process,单元文件与真实家目录都不能被碰。"""
    real_unit = Path("/etc/systemd/system/open-workd.service")
    before = real_unit.stat().st_mtime if real_unit.exists() else None
    real_home_marker = Path.home() / ".open-workd"
    real_before = (
        sorted(p.name for p in real_home_marker.iterdir()) if real_home_marker.exists() else None
    )

    job = _wait_job(plane, _start_job(plane, _body(plane, world)))
    assert job["state"] == "done"

    assert (real_unit.stat().st_mtime if real_unit.exists() else None) == before
    real_after = (
        sorted(p.name for p in real_home_marker.iterdir()) if real_home_marker.exists() else None
    )
    assert real_after == real_before
    installer = [c for c in world.commands if " install " in c]
    assert installer and all("--supervisor process" in c for c in installer)
    assert not any("systemctl" in c or "/etc/systemd" in c for c in world.commands)


def test_should_revoke_old_node_and_reinstall_under_same_name_when_reinstall_requested(
    plane: ControlPlane, world: _SshWorld,
) -> None:
    """一键「吊销并重装」:旧节点在线也能被吊销(它会收到自毁指令),
    机器上换成新身份、同名重新上线,旧的 node_id 保持已吊销。"""
    first = _wait_job(plane, _start_job(plane, _body(plane, world)))
    assert first["state"] == "done"
    old_id = first["node_id"]

    again = _wait_job(plane, _start_job(plane, {**_body(plane, world), "reinstall": True}))
    assert again["state"] == "done", json.dumps(again, ensure_ascii=False)[:2000]
    new_id = again["node_id"]
    assert new_id != old_id

    store = plane.service._store
    old = store.get_node(old_id)
    assert old is not None and old.revoked_at is not None
    nodes = httpx.get(f"{plane.base_url}/api/open-workd/nodes", headers=ADMIN).json()
    row = next(n for n in nodes if n["id"] == new_id)
    assert row["online"] is True and row["name"] == "ssh-box"
