"""RemoteProcess:节点上 claude 进程在控制面的 asyncio.subprocess.Process 同形替身。

ClaudeCliRunner 的池/one-shot/中断/急停逻辑只碰 Process 的这几样:stdin.write/drain/close、
stdout.readline、stderr.read、send_signal、kill、wait、returncode、pid。这里把它们映射到
session.input / session.close_stdin / session.signal 与入站的 session.output / session.exit,
runner 一行不改就能驱动远端进程(D10:stream-json 原样转发,解析与落账仍在控制面)。

已知边界:session.exit 是通知,不进节点流日志;若进程恰在断线期间退出且节点重连后
不补发,wait() 只能等 runner 自己的超时兜底(节点侧补发见报告)。
"""
from __future__ import annotations

import asyncio
import logging
import signal as signal_mod
from collections import deque
from typing import Any, Final

from modules.open_workd.application.exec_hub import ExecHub, lost_session_exit
from modules.open_workd.domain.node import OpenWorkdError
from modules.open_workd.domain.protocol import SessionExitParams

logger = logging.getLogger(__name__)

METHOD_SESSION_INPUT: Final = "session.input"
METHOD_SESSION_CLOSE_STDIN: Final = "session.close_stdin"
METHOD_SESSION_SIGNAL: Final = "session.signal"
SIGNAL_TIMEOUT_SECONDS: Final = 10.0
NEWLINE: Final = "\n"
# 节点只给信号名;未知名按 SIGTERM 计,returncode 仍为负(= 被信号终止,runner 据此判停止)
_FALLBACK_SIGNAL: Final = signal_mod.SIGTERM
_SIGNAL_NAMES: Final = {
    signal_mod.SIGINT: "SIGINT",
    signal_mod.SIGTERM: "SIGTERM",
    signal_mod.SIGKILL: "SIGKILL",
}


class NodeTransport:
    """RemoteProcess 对节点的出站通道(由 RemoteExec 注入 registry 的 node 绑定版本)。"""

    def __init__(self, registry: Any, node_id: int) -> None:
        self._registry = registry
        self.node_id = node_id

    async def notify(self, method: str, params: dict[str, Any]) -> None:
        await self._registry.notify(self.node_id, method, params)

    async def request(self, method: str, params: dict[str, Any], timeout: float) -> Any:
        return await self._registry.request(self.node_id, method, params, timeout)

    def is_online(self) -> bool:
        return bool(self._registry.is_online(self.node_id))


class _RemoteStdin:
    """write 只缓冲,drain 才发:与 StreamWriter 语义一致,一次 drain 一条 session.input。"""

    def __init__(self, owner: RemoteProcess) -> None:
        self._owner = owner
        self._buffer = bytearray()
        self._closed = False

    def write(self, data: bytes) -> None:
        if self._closed:
            raise BrokenPipeError("stdin closed")
        self._buffer.extend(data)

    async def drain(self) -> None:
        if self._owner.returncode is not None:
            raise BrokenPipeError("remote process exited")
        await self._flush()

    async def _flush(self) -> None:
        if not self._buffer:
            return
        data = self._buffer.decode(errors="replace")
        self._buffer.clear()
        try:
            await self._owner.transport.notify(
                METHOD_SESSION_INPUT, {"channel": self._owner.channel, "data": data}
            )
        except OpenWorkdError as exc:
            # 与本地管道断裂同族:runner 把它当首喂失败/进程已死处理
            raise BrokenPipeError(f"node unreachable: {type(exc).__name__}") from exc

    def is_closing(self) -> bool:
        return self._closed

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._owner.spawn_background(self._close_remote())

    async def _close_remote(self) -> None:
        try:
            await self._flush()
            await self._owner.transport.notify(
                METHOD_SESSION_CLOSE_STDIN, {"channel": self._owner.channel}
            )
        except (OpenWorkdError, BrokenPipeError) as exc:
            logger.info(
                "open-workd channel %s close_stdin not delivered: %s",
                self._owner.channel, type(exc).__name__,
            )

    async def wait_closed(self) -> None:
        return None


class _RemoteStdout:
    def __init__(self) -> None:
        self._lines: deque[bytes] = deque()
        self._eof = False
        self._ready = asyncio.Event()

    def feed_line(self, data: str) -> None:
        # 节点按行转发(一帧一行);未带换行补上,保持 readline 的返回形态
        line = data if data.endswith(NEWLINE) else data + NEWLINE
        self._lines.append(line.encode())
        self._ready.set()

    def feed_eof(self) -> None:
        self._eof = True
        self._ready.set()

    async def readline(self) -> bytes:
        while not self._lines:
            if self._eof:
                return b""
            self._ready.clear()
            await self._ready.wait()
        return self._lines.popleft()


class _RemoteStderr:
    """节点只在退出时给 stderr 尾部:退出前 read 挂起,退出后吐一次尾部再 EOF。"""

    def __init__(self, owner: RemoteProcess) -> None:
        self._owner = owner
        self._consumed = False

    async def read(self, n: int = -1) -> bytes:
        await self._owner.exited.wait()
        if self._consumed:
            return b""
        self._consumed = True
        data = self._owner.stderr_tail.encode()
        return data if n < 0 else data[:n]


class RemoteProcess:
    # pid 是节点上的进程号:控制面不得拿它去 /proc 采样(会采到无关进程)
    is_remote: Final = True

    def __init__(self, transport: NodeTransport, channel: str, hub: ExecHub | None = None) -> None:
        self.transport = transport
        self.channel = channel
        self._hub = hub  # 登记它的那个中枢:放弃跟踪时要从同一处摘掉订阅
        self.pid: int = 0
        self.returncode: int | None = None
        self.stderr_tail = ""
        self.exited = asyncio.Event()
        self.stdin = _RemoteStdin(self)
        self.stdout = _RemoteStdout()
        self.stderr = _RemoteStderr(self)
        self._background: set[asyncio.Task[None]] = set()

    # ------------------------------------------------ ExecHub 回调(入站)
    def on_output(self, data: str) -> None:
        self.stdout.feed_line(data)

    def on_exit(self, exit_params: SessionExitParams) -> None:
        self.stderr_tail = exit_params.stderr_tail
        code = None if exit_params.code is None else exit_params.code.root
        self.returncode = _returncode_of(code, exit_params.signal)
        self.stdout.feed_eof()
        self.exited.set()

    # ------------------------------------------------ Process 同形 API
    @property
    def linked(self) -> bool:
        """节点链路是否在线:不在线时信号送不到,退出帧也不会来。"""
        return self.transport.is_online()

    def detach(self) -> None:
        """链路已断,控制面放弃跟踪:进程可能还在节点上跑,留给重连对账回收。

        本地这头按丢失收尾(wait() 有终点、stdout 读到 EOF),并摘掉订阅——
        订阅还在,重连时它就不算无主会话。幂等:已有退出结果的不再覆盖。
        """
        if self.returncode is not None:
            return
        if self._hub is not None:
            self._hub.unsubscribe_session(self.transport.node_id, self.channel)
        self.on_exit(lost_session_exit(self.channel))

    async def wait(self) -> int:
        await self.exited.wait()
        assert self.returncode is not None
        return self.returncode

    def send_signal(self, sig: int) -> None:
        if self.returncode is not None:
            return
        name = _SIGNAL_NAMES.get(signal_mod.Signals(sig), _SIGNAL_NAMES[_FALLBACK_SIGNAL])
        self.spawn_background(self._signal(name))

    def terminate(self) -> None:
        self.send_signal(signal_mod.SIGTERM)

    def kill(self) -> None:
        self.send_signal(signal_mod.SIGKILL)

    async def _signal(self, name: str) -> None:
        try:
            await self.transport.request(
                METHOD_SESSION_SIGNAL,
                {"channel": self.channel, "signal": name},
                SIGNAL_TIMEOUT_SECONDS,
            )
        except OpenWorkdError as exc:
            logger.warning(
                "open-workd channel %s %s not delivered: %s",
                self.channel, name, type(exc).__name__,
            )

    def spawn_background(self, coro: Any) -> None:
        # Process 的 close/send_signal/kill 是同步 API:出站 RPC 只能挂后台任务,持引用防 GC
        task = asyncio.get_running_loop().create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)


# 既无退出码也无信号 = 会话丢失(合成退出):非零且非负,runner 走「执行失败」而非「已停止」
LOST_RETURNCODE: Final = 1


def _returncode_of(code: int | None, signal_name: str | None) -> int:
    if code is not None:
        return code
    if signal_name is None:
        return LOST_RETURNCODE
    try:
        number = signal_mod.Signals[signal_name or ""].value
    except KeyError:
        number = _FALLBACK_SIGNAL.value
    return -number
