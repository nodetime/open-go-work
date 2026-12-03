"""ADR-015 项目终端:PTY 会话与回收策略(2026-12-03)。

覆盖:启动回显/窗口尺寸生效/同项目复用/跨项目隔离/双订阅广播/
环形缓冲重放/exit 收尾/闲置回收/有前台进程不回收/按会话杀干净/
自然退出后 sweep 摘除/terminate 发退出哨兵/并发 acquire 互斥。
测试 shell 用 --norc 起得快;生产链路(bash -l 登录 shell 全 env)
由本文件末尾的冒烟用例覆盖。
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from infrastructure.pty_terminal import PtyTerminal, TerminalManager


def _fast_term(cwd: Path, **kw) -> PtyTerminal:
    """快起终端:norc/无 profile、极简 env(PS1 固定,输出可断言)。"""
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(cwd),
        "TERM": "dumb",
        "PS1": "$ ",
    }
    return PtyTerminal(
        str(cwd), shell_args=("--norc", "--noprofile", "-i"), env=env, **kw)


async def _until(q: asyncio.Queue, needle: str, timeout: float = 5.0) -> str:
    """拼订阅输出直到含 needle(超时抛 AssertionError 带已收内容)。"""
    got = ""
    deadline = asyncio.get_running_loop().time() + timeout
    while needle not in got:
        remain = deadline - asyncio.get_running_loop().time()
        assert remain > 0, f"等「{needle}」超时,已收:{got!r}"
        got += await asyncio.wait_for(q.get(), remain)
    return got


class TestPtyTerminal:
    async def test_启动_输入命令输出回来(self, tmp_path: Path):
        t = _fast_term(tmp_path)
        await t.start()
        q = t.subscribe()
        try:
            t.write("echo __OGW_OK__\r")
            out = await _until(q, "__OGW_OK__")
            assert "OGW_OK" in out
        finally:
            await t.terminate()

    async def test_resize_窗口尺寸生效(self, tmp_path: Path):
        t = _fast_term(tmp_path)
        await t.start()
        q = t.subscribe()
        try:
            t.resize(31, 111)
            t.write("stty size\r")
            out = await _until(q, "31 111")
            assert "31 111" in out
        finally:
            await t.terminate()

    async def test_exit_等待退出码(self, tmp_path: Path):
        t = _fast_term(tmp_path)
        await t.start()
        q = t.subscribe()
        t.write("exit\r")
        assert await asyncio.wait_for(t.wait(), 5) == 0
        assert t.is_alive() is False
        t.unsubscribe(q)

    async def test_双订阅_同段输出广播(self, tmp_path: Path):
        t = _fast_term(tmp_path)
        await t.start()
        q1, q2 = t.subscribe(), t.subscribe()
        try:
            t.write("echo __BROADCAST__\r")
            await _until(q1, "__BROADCAST__")
            await _until(q2, "__BROADCAST__")
        finally:
            await t.terminate()

    async def test_环形缓冲_replay只留尾部(self, tmp_path: Path):
        t = _fast_term(tmp_path, scrollback_bytes=2048)
        await t.start()
        q = t.subscribe()
        try:
            for i in range(100):  # 每条「回显+结果+提示符」~36B,总量 ~3.6KB 远超 2KB 缓冲
                t.write(f"echo __LINE_{i:03d}__\r")
                await _until(q, f"LINE_{i:03d}")
            replay = t.replay()
            assert len(replay.encode()) <= 2048 + 512  # 上限 + 单帧余量
            assert "LINE_000" not in replay  # 头部已滚出
            assert "LINE_099" in replay  # 尾部还在
        finally:
            await t.terminate()

    async def test_terminate_按会话杀干净_后台job不留活(self, tmp_path: Path):
        """回收红线:killpg 杀不到 bash 的后台 job(独立 pgid 同会话),
        必须按 SID 扫杀——sleep 300 & 这种也要清。"""
        t = _fast_term(tmp_path)
        await t.start()
        q = t.subscribe()
        t.write("sleep 300 &\r")
        await _until(q, "&")  # 回显里出现后台标记即已提交
        await t.terminate()
        # 会话内不应再有任何活进程(bash/sleep 全灭)
        leftovers = _session_procs(t.session_id)
        assert leftovers == [], f"会话残留:{leftovers}"

    async def test_前台进程判定_跑命令时为真(self, tmp_path: Path):
        t = _fast_term(tmp_path)
        await t.start()
        q = t.subscribe()
        try:
            assert t.has_foreground() is False  # 提示符空闲
            t.write("sleep 3\r")
            await _until(q, "sleep 3")
            await asyncio.sleep(0.3)  # 给 bash 一拍把前台组切过去
            assert t.has_foreground() is True
        finally:
            await t.terminate()

    async def test_terminate_订阅者收到退出哨兵(self, tmp_path: Path):
        """评审 S1 防回归:terminate 不抢跑吞哨兵——订阅队列 drain 到空串。"""
        t = _fast_term(tmp_path)
        await t.start()
        q = t.subscribe()
        await t.terminate()
        deadline = asyncio.get_running_loop().time() + 2.0
        while True:
            remain = deadline - asyncio.get_running_loop().time()
            assert remain > 0, "等退出哨兵超时"
            if await asyncio.wait_for(q.get(), remain) == "":
                return  # 空串 = 流终止哨兵

    async def test_自然退出后_sweep摘除死终端不打断(self, tmp_path: Path):
        """评审 B2 防回归:exit 后死终端由 sweep 摘除,且不影响后续项目。"""
        m = TerminalManager(term_factory=_fast_term)
        t = await m.acquire(1, str(tmp_path), 24, 80)
        t.write("exit\r")
        await asyncio.wait_for(t.wait(), 5)
        # 再放一个活终端:死条目若打断 sweep,这个永远轮不到
        (tmp_path / "p2").mkdir()
        t2 = await m.acquire(2, str(tmp_path / "p2"), 24, 80)
        t2.subscribe()
        assert await m.sweep() >= 1  # 摘掉死终端,无异常
        assert m.get(1) is None and m.get(2) is t2
        await m.shutdown()

    async def test_生产链路_登录shell冒烟(self, tmp_path: Path):
        """S6:bash -l 全 env(生产默认形态,非 --norc 快工厂)。"""
        t = PtyTerminal(str(tmp_path))  # 默认: -l + 完整 env 继承
        await t.start()
        q = t.subscribe()
        try:
            t.write("echo __LOGIN_OK__\r")
            await _until(q, "__LOGIN_OK__", timeout=15)  # 登录 shell 首响应慢
            assert "xterm" in t._env.get("TERM", "")  # env 继承链路在位
        finally:
            await t.terminate()


def _session_procs(sid: int) -> list[int]:
    """该会话 id 下仍活着的进程(pid 列表);/proc 不在的机器返回空。

    字段:去掉 pid/comm 后 [0]=state [1]=ppid [2]=pgrp [3]=session——
    用 session(不是 pgrp:bash 的 job 各有独立组,只有 SID 全覆盖)。
    """
    out: list[int] = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat") as f:
                fields = f.read().rsplit(")", 1)[1].split()
            if int(fields[3]) == sid:
                out.append(int(name))
        except (OSError, IndexError, ValueError):
            continue
    return out


class TestTerminalManager:
    async def test_同项目复用_跨项目隔离(self, tmp_path: Path):
        (tmp_path / "other").mkdir()
        m = TerminalManager()
        a1 = await m.acquire(1, str(tmp_path), 24, 80)
        a2 = await m.acquire(1, str(tmp_path), 24, 80)
        assert a1 is a2
        b = await m.acquire(2, str(tmp_path / "other"), 24, 80)
        assert b is not a1
        await m.shutdown()

    async def test_闲置回收_无订阅无前台才收(self, tmp_path: Path):
        m = TerminalManager(idle_sec=0.2, term_factory=_fast_term)
        t = await m.acquire(1, str(tmp_path), 24, 80)
        t.write("true\r")  # 有过活动
        await asyncio.sleep(0.5)
        n = await m.sweep()
        assert n == 1 and m.get(1) is None

    async def test_有前台进程_闲置也不回收(self, tmp_path: Path):
        m = TerminalManager(idle_sec=0.2, term_factory=_fast_term)
        t = await m.acquire(1, str(tmp_path), 24, 80)
        q = t.subscribe()
        t.write("sleep 2\r")
        await _until(q, "sleep 2")
        await asyncio.sleep(0.5)
        assert await m.sweep() == 0
        assert m.get(1) is t
        await m.shutdown()

    async def test_有订阅者_闲置也不回收(self, tmp_path: Path):
        """人还看着(连接挂着)不收;订阅清空后才进入闲置计时。"""
        m = TerminalManager(idle_sec=0.2, term_factory=_fast_term)
        t = await m.acquire(1, str(tmp_path), 24, 80)
        q = t.subscribe()
        await asyncio.sleep(0.5)
        assert await m.sweep() == 0
        t.unsubscribe(q)
        await asyncio.sleep(0.5)
        assert await m.sweep() == 1
        await m.shutdown()

    async def test_关停_全部收口(self, tmp_path: Path):
        m = TerminalManager(term_factory=_fast_term)
        t = await m.acquire(1, str(tmp_path), 24, 80)
        await m.shutdown()
        assert t.is_alive() is False and m.get(1) is None

    async def test_并发acquire_同项目同一终端(self, tmp_path: Path):
        """评审 S3 防回归:死的窗口里并发两连接,只起一个 bash。"""
        m = TerminalManager(term_factory=_fast_term)
        t1 = await m.acquire(1, str(tmp_path), 24, 80)
        t1.write("exit\r")
        await asyncio.wait_for(t1.wait(), 5)  # 制造「刚死」窗口
        a, b = await asyncio.gather(
            m.acquire(1, str(tmp_path), 24, 80),
            m.acquire(1, str(tmp_path), 24, 80),
        )
        assert a is b  # 锁互斥:后起者复用,先起者不脱离管理
        assert m.get(1) is a
        await m.shutdown()
