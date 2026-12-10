"""RemotePtyTerminal:远端项目终端,与本地 PtyTerminal 同形(TerminalManager 与浏览器 WS 协议不变)。

PTY 在节点上(node-pty,pty.*);滚屏缓冲与订阅扇出留在控制面,重连照旧先发 replay。
空闲回收以节点为准(节点 10 分钟自关后发 pty.exit),控制面无法看前台进程,
has_foreground 恒 False,交给管理器按无订阅 + 超窗回收。
"""
from __future__ import annotations

import asyncio
import base64
import codecs
import contextlib
import logging
import time
import uuid
from collections import deque
from typing import Any, Final

from modules.open_workd.application.exec_hub import ExecHub
from modules.open_workd.application.remote_process import NodeTransport
from modules.open_workd.domain.node import OpenWorkdError

logger = logging.getLogger(__name__)

PTY_OPEN_TIMEOUT_SECONDS: Final = 15.0
PTY_CLOSE_TIMEOUT_SECONDS: Final = 5.0
SCROLLBACK_BYTES: Final = 256 * 1024
SUBSCRIBER_QUEUE_MAX: Final = 256
PTY_ID_PREFIX: Final = "pty-"
# 被控制面主动关闭(节点未回退出码)时对订阅者报的退出码
CLOSED_EXIT_CODE: Final = 0
END_OF_STREAM: Final = ""


class RemotePtyTerminal:
    def __init__(self, transport: NodeTransport, hub: ExecHub, cwd: str) -> None:
        self._transport = transport
        self._hub = hub
        self._cwd = cwd
        self.pty_id = PTY_ID_PREFIX + uuid.uuid4().hex[:24]
        self._subs: set[asyncio.Queue[str]] = set()
        self._buf: deque[str] = deque()
        self._buf_bytes = 0
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._exit_code: int | None = None
        self._started = False
        self._background: set[asyncio.Task[None]] = set()
        self.last_activity = time.monotonic()

    # ---------------------------------------------------------------- 生命周期
    async def start(self, rows: int = 24, cols: int = 80) -> None:
        if self._started:
            return
        self._hub.subscribe_pty(self._transport.node_id, self.pty_id, self)
        try:
            await self._transport.request(
                "pty.open",
                {"pty_id": self.pty_id, "cwd": self._cwd, "cols": cols, "rows": rows},
                PTY_OPEN_TIMEOUT_SECONDS,
            )
        except OpenWorkdError:
            self._hub.unsubscribe_pty(self._transport.node_id, self.pty_id)
            raise
        self._started = True

    @property
    def session_id(self) -> str:
        return self.pty_id

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    def is_alive(self) -> bool:
        return self._started and self._exit_code is None

    def has_foreground(self) -> bool:
        return False

    async def terminate(self) -> None:
        if self._exit_code is not None:
            return
        try:
            await self._transport.request(
                "pty.close", {"pty_id": self.pty_id}, PTY_CLOSE_TIMEOUT_SECONDS
            )
        except OpenWorkdError as exc:
            logger.info(
                "open-workd pty %s close not delivered: %s", self.pty_id, type(exc).__name__
            )
        self._hub.unsubscribe_pty(self._transport.node_id, self.pty_id)
        self.on_exit(CLOSED_EXIT_CODE)

    # ---------------------------------------------------------------- 数据面
    def subscribe(self) -> asyncio.Queue[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_MAX)
        self._subs.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[str]) -> None:
        self._subs.discard(queue)

    @property
    def n_subscribers(self) -> int:
        return len(self._subs)

    def replay(self) -> str:
        return "".join(self._buf)

    def write(self, data: str) -> None:
        if not self.is_alive():
            return
        self.last_activity = time.monotonic()
        payload = {"pty_id": self.pty_id, "data_base64": base64.b64encode(data.encode()).decode()}
        self._spawn(self._notify("pty.input", payload))

    def resize(self, rows: int, cols: int) -> None:
        if not self.is_alive():
            return
        self._spawn(self._notify("pty.resize", {"pty_id": self.pty_id, "cols": cols, "rows": rows}))

    # ---------------------------------------------------------------- ExecHub 回调
    def on_output(self, data: bytes) -> None:
        self.last_activity = time.monotonic()
        text = self._decoder.decode(data)
        if not text:
            return
        self._buf.append(text)
        self._buf_bytes += len(text.encode())
        while self._buf_bytes > SCROLLBACK_BYTES and len(self._buf) > 1:
            self._buf_bytes -= len(self._buf.popleft().encode())
        for queue in list(self._subs):
            _put_dropping_oldest(queue, text)

    def on_exit(self, code: int) -> None:
        if self._exit_code is not None:
            return
        self._exit_code = code
        for queue in list(self._subs):
            _put_dropping_oldest(queue, END_OF_STREAM)

    # ---------------------------------------------------------------- 内部
    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        try:
            await self._transport.notify(method, params)
        except OpenWorkdError as exc:
            logger.info("open-workd pty %s %s dropped: %s", self.pty_id, method, type(exc).__name__)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)


def _put_dropping_oldest(queue: asyncio.Queue[str], text: str) -> None:
    if queue.full():
        with contextlib.suppress(asyncio.QueueEmpty):
            queue.get_nowait()
    queue.put_nowait(text)
