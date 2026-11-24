"""CC 进程树资源采样(会话资源监测 D1 口径):/proc 直读,零新依赖。

「当前会话的资源」= 该会话长驻 CC 进程及其子进程树(bash/node 都是
它生的)。CPU 用双窗 jiffies 差分,内存 RSS 按树累加;读函数可注入,
单测不碰真 /proc。
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable

Reader = Callable[[int], "str | None"]


def _clk_tck() -> int:
    try:
        return os.sysconf("SC_CLK_TCK")
    except (ValueError, AttributeError):
        return 100


def _page_size() -> int:
    try:
        return os.sysconf("SC_PAGE_SIZE")
    except (ValueError, AttributeError):
        return 4096


_CLK = _clk_tck()
_PAGE = _page_size()


def _real_reader(pid: int) -> str | None:
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as f:
            return f.read()
    except OSError:
        return None


def _parse(stat_line: str) -> tuple[int, int, int, int] | None:
    """stat → (ppid, utime+stime, rss_pages)。comm 可含空格,从末个 ) 切。"""
    try:
        tail = stat_line[stat_line.rindex(")") + 2:].split()
        ppid = int(tail[1])
        cpu_j = int(tail[11]) + int(tail[12])  # utime stime
        rss_pages = int(tail[21])
        return ppid, cpu_j, rss_pages, 0
    except (ValueError, IndexError):
        return None


def _snapshot(pids: list[int], reader: Reader) -> dict[int, tuple[int, int, str]]:
    """{pid: (cpu_jiffies, rss_pages, comm)};进程消失则缺席。"""
    out: dict[int, tuple[int, int, str]] = {}
    for pid in pids:
        line = reader(pid)
        if line is None:
            continue
        parsed = _parse(line)
        if parsed is None:
            continue
        comm = line[line.index("(") + 1:line.rindex(")")]
        out[pid] = (parsed[1], parsed[2], comm)
    return out


def tree_pids(root: int, reader: Reader = _real_reader) -> list[int]:
    """全表扫 ppid,BFS 归队 root 的后代;父先退的孤儿不追(树语义)。"""
    children: dict[int, list[int]] = {}
    for pid in _all_pids():
        line = reader(pid)
        if line is None:
            continue
        parsed = _parse(line)
        if parsed is not None:
            children.setdefault(parsed[0], []).append(pid)
    out, queue = [root], [root]
    while queue:
        cur = queue.pop(0)
        kids = children.get(cur, [])
        queue.extend(kids)
        out.extend(kids)
    return out


def _all_pids() -> list[int]:
    try:
        return [int(p) for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return []


def sample_tree(
    root: int, *, window: float = 0.12, reader: Reader = _real_reader,
    reader2: Reader | None = None,
) -> dict:
    """双窗采样 → {cpu_pct, rss_mb, procs:[{pid,cmd,cpu,mem_mb}]}(cpu 降序)。

    reader2 为第二窗读函数(测试注入差分数据用),缺省同 reader。
    """
    if reader(root) is None:
        return {"cpu_pct": 0.0, "rss_mb": 0.0, "procs": []}
    pids = tree_pids(root, reader)
    a = _snapshot(pids, reader)
    time.sleep(window)
    b = _snapshot(pids, reader2 or reader)

    procs: list[dict] = []
    cpu_total = 0.0
    rss_total_mb = 0.0
    for pid, (cj, rss, comm) in b.items():
        d = max(0, cj - a.get(pid, (cj, 0, ""))[0])
        cpu = d / _CLK / window * 100.0
        mem_mb = rss * _PAGE / 2**20
        cpu_total += cpu
        rss_total_mb += mem_mb
        procs.append({"pid": pid, "cmd": comm[:32], "cpu": round(cpu, 1),
                      "mem_mb": round(mem_mb, 1)})
    procs.sort(key=lambda p: -p["cpu"])
    return {"cpu_pct": round(cpu_total, 1), "rss_mb": round(rss_total_mb, 1),
            "procs": procs[:12]}


# ---------------------------------------------------------------- 会话级缓存
# 空闲态展示「最近值」:进程内 ring(32 条/会话),不建表——资源监测是
# 观察面不是审计面,重启丢失可接受。
_LAST: dict[str, dict] = {}
_RING = 32


def remember(cc_sid: str, data: dict) -> None:
    hist = _LAST.setdefault(cc_sid, {"ring": []})
    ring = hist.setdefault("ring", [])
    ring.append(data)
    del ring[:-_RING]
    hist["last"] = data


def last_sample(cc_sid: str) -> dict | None:
    return _LAST.get(cc_sid, {}).get("last")
