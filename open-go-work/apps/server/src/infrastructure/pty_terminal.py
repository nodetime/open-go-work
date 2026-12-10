"""ADR-015 项目终端:进程内 PTY 会话 + 按项目的懒起/闲置回收(2026-12-03)。

PtyTerminal = 一个 bash(-l,PTY 上自动进交互模式)挂在伪终端上,master 端
非阻塞进 asyncio:读循环把输出广播给所有订阅队列(每 WS 连接一个,有界,
慢客户端丢最老),同时进环形缓冲供重连重放。写带补写与小窗重试(EAGAIN
降级为丢尾,不拆连接)。退出检测靠读循环 EIO(slave 全关)或子进程 waitpid。

杀干净的红线:bash 的后台 job 是独立进程组,killpg(bash 组)够不着——
按会话 id(SID)扫 /proc 全杀(start_new_session 保证 SID 唯一且被继承,
bash 不会再 setsid)。这是 Orca「process-retirement」的简版,够单机自用。

TerminalManager = per project 的懒起字典 + 周期清扫。回收三条件同时成立:
无订阅者(人走了) 且 无前台进程(dev server/vim 在跑永不收) 且
距最后活动(输入或输出)超过闲置窗(默认 10 分钟,2026-12-03 用户拍板)。
自然退出(exit/Ctrl-D)的死终端由 sweep 摘除,不占闲置判定。
"""
from __future__ import annotations

import asyncio
import codecs
import contextlib
import fcntl
import logging
import os
import pty
import signal
import struct
import subprocess
import termios
import time
from collections import deque
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

_IDLE_SEC = 600.0  # 闲置回收窗:10 分钟(用户拍板)
_SWEEP_SEC = 30.0  # 清扫周期
_READ_CHUNK = 65536
_SUB_QUEUE_MAX = 256  # 订阅队列上限:慢客户端丢最老,内存不尖峰
_WRITE_RETRY_SEC = 0.25  # EAGAIN 补写窗:前台进程不读输入时丢尾而非拆连接


def _session_pids(sid: int) -> list[int]:
    """会话 id 下仍活着的进程 pid 列表(/proc 扫描,容错)。"""
    out: list[int] = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as f:
                # comm 可含空格/括号:从最后一个 ')' 之后切,字段 1 起
                fields = f.read().rsplit(")", 1)[1].split()
            # 去掉 pid/comm 后: [0]=state [1]=ppid [2]=pgrp [3]=session
            if int(fields[3]) == sid:
                out.append(int(name))
        except (OSError, IndexError, ValueError):
            continue
    return out


class PtyTerminal:
    """单个项目终端:bash on PTY,master 非阻塞,输出广播 + 环形缓冲。"""

    def __init__(
        self,
        cwd: str,
        *,
        shell: str = "/bin/bash",
        shell_args: tuple[str, ...] = ("-l",),
        env: dict[str, str] | None = None,
        scrollback_bytes: int = 256 * 1024,
    ) -> None:
        self._cwd = cwd
        self._shell = shell
        self._shell_args = shell_args
        # env 默认完整继承(ADR-015 D4 复盘拍板:不剔密钥,终端=完整环境)
        self._env = env if env is not None else {**os.environ, "TERM": "xterm-256color"}
        self._scrollback = scrollback_bytes
        self._master: int | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._subs: set[asyncio.Queue[str]] = set()
        self._buf: deque[str] = deque()
        self._buf_bytes = 0
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._reader_task: asyncio.Task | None = None
        self._exit_code: int | None = None
        self._closed = False
        self.last_activity = time.monotonic()

    # ---- 生命周期 ----
    async def start(self, rows: int = 24, cols: int = 80) -> None:
        """开 PTY + spawn bash,注册读循环。幂等保护:已起直接返回。"""
        if self._master is not None:
            return
        master, slave = pty.openpty()
        try:
            self._proc = subprocess.Popen(
                [self._shell, *self._shell_args],
                cwd=self._cwd,
                stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True,  # 自成会话:Ctrl+C 只进前台组,与服务的会话隔离
                env=self._env, close_fds=True,
            )
        except BaseException:
            os.close(master)  # cwd 不存在等:spawn 失败时两个 fd 都要清
            os.close(slave)
            raise
        finally:
            os.close(slave)  # 父进程不留 slave:所有客户端关掉才能收到 EOF/EIO
        self._master = master
        os.set_blocking(master, False)
        self.resize(rows, cols)
        loop = asyncio.get_running_loop()
        loop.add_reader(master, self._on_readable)
        self._reader_task = asyncio.create_task(self._reap())

    @property
    def session_id(self) -> int:
        assert self._proc is not None, "未 start"
        return self._proc.pid  # start_new_session:sid == 子进程 pid

    @property
    def exit_code(self) -> int | None:
        return self._exit_code

    async def wait(self) -> int:
        """等 bash 退出,返回退出码。poll 轮询而非 to_thread(wait):

        to_thread 的线程不可取消,测试失败路径留下活 bash 时会阻塞解释器
        退出(实测挂死);poll 是 waitpid(WNOHANG),零阻塞线程。
        """
        assert self._proc is not None
        while True:
            code = self._proc.poll()
            if code is not None:
                return code
            await asyncio.sleep(0.05)

    def is_alive(self) -> bool:
        return self._exit_code is None and self._proc is not None and self._proc.poll() is None

    async def terminate(self) -> None:
        """按会话杀干净:SIGTERM 全会话 → 1s 后 SIGKILL → poll 收尾。

        收尾后等读循环把退出哨兵发完再 teardown(不 cancel reader)——
        抢跑会吞掉订阅者的 exit 帧(评审 S1),旧连接悬着等超时。
        """
        if self._closed:
            return
        sid = self.session_id
        for pid in _session_pids(sid):
            with contextlib.suppress(OSError):
                os.kill(pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(self.wait(), 1.0)
        except TimeoutError:
            for pid in _session_pids(sid):
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
            await self.wait()
        if self._reader_task is not None:
            with contextlib.suppress(TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(asyncio.shield(self._reader_task), 2.0)
        self._teardown()

    # ---- 数据面 ----
    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=_SUB_QUEUE_MAX)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        self._subs.discard(q)

    @property
    def n_subscribers(self) -> int:
        return len(self._subs)

    def write(self, data: str) -> None:
        """写 stdin:按 os.write 返回值补写;EAGAIN 小窗重试后丢尾。

        键盘输入是几字节量级永不撞窗;只有大粘贴/程序化写块才会
        EAGAIN(前台进程不读输入)——丢尾不拆连接(评审 S2)。
        """
        if self._master is None:
            return  # 已死:丢键,连接层会收到 exit 帧
        view = memoryview(data.encode("utf-8"))
        deadline = time.monotonic() + _WRITE_RETRY_SEC
        while len(view):
            try:
                n = os.write(self._master, view)
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return
                time.sleep(0.005)  # 事件循环短暂停顿,仅大粘贴撞
                continue
            except OSError:
                return  # bash 已退
            view = view[n:]
        self.last_activity = time.monotonic()

    def resize(self, rows: int, cols: int) -> None:
        if self._master is None:
            return
        with contextlib.suppress(OSError):  # bash 已退:ioctl 失败无害
            fcntl.ioctl(
                self._master, termios.TIOCSWINSZ,
                struct.pack("HHHH", max(1, min(rows, 500)), max(1, min(cols, 1000)), 0, 0))

    def has_foreground(self) -> bool:
        """前台有东西在跑:tcgetpgrp(前台组)!= bash 自己的组。

        交互 bash 开 job control:空闲时前台组=bash;跑命令时把命令的
        进程组切到前台。比读 /proc/stat 直观且无竞态窗口。
        已退出的终端一律 False(不 assert——sweep 对死终端也会问)。
        """
        if self._master is None or self._proc is None:
            return False
        try:
            fg = os.tcgetpgrp(self._master)
        except OSError:
            return False
        # fg==0:bash 刚起还没把自己切到前台(启动窗口),视为空闲
        return fg > 0 and fg != os.getpgid(self._proc.pid)

    def replay(self) -> str:
        """环形缓冲整段(重连重放用)。"""
        return "".join(self._buf)

    # ---- 内部 ----
    def _on_readable(self) -> None:
        if self._master is None:
            return
        try:
            raw = os.read(self._master, _READ_CHUNK)
        except BlockingIOError:
            return  # 假唤醒:无数据
        except OSError:
            raw = b""  # EIO:bash 退出(slave 全关)
        if raw:
            self.last_activity = time.monotonic()
            text = self._decoder.decode(raw)
            self._buf.append(text)
            self._buf_bytes += len(text.encode("utf-8"))
            while self._buf_bytes > self._scrollback and len(self._buf) > 1:
                self._buf_bytes -= len(self._buf[0].encode("utf-8"))
                self._buf.popleft()
            for q in list(self._subs):
                if q.full():
                    with contextlib.suppress(asyncio.QueueEmpty):
                        q.get_nowait()  # 慢客户端:丢最老,内存不尖峰
                q.put_nowait(text)
        if not raw:  # EOF/EIO:撤读注册,交给 _reap 收尾
            self._remove_reader()

    def _remove_reader(self) -> None:
        if self._master is not None:
            with contextlib.suppress(RuntimeError, ValueError):
                asyncio.get_running_loop().remove_reader(self._master)

    async def _reap(self) -> None:
        """退出收尾:等子进程、通知订阅者、落退出码、清 fd。"""
        assert self._proc is not None
        code = await self.wait()
        self._exit_code = code
        self._remove_reader()
        for q in list(self._subs):
            q.put_nowait("")  # 空串 = 流终止哨兵
        self._teardown_fds()

    def _teardown(self) -> None:
        self._closed = True
        self._teardown_fds()
        if self._reader_task is not None:
            self._reader_task.cancel()
            self._reader_task = None

    def _teardown_fds(self) -> None:
        if self._master is not None:
            self._remove_reader()
            with contextlib.suppress(OSError):
                os.close(self._master)
            self._master = None


TermFactory = Callable[[str], PtyTerminal]


def _default_factory(cwd: str) -> PtyTerminal:
    return PtyTerminal(cwd)


class TerminalManager:
    """per project 懒起 + 周期清扫(闲置回收三条件见模块注释)。"""

    def __init__(
        self,
        *,
        idle_sec: float = _IDLE_SEC,
        sweep_sec: float = _SWEEP_SEC,
        term_factory: TermFactory = _default_factory,
    ) -> None:
        self._terms: dict[int, PtyTerminal] = {}
        self._locks: dict[int, asyncio.Lock] = {}
        self._idle_sec = idle_sec
        self._sweep_sec = sweep_sec
        self._factory = term_factory
        self._sweeper: asyncio.Task | None = None

    async def acquire(
        self, project_id: int, cwd: str, rows: int, cols: int,
        factory: Callable[[str], Any] | None = None,
    ) -> PtyTerminal:
        """取或起该项目的终端(懒起);已死则重起(旧会话等 exit 帧已发完)。

        per-project 锁互斥:旧终端死的窗口里并发连接不会各起各的
        bash 导致先起者脱离管理(评审 S3)。
        """
        lock = self._locks.setdefault(project_id, asyncio.Lock())
        async with lock:
            t = self._terms.get(project_id)
            if t is not None and t.is_alive():
                t.resize(rows, cols)
                return t
            if t is not None:
                await t.terminate()
            # factory 按项目归属选择(远端项目 = 节点 pty.* 的同形终端);缺省本机 PTY
            nt = (factory or self._factory)(cwd)
            await nt.start(rows, cols)
            self._terms[project_id] = nt
            return nt

    def get(self, project_id: int) -> PtyTerminal | None:
        return self._terms.get(project_id)

    async def sweep(self) -> int:
        """清扫一轮:死终端直接摘除;闲置(无订阅+无前台+超窗)的终端杀掉。

        单条回收失败不打断整轮(评审 B2:一条卡死全队列轮不到)。
        """
        now = time.monotonic()
        dead: list[int] = []
        for pid, t in self._terms.items():
            idle = (
                t.n_subscribers == 0
                and not t.has_foreground()
                and now - t.last_activity > self._idle_sec
            )
            if idle or not t.is_alive():  # 后者:自然退出(exit/Ctrl-D)的死终端
                dead.append(pid)
        for pid in dead:
            t = self._terms.pop(pid)
            try:
                await t.terminate()
                logger.info("终端回收 project=%s", pid)
            except Exception:
                logger.warning("终端回收异常 project=%s", pid, exc_info=True)
        return len(dead)

    # ---- 常驻清扫(生产装配用;测试不起,直接调 sweep)----
    def start_sweeper(self) -> None:
        if self._sweeper is None or self._sweeper.done():
            self._sweeper = asyncio.create_task(self._sweep_loop())

    async def _sweep_loop(self) -> None:
        while True:
            await asyncio.sleep(self._sweep_sec)
            try:
                await self.sweep()
            except Exception:
                logger.warning("终端清扫异常", exc_info=True)

    async def shutdown(self) -> None:
        if self._sweeper is not None:
            self._sweeper.cancel()
            self._sweeper = None
        for pid, t in list(self._terms.items()):
            try:
                await t.terminate()
            except Exception:
                logger.warning("终端关停异常 project=%s", pid, exc_info=True)
        self._terms.clear()
