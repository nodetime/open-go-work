"""CC 进程树资源采样(D1 口径):/proc 解析、树归队、CPU 双窗差分。

读函数可注入:单测不碰真 /proc。
"""
from infrastructure.cc_resources import sample_tree, tree_pids


def _mkstat(pid, comm, ppid, utime, stime, rss_pages):
    # /proc/<pid>/stat:pid (comm) state ppid … utime stime … rss(页)
    # 真实 stat 布局:(comm) 后 tail[0]=state … tail[11]=utime tail[12]=stime
    # … tail[21]=rss(页)。中间 filler 数量必须精确对位。
    tail = (["S", str(ppid)] + ["0"] * 9 + [str(utime), str(stime)]
            + ["0"] * 6 + ["1", "999999"] + [str(rss_pages)] + ["0"] * 8)
    return f"{pid} ({comm}) " + " ".join(tail) + "\n"


class _FakeProc:
    """pid -> stat 行;可中途「进程消失」(KeyError 模拟退出)。"""

    def __init__(self, table: dict[int, str]):
        self.table = table

    def __call__(self, pid: int):
        return self.table.get(pid)


def test_树归队_只含后代_孤儿子进程消失不炸():
    tbl = {
        1: _mkstat(1, "claude", 0, 100, 100, 50000),
        2: _mkstat(2, "bash", 1, 10, 10, 3000),
        3: _mkstat(3, "node", 2, 5, 5, 40000),
        9: _mkstat(9, "别人家的", 0, 1, 1, 1),
    }
    assert tree_pids(1, _FakeProc(tbl)) == [1, 2, 3]
    del tbl[2]  # bash 中途退出
    assert tree_pids(1, _FakeProc(tbl)) == [1]  # 孤儿 node 不再归队,不抛


def test_采样_CPU差分内存累加_子进程排行():
    def tbl(ut1, ut2):
        return {
            1: _mkstat(1, "claude", 0, ut1, 0, 50000),
            2: _mkstat(2, "bash", 1, ut2, 0, 3000),
            9: _mkstat(9, "无关", 0, 999, 999, 999),
        }
    r = sample_tree(1, window=1.0,
                    reader=_FakeProc(tbl(1000, 100)),
                    reader2=_FakeProc(tbl(1100, 180)))
    assert abs(r["cpu_pct"] - 180.0) < 1e-6  # 180 jiffies/s ÷ 100ticks x 100% = 180%
    # 实现保留 1 位小数
    assert abs(r["rss_mb"] - (50000 * 4096 / 2**20 + 3000 * 4096 / 2**20)) < 0.05
    assert [p["cmd"] for p in r["procs"]] == ["claude", "bash"]  # cpu 降序
    assert r["procs"][0]["pid"] == 1 and r["procs"][1]["cpu"] > r["procs"][0]["cpu"] * 0.5


def test_根进程不存在_返回空态():
    r = sample_tree(99999, reader=lambda pid: None)
    assert r == {"cpu_pct": 0.0, "rss_mb": 0.0, "procs": []}

