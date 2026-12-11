"""控制面执行路由(远端侧适配器):ExecHub、RemoteProcess、RemoteExec、RemoteFileBrowser、
RemoteGitRunner、RemotePtyTerminal 与 ClaudeCliRunner 的远端启动接缝;全部对假节点。"""
from __future__ import annotations

import asyncio
import base64
import json
import signal
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from open_workd_fakes import FakeRegistry

from application.ports import ClaudeFatalError
from config import Settings
from domain.execution import RemoteUnsupported
from infrastructure.claude_runner import ClaudeCliRunner
from infrastructure.gitops import GitOps
from modules.open_workd.application.exec_hub import ExecHub
from modules.open_workd.application.remote_exec import RemoteExec
from modules.open_workd.application.remote_files import RemoteFileBrowser
from modules.open_workd.application.remote_process import NodeTransport, RemoteProcess
from modules.open_workd.application.remote_pty import RemotePtyTerminal
from modules.open_workd.domain.node import RemoteLaunchError, RpcRemoteError

NODE = 7
ROOT = "/srv/work/p1"
RESULT_LINE = json.dumps({"type": "result", "result": "远端完成", "session_id": "sid-1",
                          "is_error": False})


class FakeStore:
    def __init__(self, model_source: str = "gateway") -> None:
        self.model_source = model_source

    def get_node(self, node_id: int) -> Any:
        return SimpleNamespace(model_source=self.model_source)


class FakeGateway:
    def state(self) -> str:
        return "running"

    def is_running(self) -> bool:
        return True

    def base_url(self) -> str:
        return "http://127.0.0.1:4600"

    def api_key(self) -> str:
        return "sk-master-secret"


def make_remote(model_source: str = "gateway") -> tuple[RemoteExec, FakeRegistry]:
    registry = FakeRegistry()
    registry.on("session.start", lambda params: {"pid": 4242})
    return RemoteExec(registry, registry.hub, FakeStore(model_source)), registry  # type: ignore[arg-type]


def make_runner(remote: RemoteExec, **over: Any) -> ClaudeCliRunner:
    settings = Settings(_env_file=None, claude_model="m-default",
                        db_path=Path(tempfile.mkdtemp(prefix="ogw-remote-")) / "t.db", **over)
    return ClaudeCliRunner(settings, gateway=FakeGateway(), remote=remote)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ---------------------------------------------------------------- ExecHub
def test_should_deliver_session_output_in_seq_order_when_frames_arrive_out_of_order() -> None:
    hub = ExecHub()
    got: list[str] = []
    sink = SimpleNamespace(on_output=got.append, on_exit=lambda params: None)
    hub.subscribe_session(NODE, "cc-a", sink)
    for seq, data in ((2, "b"), (1, "a"), (2, "b"), (3, "c")):
        hub.session_output(NODE, "cc-a", seq, data)
    assert got == ["a", "b", "c"]


def test_should_drop_output_when_channel_has_no_subscriber() -> None:
    ExecHub().session_output(NODE, "cc-unknown", 1, "x")  # 不抛即通过


# ---------------------------------------------------------------- RemoteProcess
def test_should_read_lines_then_eof_and_returncode_when_node_reports_exit() -> None:
    async def scenario() -> tuple[list[bytes], int]:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        registry.hub.subscribe_session(NODE, "cc-a", proc)
        registry.emit_output(NODE, "cc-a", 1, '{"type":"x"}')
        registry.emit_exit(NODE, "cc-a", code=3)
        lines = [await proc.stdout.readline(), await proc.stdout.readline()]
        return lines, await proc.wait()

    lines, code = run(scenario())
    assert lines == [b'{"type":"x"}\n', b""]
    assert code == 3


def test_should_report_negative_returncode_when_node_exit_was_by_signal() -> None:
    async def scenario() -> int | None:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        registry.hub.subscribe_session(NODE, "cc-a", proc)
        registry.emit_exit(NODE, "cc-a", code=None, signal="SIGTERM")
        await proc.wait()
        return proc.returncode

    assert run(scenario()) == -signal.SIGTERM.value


def test_should_return_stderr_tail_once_when_process_exited() -> None:
    async def scenario() -> list[bytes]:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        registry.hub.subscribe_session(NODE, "cc-a", proc)
        registry.emit_exit(NODE, "cc-a", code=1, stderr_tail="boom")
        return [await proc.stderr.read(65536), await proc.stderr.read(65536)]

    assert run(scenario()) == [b"boom", b""]


def test_should_send_session_input_when_stdin_drained() -> None:
    async def scenario() -> list[tuple[int, str, dict[str, Any]]]:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        proc.stdin.write(b'{"type":"user"}\n')
        await proc.stdin.drain()
        return registry.notifications

    assert run(scenario()) == [
        (NODE, "session.input", {"channel": "cc-a", "data": '{"type":"user"}\n'})]


def test_should_raise_broken_pipe_when_draining_while_node_offline() -> None:
    async def scenario() -> None:
        registry = FakeRegistry()
        registry.online = False
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        proc.stdin.write(b"x")
        await proc.stdin.drain()

    with pytest.raises(BrokenPipeError):
        run(scenario())


def test_should_send_close_stdin_when_stdin_closed() -> None:
    async def scenario() -> list[str]:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        proc.stdin.close()
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        return [method for _, method, _ in registry.notifications]

    assert run(scenario()) == ["session.close_stdin"]


def test_should_request_sigkill_when_killed() -> None:
    async def scenario() -> list[tuple[int, str, dict[str, Any]]]:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        proc.kill()
        await asyncio.sleep(0)
        return registry.requests

    assert run(scenario()) == [
        (NODE, "session.signal", {"channel": "cc-a", "signal": "SIGKILL"})]


# ---------------------------------------------------------------- RemoteExec.start_session
def test_should_send_model_source_of_machine_when_starting_session() -> None:
    async def scenario() -> dict[str, Any]:
        remote, registry = make_remote("subscription")
        proc = await remote.start_session(NODE, ["-p", "hi"], ROOT, {"OGW_CC_SID": "s"})
        assert proc.pid == 4242
        return registry.requests[0][2]

    params = run(scenario())
    assert params["model_source"] == "subscription"
    assert params["cwd"] == ROOT and params["claude_args"] == ["-p", "hi"]


def test_should_raise_remote_launch_error_when_node_offline_at_start() -> None:
    async def scenario() -> None:
        remote, registry = make_remote()
        registry.online = False
        await remote.start_session(NODE, [], ROOT, {})

    with pytest.raises(RemoteLaunchError):
        run(scenario())


# ---------------------------------------------------------------- ClaudeCliRunner 远端接缝
def _oneshot(registry: FakeRegistry) -> None:
    """one-shot:节点起进程后立即吐结果行并退出。"""
    def start(params: dict[str, Any]) -> dict[str, Any]:
        channel = params["channel"]
        loop = asyncio.get_running_loop()
        loop.call_soon(registry.emit_output, NODE, channel, 1, RESULT_LINE)
        loop.call_soon(lambda: registry.emit_exit(NODE, channel, code=0))
        return {"pid": 1}
    registry.on("session.start", start)


def test_should_return_result_when_remote_oneshot_run_completes() -> None:
    remote, registry = make_remote()
    _oneshot(registry)
    runner = make_runner(remote, cc_persistent=False)
    result = run(runner.run("hi", cwd=ROOT, node_id=NODE))
    assert (result.text, result.session_id) == ("远端完成", "sid-1")


def test_should_omit_control_plane_paths_and_gateway_env_when_launching_remotely() -> None:
    remote, registry = make_remote()
    _oneshot(registry)
    runner = make_runner(remote, cc_persistent=False)
    run(runner.run("hi", cwd=ROOT, node_id=NODE, approval=True, packs=()))
    params = registry.requests[0][2]
    args = params["claude_args"]
    assert not {"--plugin-dir", "--settings", "--mcp-config"} & set(args)
    assert "--permission-prompt-tool" in args and args[0] == "-p"
    assert not any(key.startswith("ANTHROPIC_") for key in params["env"])
    assert "sk-master-secret" not in json.dumps(params)


def test_should_pass_gateway_model_alias_when_machine_uses_gateway() -> None:
    remote, registry = make_remote("gateway")
    _oneshot(registry)
    run(make_runner(remote, cc_persistent=False).run("hi", cwd=ROOT, model="glm", node_id=NODE))
    args = registry.requests[0][2]["claude_args"]
    assert args[args.index("--model") + 1] == "glm"


def test_should_not_pass_model_when_machine_uses_subscription() -> None:
    remote, registry = make_remote("subscription")
    _oneshot(registry)
    run(make_runner(remote, cc_persistent=False).run("hi", cwd=ROOT, model="glm", node_id=NODE))
    assert "--model" not in registry.requests[0][2]["claude_args"]


def test_should_pass_cc_alias_when_machine_uses_subscription_and_model_is_cc_alias() -> None:
    remote, registry = make_remote("subscription")
    _oneshot(registry)
    run(make_runner(remote, cc_persistent=False).run("hi", cwd=ROOT, model="opus", node_id=NODE))
    args = registry.requests[0][2]["claude_args"]
    assert args[args.index("--model") + 1] == "opus"


def test_should_raise_fatal_when_remote_node_offline_at_launch() -> None:
    remote, registry = make_remote()
    registry.online = False
    runner = make_runner(remote, cc_persistent=False)
    with pytest.raises(ClaudeFatalError):
        run(runner.run("hi", cwd=ROOT, node_id=NODE))


class PooledNode(FakeRegistry):
    """池路径:每收到一条 session.input(一轮 prompt)就回一条 result 行,进程常驻。"""

    def __init__(self) -> None:
        super().__init__()
        self.seqs: dict[str, int] = {}
        self.on("session.start", lambda params: {"pid": 99})
        # 收到信号即退出:池换进程/回收时 graceful 等待不空耗
        self.on("session.signal", self._signal)

    def _signal(self, params: dict[str, Any]) -> dict[str, Any]:
        asyncio.get_running_loop().call_soon(
            lambda: self.emit_exit(NODE, params["channel"], code=None, signal=params["signal"]))
        return {"ok": True}

    async def notify(self, node_id: int, method: str, params: dict[str, Any]) -> None:
        await super().notify(node_id, method, params)
        if method == "session.input":
            channel = params["channel"]
            self.seqs[channel] = self.seqs.get(channel, 0) + 1
            asyncio.get_running_loop().call_soon(
                self.emit_output, node_id, channel, self.seqs[channel], RESULT_LINE)


def test_should_reuse_remote_process_when_same_session_runs_twice_in_pool() -> None:
    async def scenario() -> list[str]:
        registry = PooledNode()
        remote = RemoteExec(registry, registry.hub, FakeStore())  # type: ignore[arg-type]
        runner = make_runner(remote)
        await runner.run("一", new_session_id="sid-1", cwd=ROOT, node_id=NODE)
        await runner.run("二", new_session_id="sid-1", cwd=ROOT, node_id=NODE)
        return registry.methods()

    assert run(scenario()) == ["session.start"]


def test_should_hide_pid_from_local_sampling_when_session_runs_remotely() -> None:
    async def scenario() -> int | None:
        registry = PooledNode()
        remote = RemoteExec(registry, registry.hub, FakeStore())  # type: ignore[arg-type]
        runner = make_runner(remote)
        await runner.run("一", new_session_id="sid-1", cwd=ROOT, node_id=NODE)
        return runner.session_pid("sid-1")

    assert run(scenario()) is None


def test_should_close_pooled_remote_session_without_waiting_when_node_link_is_down() -> None:
    """服务关停时服务器框架先断开节点连接,应用随后才关连接池:这时信号送不到节点,
    退出帧也不会来。照本地进程的节奏(SIGTERM 宽限 15 秒 -> kill -> 逐段收尾)空等就是 30 秒,
    每个远端池会话各一份。"""
    async def scenario() -> tuple[bool, bool]:
        registry = PooledNode()
        remote = RemoteExec(registry, registry.hub, FakeStore())  # type: ignore[arg-type]
        runner = make_runner(remote)
        await runner.run("一", new_session_id="sid-1", cwd=ROOT, node_id=NODE)
        process = runner._pool["sid-1"]._proc
        registry.online = False  # 节点连接已断
        await asyncio.wait_for(runner.close_pool(fatal=True), timeout=2.0)
        return process.exited.is_set(), registry.hub.has_session(NODE, process.channel)

    # 进程按设计留在节点上;控制面这头按丢失收尾,并摘掉订阅——重连时它才算无主会话
    assert run(scenario()) == (True, False)


def test_should_not_wait_for_interrupted_remote_process_when_node_link_is_down() -> None:
    """打断并重发(Interrupt & send):旧进程已被封门并从池里摘掉,但 SIGTERM 没送到节点,
    等它退出只会空耗 30 秒,之后新进程照样起不来(节点离线)。应当立即放弃跟踪并如实报错。"""
    class BusyOnceNode(PooledNode):
        """第一轮照常应答;之后的 prompt 不回 result,会话一直忙。"""

        def __init__(self) -> None:
            super().__init__()
            self.answer = True

        async def notify(self, node_id: int, method: str, params: dict[str, Any]) -> None:
            if method == "session.input" and not self.answer:
                await FakeRegistry.notify(self, node_id, method, params)
                return
            await super().notify(node_id, method, params)

    async def scenario() -> None:
        registry = BusyOnceNode()
        remote = RemoteExec(registry, registry.hub, FakeStore())  # type: ignore[arg-type]
        runner = make_runner(remote)
        await runner.run("一", new_session_id="sid-1", cwd=ROOT, node_id=NODE)
        registry.answer = False
        busy = asyncio.create_task(runner.run("二", new_session_id="sid-1", cwd=ROOT, node_id=NODE))
        await asyncio.sleep(0.05)  # 第二轮已喂入,池会话在忙
        registry.online = False
        try:
            await asyncio.wait_for(
                runner.run("三", new_session_id="sid-1", cwd=ROOT, node_id=NODE, interrupt=True),
                timeout=2.0)
        finally:
            busy.cancel()

    with pytest.raises(ClaudeFatalError):  # 旧进程不再等;新进程因节点离线起不来
        run(scenario())


# ---------------------------------------------------------------- RemoteFileBrowser
def entry(name: str, kind: str = "file", size: int = 3, base: str = ROOT) -> dict[str, Any]:
    return {"name": name, "path": f"{base}/{name}", "kind": kind, "size": size, "mtime_ms": 1000}


def make_browser() -> tuple[RemoteFileBrowser, FakeRegistry]:
    registry = FakeRegistry()
    return RemoteFileBrowser(NodeTransport(registry, NODE), ROOT), registry


def test_should_list_dirs_first_when_listing_remote_directory() -> None:
    browser, registry = make_browser()
    registry.on("fs.list", lambda p: {"entries": [entry("b.txt"), entry("a", "dir", 0)]})
    entries = run(browser.list_dir(""))
    assert [(e.name, e.is_dir) for e in entries] == [("a", True), ("b.txt", False)]
    assert registry.requests[0][2]["path"] == ROOT


def test_should_reject_without_rpc_when_path_escapes_project_root() -> None:
    browser, registry = make_browser()
    with pytest.raises(PermissionError):
        run(browser.list_dir("../other"))
    assert registry.requests == []


def test_should_map_out_of_bounds_error_to_permission_error_when_node_rejects_path() -> None:
    browser, registry = make_browser()

    def reject(params: dict[str, Any]) -> Any:
        raise RpcRemoteError(-32002, "path out of bounds")
    registry.on("fs.list", reject)
    with pytest.raises(PermissionError):
        run(browser.list_dir("link"))


def test_should_return_text_content_when_reading_remote_text_file() -> None:
    browser, registry = make_browser()
    registry.on("fs.stat", lambda p: entry("a.md", size=5))
    registry.on("fs.read", lambda p: {"data_base64": base64.b64encode(b"hello").decode(),
                                      "total_size": 5})
    content = run(browser.read_file("a.md"))
    assert (content.encoding, content.content, content.truncated) == ("text", "hello", False)


def test_should_write_with_parent_mkdir_when_saving_remote_file() -> None:
    browser, registry = make_browser()
    run(browser.write_text("docs/a.md", "x"))
    assert registry.methods() == ["fs.mkdir", "fs.write"]
    assert registry.requests[1][2]["path"] == f"{ROOT}/docs/a.md"


def test_should_refuse_grep_with_remote_unsupported_when_project_is_remote() -> None:
    browser, _ = make_browser()
    with pytest.raises(RemoteUnsupported):
        run(browser.search_text("needle"))


def test_should_find_names_when_searching_remote_tree() -> None:
    browser, registry = make_browser()
    registry.on("fs.list", lambda p: {"entries": [
        entry("src", "dir", 0), entry("src/needle.py"), entry("node_modules/needle.js")]})
    result = run(browser.search_names("needle"))
    assert [item.path for item in result.items] == ["src/needle.py"]


# ---------------------------------------------------------------- RemoteGitRunner
def test_should_strip_config_overrides_when_running_git_remotely() -> None:
    remote, registry = make_remote()
    registry.on("git.run", lambda p: {"code": 0, "stdout": "## main\n", "stderr": ""})
    status = run(GitOps(runner=remote.git_runner(NODE)).status(ROOT))
    status_call = [p for _, m, p in registry.requests if m == "git.run"][-1]
    assert status_call["args"][0] == "status" and "-c" not in status_call["args"]
    assert status_call["cwd"] == ROOT
    assert status.branch == "main"


# ---------------------------------------------------------------- RemotePtyTerminal
def test_should_fan_out_output_and_exit_sentinel_when_remote_pty_emits() -> None:
    async def scenario() -> tuple[list[str], int | None, str]:
        registry = FakeRegistry()
        term = RemotePtyTerminal(NodeTransport(registry, NODE), registry.hub, ROOT)
        await term.start(24, 80)
        queue = term.subscribe()
        registry.hub.pty_output(NODE, term.pty_id, "你好".encode())
        registry.hub.pty_exit(NODE, SimpleNamespace(pty_id=term.pty_id, code=0))  # type: ignore[arg-type]
        return [queue.get_nowait(), queue.get_nowait()], term.exit_code, term.replay()

    frames, code, replay = run(scenario())
    assert frames == ["你好", ""] and code == 0 and replay == "你好"


def test_should_send_base64_input_when_writing_to_remote_pty() -> None:
    async def scenario() -> dict[str, Any]:
        registry = FakeRegistry()
        term = RemotePtyTerminal(NodeTransport(registry, NODE), registry.hub, ROOT)
        await term.start(24, 80)
        term.write("ls\r")
        await asyncio.sleep(0)
        return registry.notifications[-1][2]

    params = run(scenario())
    assert base64.b64decode(params["data_base64"]) == b"ls\r"


# ---------------------------------------------------------------- 丢失的退出与断线收尾
def test_should_resolve_wait_with_lost_exit_when_hello_no_longer_reports_channel() -> None:
    async def scenario() -> tuple[int, bytes]:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        registry.hub.subscribe_session(NODE, "cc-a", proc)
        registry.hub.link_restored(NODE, ["cc-other"])
        return await proc.wait(), await proc.stderr.read()

    code, tail = run(scenario())
    assert code > 0 and tail == b"remote session lost"


def test_should_keep_session_waiting_when_hello_still_reports_channel() -> None:
    async def scenario() -> bool:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        registry.hub.subscribe_session(NODE, "cc-a", proc)
        registry.hub.link_restored(NODE, ["cc-a"])
        return proc.exited.is_set()

    assert run(scenario()) is False


def test_should_fail_waiting_sessions_when_link_not_restored_within_grace() -> None:
    async def scenario() -> int:
        registry = FakeRegistry()
        proc = RemoteProcess(NodeTransport(registry, NODE), "cc-a")
        registry.hub.subscribe_session(NODE, "cc-a", proc)
        registry.hub.link_lost(NODE, 0.01)
        return await asyncio.wait_for(proc.wait(), 1.0)

    assert run(scenario()) > 0


def test_should_surface_pty_exit_immediately_when_link_lost() -> None:
    async def scenario() -> tuple[str, int | None]:
        registry = FakeRegistry()
        term = RemotePtyTerminal(NodeTransport(registry, NODE), registry.hub, ROOT)
        await term.start(24, 80)
        queue = term.subscribe()
        registry.hub.link_lost(NODE, 60.0)
        registry.hub.link_restored(NODE, [])  # 取消宽限计时,避免悬挂定时器
        return queue.get_nowait(), term.exit_code

    sentinel, code = run(scenario())
    assert sentinel == "" and code is not None
