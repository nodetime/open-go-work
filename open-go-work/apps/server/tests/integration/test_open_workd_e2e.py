"""open-workd 端到端验收:真实 FastAPI 控制面(uvicorn,随机端口,临时 SQLite)
+ 真实 open-workd 节点进程。

节点用 OPEN_WORKD_DOCTOR_FAKE=ready 绕过 doctor(CI 无 Docker 时真实评估会 blocked);
控制面须显式开启 open_workd_allow_doctor_fake 才接受,这是该开关的唯一合法使用场景。
节点进程退出(stale)后再启动一次并再次 assess + stream.resume:回执跨进程持久,
请求 id 必须全局唯一,重启后的命令才会真正执行而不是命中旧回执。
重连时控制面按进程级游标(而非 0)发起重放,确认继续推进到新的最大 seq。
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from alembic import command
from alembic.config import Config
from fastapi import FastAPI

from config import MIN_OPEN_WORKD_STALE_AFTER_SEC, Settings
from infrastructure.db import make_engine
from modules.open_workd import OpenWorkdService, SqliteOpenWorkdStore, open_workd_router
from modules.open_workd.application.node_session import SessionConfig

SERVER_ROOT = Path(__file__).resolve().parents[2]
OPEN_WORKD_ROOT = SERVER_ROOT.parent / "open-workd"
CLI = OPEN_WORKD_ROOT / "src" / "cli.ts"
MIN_NODE_MAJOR = 24
ADMIN_KEY = "e2e-admin-key"
NODE_NAME = "e2e-node"
CHANNEL = "e2e-channel"
SEED_LINES = 3
MORE_LINES = 4
# 配置下限(2 x 心跳间隔);断线后 stale 由注册表注销即时触发,不依赖心跳超时,故无需调小
STALE_AFTER_SEC = MIN_OPEN_WORKD_STALE_AFTER_SEC
ONLINE_TIMEOUT_SEC = 15.0
ACK_TIMEOUT_SEC = 10.0
STALE_TIMEOUT_SEC = 15.0
POLL_INTERVAL_SEC = 0.2
RPC_TIMEOUT_SEC = 10.0
CLI_TIMEOUT_SEC = 60

# 用一次性 Node 进程写种子流记录:避免给 CLI 增加仅测试可用的隐藏命令
SEED_SCRIPT = """
const base = new URL(process.env.OPEN_WORKD_SRC_URL);
const { resolveHome, ensureLayout } = await import(new URL("paths.ts", base));
const { openDatabase } = await import(new URL("store/db.ts", base));
const { StreamLog } = await import(new URL("streams/stream-log.ts", base));
const layout = resolveHome(process.env);
ensureLayout(layout);
const db = openDatabase(layout.dbFile);
const streams = new StreamLog(db, layout.streamsDir);
streams.recover();
const count = Number(process.env.SEED_COUNT);
for (let n = 1; n <= count; n += 1) {
  streams.append(process.env.SEED_CHANNEL, `line-${n}`);
}
streams.close();
db.close();
"""


def _node_major() -> int | None:
    node = shutil.which("node")
    if node is None:
        return None
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=True).stdout
    match = re.match(r"v(\d+)\.", version.strip())
    return int(match.group(1)) if match else None


_MAJOR = _node_major()
pytestmark = [
    pytest.mark.e2e,
    pytest.mark.skipif(
        _MAJOR is None or _MAJOR < MIN_NODE_MAJOR,
        reason=f"需要 Node >= {MIN_NODE_MAJOR}(当前: {_MAJOR})",
    ),
]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_until[T](probe: Callable[[], T | None], timeout: float, what: str) -> T:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = probe()
        if value is not None:
            return value
        time.sleep(POLL_INTERVAL_SEC)
    raise AssertionError(f"timed out after {timeout}s waiting for {what}")


class ControlPlane:
    """后台线程里的 uvicorn;自己持有事件循环,便于测试向其投递协程。"""

    def __init__(self, tmp_path: Path) -> None:
        self.engine = engine = make_engine(f"sqlite:///{tmp_path}/e2e.db")
        store = SqliteOpenWorkdStore(engine)  # 建表
        # 与应用启动同口径:库由 Store 建全量表后 stamp 到 head
        cfg = Config(str(SERVER_ROOT / "alembic.ini"))
        cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
        command.stamp(cfg, "head")
        settings = Settings(
            _env_file=None,
            admin_key=ADMIN_KEY,
            open_workd_stale_after_sec=STALE_AFTER_SEC,
            open_workd_allow_doctor_fake=True,
        )
        self.service = OpenWorkdService(
            store,
            stale_after_sec=settings.open_workd_stale_after_sec,
            allow_doctor_fake=settings.open_workd_allow_doctor_fake,
            # 本夹具会关停真实节点;缩短失联宽限以验证 wait() 收尾,无需等生产的 90 秒。
            session_config=SessionConfig(session_lost_grace=2.0),
        )
        self.app = app = FastAPI()
        app.include_router(open_workd_router)
        app.state.settings = settings
        app.state.open_workd = self.service
        self.port = _free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._server = uvicorn.Server(
            uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="warning")
        )
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run, name="open-workd-e2e-server", daemon=True)

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._server.serve())

    def start(self) -> None:
        self._thread.start()
        _wait_until(lambda: True if self._server.started else None, 10.0, "uvicorn start")

    def stop(self) -> None:
        self._server.should_exit = True
        self._thread.join(timeout=15)
        self.loop.close()
        assert not self._thread.is_alive(), "uvicorn thread leaked"

    def call(self, method_name: str, node_id: int, params: dict[str, Any]) -> Any:
        future = asyncio.run_coroutine_threadsafe(
            self.service.registry.request(node_id, method_name, params, RPC_TIMEOUT_SEC),
            self.loop,
        )
        return future.result(timeout=RPC_TIMEOUT_SEC + 5)


@pytest.fixture()
def control_plane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ControlPlane]:
    monkeypatch.setenv("OGW_DB_PATH", str(tmp_path / "e2e.db"))
    plane = ControlPlane(tmp_path)
    plane.start()
    try:
        yield plane
    finally:
        plane.stop()


def _node_env(home: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["OPEN_WORKD_HOME"] = str(home)
    env["OPEN_WORKD_DOCTOR_FAKE"] = "ready"
    return env


def _cli(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["node", str(CLI), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=CLI_TIMEOUT_SEC,
        check=False,
    )


def _seed(env: dict[str, str], count: int) -> None:
    seed_env = {
        **env,
        "OPEN_WORKD_SRC_URL": (OPEN_WORKD_ROOT / "src").as_uri() + "/",
        "SEED_CHANNEL": CHANNEL,
        "SEED_COUNT": str(count),
    }
    seeded = subprocess.run(
        ["node", "--input-type=module", "-e", SEED_SCRIPT],
        env=seed_env, capture_output=True, text=True, timeout=CLI_TIMEOUT_SEC, check=False,
    )
    assert seeded.returncode == 0, seeded.stderr


def _record_resumes(plane: ControlPlane) -> list[dict[str, Any]]:
    """包一层注册表 request,记录控制面自己发起的 stream.resume 参数。"""
    calls: list[dict[str, Any]] = []
    original = plane.service.registry.request

    async def recording(node_id: int, method: str, params: dict[str, Any], timeout: float) -> Any:
        if method == "stream.resume":
            calls.append(dict(params))
        return await original(node_id, method, params, timeout)

    plane.service.registry.request = recording  # type: ignore[method-assign]
    return calls


def _wait_acked(env: dict[str, str], target: int) -> int:
    # 控制面周期 flusher 约 1 秒确认一次;节点侧游标是控制面确认到位的唯一外部证据
    return _wait_until(
        lambda: (seq if (seq := _acked_seq(env)) == target else None),
        ACK_TIMEOUT_SEC, f"node acked_seq == {target}",
    )


def _acked_seq(env: dict[str, str]) -> int | None:
    status = _cli(env, "status")
    match = re.search(rf"{CHANNEL}: max_seq=\d+ acked_seq=(\d+)", status.stdout)
    return int(match.group(1)) if match else None


def _nodes(plane: ControlPlane) -> list[dict[str, Any]]:
    response = httpx.get(
        f"{plane.base_url}/api/open-workd/nodes", headers={"X-Admin-Key": ADMIN_KEY}, timeout=5
    )
    assert response.status_code == 200, response.text
    return list(response.json())


@contextmanager
def _node_process(env: dict[str, str]) -> Iterator[subprocess.Popen[str]]:
    node = subprocess.Popen(
        ["node", str(CLI), "run"], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield node
    finally:
        node.terminate()
        try:
            node.wait(timeout=15)
        except subprocess.TimeoutExpired:
            node.kill()
            node.wait(timeout=5)
        for pipe in (node.stdout, node.stderr):
            if pipe is not None:
                pipe.close()


def _wait_running(plane: ControlPlane, node_id: int) -> None:
    def running() -> dict[str, Any] | None:
        for item in _nodes(plane):
            if item["id"] == node_id and item["online"] and item["state"] == "running":
                return item
        return None

    _wait_until(running, ONLINE_TIMEOUT_SEC, "node online and running")


def _wait_stale(plane: ControlPlane, node_id: int) -> None:
    def stale() -> dict[str, Any] | None:
        for item in _nodes(plane):
            if item["id"] == node_id and item["state"] == "stale" and not item["online"]:
                return item
        return None

    _wait_until(stale, STALE_TIMEOUT_SEC, "node stale after process exit")


def _assess(plane: ControlPlane, node_id: int) -> dict[str, Any]:
    response = httpx.post(
        f"{plane.base_url}/api/open-workd/nodes/{node_id}/assess",
        headers={"X-Admin-Key": ADMIN_KEY}, timeout=30,
    )
    assert response.status_code == 200, response.text
    return dict(response.json())


def test_should_enroll_stream_assess_and_go_stale_when_real_node_runs_against_real_server(
    control_plane: ControlPlane, tmp_path: Path
) -> None:
    home = tmp_path / "node-home"
    env = _node_env(home)
    admin = {"X-Admin-Key": ADMIN_KEY}

    token = httpx.post(
        f"{control_plane.base_url}/api/open-workd/enroll-tokens",
        json={"name": NODE_NAME},
        headers=admin,
        timeout=5,
    ).json()["token"]
    assert token.startswith("owt_")
    enrolled = _cli(
        env, "enroll", "--server", control_plane.base_url, "--token", token,
        "--name", NODE_NAME, "--work-dir", str(tmp_path),
    )
    assert enrolled.returncode == 0, enrolled.stderr
    node_id = int(re.search(r"node_id=(\d+)", enrolled.stdout).group(1))  # type: ignore[union-attr]

    _seed(env, SEED_LINES)
    resumes = _record_resumes(control_plane)

    with _node_process(env):
        _wait_running(control_plane, node_id)

        resumed = control_plane.call(
            "stream.resume", node_id, {"channel": CHANNEL, "after_seq": 0}
        )
        assert resumed == {"replayed": SEED_LINES}
        assert _wait_acked(env, SEED_LINES) == SEED_LINES
        # 本进程首次见到该通道:hello 后控制面自己从 0 发起重放
        assert {"channel": CHANNEL, "after_seq": 0} in resumes

        assessed = _assess(control_plane, node_id)
        assert assessed["verdict"] == "ready"
        assert [item["id"] for item in assessed["items"]] == ["doctor_fake"]

    _wait_stale(control_plane, node_id)
    # 断线期间节点继续产出 4..7;重连后控制面须从游标 3 续上,否则连续前缀停在 0、永不再 ack
    _seed(env, MORE_LINES)
    total = SEED_LINES + MORE_LINES
    resumes.clear()

    # 重启后同一节点再次被请求:命令回执跨进程持久,若请求 id 每连接从头计数,
    # 这里的 assess 会拿到上一轮 stream.resume 的旧回执(502),resume 也不会真正重放
    with _node_process(env):
        _wait_running(control_plane, node_id)
        assert _wait_acked(env, total) == total
        assert resumes == [{"channel": CHANNEL, "after_seq": SEED_LINES}]
        reassessed = _assess(control_plane, node_id)
        assert reassessed["verdict"] == "ready"
        assert [item["id"] for item in reassessed["items"]] == ["doctor_fake"]
        resumed_again = control_plane.call(
            "stream.resume", node_id, {"channel": CHANNEL, "after_seq": 0}
        )
        assert resumed_again == {"replayed": total}
