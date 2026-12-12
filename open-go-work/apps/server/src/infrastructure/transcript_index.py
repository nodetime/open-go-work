"""转录增量索引(2026-12-09 核心改造):转录只追加,所以只读新增的部分。

背景:用量扫描每 60 秒把 ~/.claude/projects 下全部转录(实测 63 文件 268MB)
逐行 json.loads,冷扫描 2694ms。抽样一个 139.7MB 的会话:88% 的字节是
user(工具结果 40%)/ attachment(33%)/ api-request(12%)这些用量不需要的行。
问题不在并发——扫描本来就跑在线程里、没堵事件循环——而在于
①每次从零重读 ②把不需要的行也完整解析了。

三层,各自可单测:
  _prefilter        解析前的廉价预筛:只切行首一小段判断类型
  IncrementalReader 给定 (文件, 上次进度) → 新增记录;文件变小/被截断则全量重读
  UsageIndex        独立 SQLite:进度 + 用量记录。派生数据,删库即重建

进度以**字节偏移**记(不是行数):追加多少读多少。文件变小、或 mtime 回退,
视为被截断/轮转(rewind 的 truncate_before_nth_user 会真的截断转录),清空该文件
的记录从头重读——索引必须跟着事实源走,不能留着被截掉的那部分。

并发:单进程单写者(sync 持 threading.Lock 串行化);读操作不加锁,可并发。
SQLite 连接不跨线程复用:每次库访问自建连接、用完即关。
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# 预筛只看行首这么多字节。线上转录 type 字段在首个对象的前 ~130 字节内
# (parentUuid/isSidechain/userType/cwd/sessionId/version/gitBranch 之后);
# 留一倍余量。超长行(工具结果动辄几十 KB)因此不必被完整扫描。
PREFILTER_WINDOW = 256

# assistant 行行首的固定形状(实测前 ~70 字节内):message 对象的第一个键是 id。
# 不能按顶层 "type" 判断——它排在整个 message 之后,中位数在第 1248 字节。见 _prefilter。
_ASSISTANT_SIG = '"message":{"id":"'

# 只扫工作目录:与 usage.py 的 _WORK_P 同一规则(尾段 pN 是项目键)
_WORK_DIR = re.compile(r"-work-(p\d+)$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS file_progress (
    path        TEXT PRIMARY KEY,
    size        INTEGER NOT NULL,
    mtime_ns    INTEGER NOT NULL,
    offset      INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS usage_record (
    path            TEXT NOT NULL,
    req_id          TEXT NOT NULL,
    session_id      TEXT NOT NULL,
    project_key     TEXT NOT NULL,
    model           TEXT NOT NULL,
    ts              TEXT NOT NULL,
    input_tokens    INTEGER NOT NULL,
    output_tokens   INTEGER NOT NULL,
    cache_read      INTEGER NOT NULL,
    cache_creation  INTEGER NOT NULL,
    PRIMARY KEY (path, req_id)
);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON usage_record (ts);
CREATE INDEX IF NOT EXISTS idx_usage_project ON usage_record (project_key);
"""

_USAGE_FIELDS = (
    "req_id", "session_id", "project_key", "model", "ts",
    "input_tokens", "output_tokens", "cache_read", "cache_creation",
)


# ---------------------------------------------------------------- 预筛

def _prefilter(line: str, types: tuple[str, ...]) -> bool:
    """解析前判断这一行是否可能是目标类型之一。只看行首 PREFILTER_WINDOW 字节。

    **不能按 "type" 判断**——这是实测得出的(2026-12-09,线上 10 万行):转录行的
    顶层 `type` 字段排在整个 `message` 对象之后,而 message 里是完整的思考与工具
    调用内容,所以 assistant 行的 type 中位数在第 1248 字节、最远 37 万字节。
    按 type 预筛会漏掉绝大多数 assistant 行。

    可靠的依据是行首的固定形状(前 ~70 字节):
      assistant  {"parentUuid":…,"isSidechain":…,"message":{"id":"msg_…
      user       {"parentUuid":…,"isSidechain":…,"message":{"role":"user…
      attachment {"parentUuid":…,"isSidechain":…,"attachment":{…
      其他       {"type":"xxx",…            ← 这些类型的 type 就在最前面

    所以规则是两条取并集:行首有「"message":{"id":"」(assistant 的形状),
    或行首有「"type":"<目标类型>"」(兼容 type 靠前的写法,如流式分片与诊断行)。
    误放行只是多解析一行,不会出错;漏放行才是问题,所以宁可放宽。

    仍然是启发式:IncrementalReader 逐文件校验(_verify_prefilter),通过的文件
    才对后续新增内容信任预筛。
    """
    head = line[:PREFILTER_WINDOW]
    if _ASSISTANT_SIG in head:
        return True
    return any(f'"type":"{t}"' in head or f'"type": "{t}"' in head for t in types)


# ---------------------------------------------------------------- 进度

@dataclass(frozen=True)
class Progress:
    """一个文件读到哪了。size/mtime 用来判断「还是不是上次那个文件」。"""

    size: int
    mtime_ns: int
    offset: int


# ---------------------------------------------------------------- 增量读取

@dataclass(frozen=True)
class ReadResult:
    """一次增量读取的结果。

    full=True 表示这次是从文件开头读的(首次、或文件被截断/轮转)——调用方必须
    先清掉该文件的旧记录再写入,否则被截掉的那部分会留在索引里。
    """

    records: list[dict]
    progress: Progress
    full: bool


class IncrementalReader:
    """按字节偏移续读转录文件,只解析目标类型的行。"""

    def __init__(self, types: tuple[str, ...] = ("assistant",)) -> None:
        self.types = types
        self.parsed_lines = 0   # 真正 json.loads 的行数(测试用它证明没做无用功)
        # 预筛是启发式的,而它漏掉的行根本到不了解析那一步——所以「解析后回头
        # 核对」对已跳过的行是盲的。真正的保证靠逐文件校验(verify_against_full):
        # 一个文件首次读取时全量解析一遍、与预筛路径的结果比对,一致才对它此后
        # 的新增内容信任预筛;不一致就把这个文件标记为不信任,之后全量解析。
        # 代价是每个文件多付一次首次全量的钱(本来首次也要全量读,只多了解析)。
        # 宁可慢(等于现状),不可静默少算。
        self.trusted: set[str] = set()      # 预筛已校验可信的文件
        self.mistrust: set[str] = set()     # 预筛校验失败、须全量解析的文件

    def read_new(
        self, path: Path, *, since: Progress | None = None,
    ) -> ReadResult | None:
        """读 path 相对 since 的新增内容。文件已消失返回 None。

        since 为 None、或文件变小/mtime 回退(被截断、轮转)→ 从头读,full=True。
        """
        cur = _stat_of(path)
        if cur is None:
            return None
        start = 0
        if since is not None and cur.size >= since.size and cur.mtime_ns >= since.mtime_ns:
            start = since.offset
        with path.open("rb") as f:
            if start:
                f.seek(start)
            data = f.read()
        key = str(path)
        # 预筛只对「已校验可信、且本次不是从头读」的文件生效。首次读取(start==0)
        # 走校验路径:全量解析并比对,所以这一趟本身不用预筛。
        use_prefilter = key in self.trusted and key not in self.mistrust and start > 0
        out: list[dict] = []
        pos = 0
        while True:
            nl = data.find(b"\n", pos)
            if nl < 0:
                break   # 末尾没有 \n 的一行 = 还在写,留给下次
            line = data[pos:nl]
            pos = nl + 1
            if not line.strip():
                continue
            text = line.decode("utf-8", "replace")
            if use_prefilter and not _prefilter(text, self.types):
                continue
            self.parsed_lines += 1
            try:
                d = json.loads(text)
            except ValueError:
                continue
            if d.get("type") not in self.types:
                continue   # 预筛是启发式的,这里以解析结果为准
            rec = usage_of(d, path)
            if rec is not None:
                out.append(rec)
        if start == 0:
            self._verify_prefilter(key, data)
        return ReadResult(out, Progress(cur.size, cur.mtime_ns, start + pos), full=start == 0)

    def _verify_prefilter(self, key: str, data: bytes) -> None:
        """首次读到某文件时校验预筛:全量解析一遍,核对预筛会不会漏掉目标行。

        校验通过 → 此后对该文件的新增内容信任预筛;失败 → 永久全量解析。
        首次读取本来就是全量读,这里只多付解析的钱,不产生额外 IO。
        """
        missed = 0
        for line in data.split(b"\n"):
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") in self.types:
                text = line.decode("utf-8", "replace")
                if not _prefilter(text, self.types):
                    missed += 1
        # 注:校验这一遍的解析不计入 parsed_lines——那个指标只量产出记录的解析
        if missed:
            self.mistrust.add(key)
            self.trusted.discard(key)
        else:
            self.trusted.add(key)
            self.mistrust.discard(key)


def _stat_of(p: Path) -> Progress | None:
    """当前文件的 (大小, mtime);offset 先填满,由调用方覆盖成实际读到的位置。"""
    try:
        st = p.stat()
    except OSError:
        return None
    return Progress(st.st_size, st.st_mtime_ns, st.st_size)


# ---------------------------------------------------------------- 用量提取

def usage_of(d: dict, path: Path) -> dict | None:
    """assistant 行 → 用量记录;不是计费行(合成行、无 usage)返回 None。

    与被替换的 usage._scan_file 逐字段对齐:model 以 "<" 开头是 <synthetic> 合成行。
    """
    msg = d.get("message") or {}
    usage = msg.get("usage")
    mid = msg.get("id")
    model = str(msg.get("model", ""))
    if not usage or not mid or model.startswith("<"):
        return None
    return {
        "req_id": str(mid),
        "session_id": path.stem,
        "project_key": path.parent.name.rsplit("-work-", 1)[-1],
        "model": model,
        "ts": str(d.get("timestamp", "")),
        "input_tokens": _num(usage.get("input_tokens")),
        "output_tokens": _num(usage.get("output_tokens")),
        "cache_read": _num(usage.get("cache_read_input_tokens")),
        "cache_creation": _num(usage.get("cache_creation_input_tokens")),
    }


def _num(v: object) -> int:
    """用量字段转 int;None/缺失/脏值按 0(与旧实现 `int(x or 0)` 的容错一致)。

    显式按类型分派而不是 `int(v or 0)`:那样写 mypy 推不出 `v or 0` 的类型
    (报 call-overload),得加 ignore;分派写法既不需要 ignore,也更直白。
    """
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, (int, float)):
        return int(v)
    if isinstance(v, str):
        try:
            return int(v)
        except ValueError:
            return 0
    return 0


# ---------------------------------------------------------------- 索引库

class UsageIndex:
    """转录索引库:每个文件的读取进度 + 用量记录。派生数据,删库即重建。

    sync() 是入口,分三步:①读出库里的全部进度 ②逐文件增量读(不碰旧字节)
    ③一次性写库。连接每次自建、用完即关——SQLite 连接不跨线程复用。
    """

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.reader = IncrementalReader()
        # 单写者:sync 串行化。SQLite 的文件锁能保证不坏库,但拦不住两个线程
        # 读到同一份旧进度、各自全量读一遍——这把锁省的是重复的 IO 与解析。
        self._lock = threading.Lock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._run(lambda c: c.executescript(_SCHEMA))

    def _connect(self) -> sqlite3.Connection:
        """自建连接。`with` 只管事务提交;连接本身的关闭见 _run。"""
        c = sqlite3.connect(self.db_path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    def _run(self, fn):
        """在一条独占连接上跑 fn(连接 + 游标),返回它的结果。

        所有库访问都走这里:保证「一个线程一条连接、用完就关」,不依赖调用方记得关。
        """
        c = self._connect()
        try:
            with c:
                return fn(c)
        finally:
            c.close()

    # ---- 读 ----

    def progress_of(self, path: Path) -> Progress | None:
        def q(c: sqlite3.Connection) -> Progress | None:
            r = c.execute(
                "SELECT size, mtime_ns, offset FROM file_progress WHERE path=?",
                (str(path),)).fetchone()
            return Progress(r["size"], r["mtime_ns"], r["offset"]) if r else None
        return self._run(q)

    def _all_progress(self) -> dict[str, Progress]:
        def q(c: sqlite3.Connection) -> dict[str, Progress]:
            rows = c.execute(
                "SELECT path, size, mtime_ns, offset FROM file_progress").fetchall()
            return {r["path"]: Progress(r["size"], r["mtime_ns"], r["offset"]) for r in rows}
        return self._run(q)

    def usage_records(self) -> list[dict]:
        """全部用量记录(每条 message.id 一行,已是终值)。"""
        def q(c: sqlite3.Connection) -> list[dict]:
            rows = c.execute(
                "SELECT " + ", ".join(_USAGE_FIELDS) + " FROM usage_record").fetchall()
            return [dict(r) for r in rows]
        return self._run(q)

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        """任意只读 SQL(列名做键)。给聚合下推用——SQL 文本留在 usage.py
        (用量口径的单一出处),本类只管连接与执行。"""
        return self.query_many([(sql, params)])[0]

    def query_many(self, queries: list[tuple[str, tuple]]) -> list[list[dict]]:
        """一批只读 SQL 在同一条连接上依次执行。聚合下推一次要跑多条 GROUP BY,
        每条自建连接的开销(实测 7 条 ≈ 40ms)比查询本身还大,收进一条连接。"""
        def q(c: sqlite3.Connection) -> list[list[dict]]:
            out: list[list[dict]] = []
            for sql, params in queries:
                cur = c.execute(sql, params)
                cols = [d[0] for d in cur.description or []]
                out.append([dict(zip(cols, row, strict=True)) for row in cur.fetchall()])
            return out
        return self._run(q)

    # ---- 写 ----

    def sync(self, projects_root: Path | Sequence[Path]) -> None:
        """把根目录下所有工作目录的转录同步进库(增量)。串行执行,可从任意线程调。

        可传多个根(本机 ~/.claude/projects 与远端转录副本):必须一次同步全部,
        否则没扫到的那个根的文件会被当成「已删除」清掉。
        """
        roots = [Path(projects_root)] if isinstance(projects_root, (str, Path)) else [
            Path(r) for r in projects_root]
        with self._lock:
            self._sync_locked(roots)

    def _sync_locked(self, roots: list[Path]) -> None:
        """sync 的实现(调用方须已持锁)。读进度 → 增量读文件 → 一次性写库。"""
        progress = self._all_progress()

        # ② 逐文件增量读。只读文件、不碰库,可以先全部做完
        read: list[tuple[str, ReadResult]] = []
        for p in (f for root in roots for f in self._transcripts(root)):
            key = str(p)
            res = self.reader.read_new(p, since=progress.get(key))
            if res is not None:
                read.append((key, res))

        # ③ 一次性写库
        seen = {k for k, _ in read}
        gone = [k for k in progress if k not in seen]   # 文件被删:进度与记录一并清

        def w(c: sqlite3.Connection) -> None:
            for k in gone:
                c.execute("DELETE FROM usage_record WHERE path=?", (k,))
                c.execute("DELETE FROM file_progress WHERE path=?", (k,))
            for key, res in read:
                if res.full:
                    # 从头重读(首次/被截断):旧记录必须先清,否则被截掉的部分留在库里
                    c.execute("DELETE FROM usage_record WHERE path=?", (key,))
                c.executemany(
                    "INSERT OR REPLACE INTO usage_record (path, "
                    + ", ".join(_USAGE_FIELDS) + ") VALUES ("
                    + ", ".join("?" * (len(_USAGE_FIELDS) + 1)) + ")",
                    [(key, *(r[f] for f in _USAGE_FIELDS)) for r in res.records],
                )
                c.execute(
                    "INSERT OR REPLACE INTO file_progress (path, size, mtime_ns, offset) "
                    "VALUES (?, ?, ?, ?)",
                    (key, res.progress.size, res.progress.mtime_ns, res.progress.offset),
                )
        self._run(w)

    def _transcripts(self, root: Path) -> list[Path]:
        """工作目录(-work-pN)下的全部 .jsonl,路径排序保证行为确定。"""
        if not root.is_dir():
            return []
        out: list[Path] = []
        for d in sorted(root.iterdir()):
            if d.is_dir() and _WORK_DIR.search(d.name):
                out.extend(sorted(d.glob("*.jsonl")))
        return out
