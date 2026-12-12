"""CC jsonl 转录扫描:提取 token 用量记录(数据源唯一真相,含降级直连)。

目录布局:~/.claude/projects/<cwd 路径转义>/<sessionId>.jsonl;只认
`-work-pN` 结尾的项目目录(我们管理的工作区),其余项目不误扫。
同 message.id 多行(CC 流式每块一行)只计末行,免重复累计。
"""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from pathlib import Path

from domain.usage import UsageAggregates, UsageRecord, UsageTotal
from infrastructure.transcript_index import UsageIndex

_WORK_P = re.compile(r"-work-p\d+$")

# 2026-12-09 核心改造:全量扫描 → 增量索引。
#
# 旧实现每 60 秒把全部转录(实测 63 文件 268MB)逐行 json.loads 一遍,冷扫描
# 2.7 秒、缓存过期后首个请求 2.9 秒。现在解析结果进独立索引库
# (transcript_index.UsageIndex):每次只同步新增的字节(实测稳态 9ms),再从库里读。
# 签名与返回类型不变,调用方(routes 的三处 to_thread)无需改动。
#
# 索引库实例由组装根(main.py)创建并传入——本模块不自己读配置、不持有全局状态,
# 测试里传临时目录的库,不会碰到生产数据。索引库是派生数据:删掉 db 文件即重建。


def open_usage_index(db_path: Path) -> UsageIndex:
    """创建/打开用量索引库。组装根调用一次,把结果传给 scan_usage。"""
    return UsageIndex(Path(db_path))


def _existing_roots(projects_root: Path | Sequence[Path]) -> list[Path]:
    """单根或多根(本机转录 + 远端转录副本),只留存在的目录。"""
    roots = [projects_root] if isinstance(projects_root, (str, Path)) else list(projects_root)
    return [Path(r) for r in roots if Path(r).is_dir()]


def scan_usage(projects_root: Path | Sequence[Path], index: UsageIndex) -> list[UsageRecord]:
    """全部用量记录(每条 message.id 一行,已去重)。

    必须在 to_thread 里调用(现状如此):首次调用要全量建索引(秒级),
    之后每次只同步新增内容(毫秒级)。projects_root 不是目录 → 空列表。
    """
    roots = _existing_roots(projects_root)
    if not roots:
        return []
    index.sync(roots)
    return [
        UsageRecord(
            session_id=r["session_id"], project_key=r["project_key"], model=r["model"],
            ts=r["ts"], req_id=r["req_id"], input_tokens=r["input_tokens"],
            output_tokens=r["output_tokens"], cache_read=r["cache_read"],
            cache_creation=r["cache_creation"],
        )
        for r in index.usage_records()
    ]


# ---- 聚合下推(2026-12-09 二段) --------------------------------------------
# /api/usage 原来把全部记录(实测 1.45 万条)读回 Python,每项目/每模型各做一遍
# `[r for r in records if ...]` 过滤 + 逐条 fromisoformat 解析日桶——接口 ~270ms
# 里聚合占大头。本段把六类 GROUP BY 下推进 SQLite,Python 只做拼装。
#
# 口径对齐(与 domain.usage 的 Python 版逐字段相等,测试守着):
#   · 本地日 = UTC ts + tz 小时后取 date。SQL date(ts, '+8 hours') 与 Python
#     fromisoformat(...Z→+00:00)+timedelta 对 Z 结尾与裸 ISO 同值。
#   · 坏 ts(空串/解析失败)不进日桶、不进热力:SQL 侧 date() 得 NULL 被滤掉,
#     与 Python 的 except ValueError: continue 等价。substr 守卫再挡掉 SQLite
#     独有的「尤利安日数字串」等 fromisoformat 根本不认的形状,宁可少算不冒进。
#   · 已知分叉(线上数据为零,测试里专门断言):①ts 带显式时区偏移时,SQL 先归
#     UTC 再加 tz 是正确算法;旧 Python 是「偏移上再 +8」的双重平移。②不存在的
#     日历日(如 02-30)SQL 归一到次月,旧 Python 直接丢弃。两处都取 SQL 行为,
#     不复刻旧 bug。


# 只认形状像 ISO 日期的 ts(substr 守卫),date() 能不能真解析另判
_TS_OK = ("substr(ts,5,1)='-' AND substr(ts,8,1)='-' AND date(ts, ?) IS NOT NULL")
_Q_PROJECT = (
    "SELECT project_key AS k, COUNT(*) AS n, SUM(input_tokens) AS i, "
    "SUM(output_tokens) AS o, SUM(cache_read) AS cr, "
    "SUM(cache_creation) AS cc FROM usage_record GROUP BY project_key"
)
_Q_PROJECT_MODEL = (
    "SELECT project_key AS k, model AS m, COUNT(*) AS n "
    "FROM usage_record GROUP BY project_key, model"
)
_Q_PROJECT_DAY = (
    f"SELECT project_key AS k, date(ts, ?) AS d, SUM(input_tokens) AS i, "
    f"SUM(output_tokens) AS o, SUM(cache_read) AS cr, "
    f"SUM(cache_creation) AS cc FROM usage_record WHERE {_TS_OK} "
    "GROUP BY project_key, d"
)
_Q_SESSION = (
    "SELECT project_key AS k, session_id AS s, COUNT(*) AS n, "
    "(SUM(input_tokens)+SUM(output_tokens)+SUM(cache_read)"
    "+SUM(cache_creation)) AS t FROM usage_record "
    "GROUP BY project_key, session_id"
)
_Q_MODEL = (
    "SELECT model AS m, COUNT(*) AS n, SUM(input_tokens) AS i, "
    "SUM(output_tokens) AS o, SUM(cache_read) AS cr, "
    "SUM(cache_creation) AS cc FROM usage_record GROUP BY model"
)
_Q_MODEL_DAY = (
    f"SELECT model AS m, date(ts, ?) AS d, SUM(input_tokens) AS i, "
    f"SUM(output_tokens) AS o, SUM(cache_read) AS cr, "
    f"SUM(cache_creation) AS cc FROM usage_record WHERE {_TS_OK} "
    "GROUP BY model, d"
)
_Q_HEAT = (
    f"SELECT date(ts, ?) AS d, CAST(strftime('%H', ts, ?) AS INTEGER) AS h, "
    f"(SUM(input_tokens)+SUM(output_tokens)+SUM(cache_read)"
    f"+SUM(cache_creation)) AS t FROM usage_record WHERE {_TS_OK} "
    "GROUP BY d, h"
)


def _total(n: int, i: int, o: int, cr: int, cc: int) -> UsageTotal:
    t = UsageTotal()
    # UsageTotal.add 逐条加;这里 SUM 已经聚合完,直接落字段(不经 add 免得
    # requests 被记成 1)。models 由调用方另行拼。
    t.requests = n
    t.input_tokens = i
    t.output_tokens = o
    t.cache_read = cr
    t.cache_creation = cc
    return t


def usage_overview(
    projects_root: Path | Sequence[Path], index: UsageIndex, *, end: str, tz: int = 8,
    days: int = 30,
) -> UsageAggregates:
    """用量页全量聚合(SQL 下推版 scan_usage):先增量同步,再七条 GROUP BY,
    日桶就地填成缺日补零的连续序列。

    必须在 to_thread 里调用。end 是序列终点(本地日,如 2026-12-09)。
    等价基准 = scan_usage 的记录喂给 domain.usage 的 aggregate_by_project /
    daily_full / aggregate_by_session / aggregate_by_model / heatmap_cells,
    测试逐字段比对。
    """
    shift = f"+{tz} hours"
    by_project: dict[str, UsageTotal] = {}
    proj_day: dict[str, dict[str, tuple[int, int, int, int]]] = {}
    by_session: dict[str, dict[str, tuple[int, int]]] = {}
    by_model: dict[str, UsageTotal] = {}
    model_day: dict[str, dict[str, tuple[int, int, int, int]]] = {}
    heat: dict[tuple[str, int], int] = {}

    roots = _existing_roots(projects_root)
    if roots:
        index.sync(roots)
        # 七条 GROUP BY 同一条连接依次跑(每条自建连接的开销比查询本身大)
        q_proj, q_proj_model, q_proj_day, q_sess, q_model, q_model_day, q_heat = (
            index.query_many([
                (_Q_PROJECT, ()),
                (_Q_PROJECT_MODEL, ()),
                (_Q_PROJECT_DAY, (shift, shift)),
                (_Q_SESSION, ()),
                (_Q_MODEL, ()),
                (_Q_MODEL_DAY, (shift, shift)),
                (_Q_HEAT, (shift, shift, shift)),
            ]))
        for r in q_proj:
            by_project[r["k"]] = _total(r["n"], r["i"], r["o"], r["cr"], r["cc"])
        for r in q_proj_model:
            t = by_project.get(r["k"])
            if t is not None:  # 理论上恒在(同一张表两个 GROUP BY),防御性收口
                t.models[r["m"]] = r["n"]
        for r in q_proj_day:
            proj_day.setdefault(r["k"], {})[r["d"]] = (r["i"], r["o"], r["cr"], r["cc"])
        for r in q_sess:
            by_session.setdefault(r["k"], {})[r["s"]] = (r["n"], r["t"])
        for r in q_model:
            by_model[r["m"]] = _total(r["n"], r["i"], r["o"], r["cr"], r["cc"])
        # 参照口径:aggregate_by_model 的 UsageTotal.models 含自身计数(其 add
        # 按记录模型计数,单模型组里就是自己)。_usage_row 读这个字段,不能空。
        for m, t in by_model.items():
            t.models[m] = t.requests
        for r in q_model_day:
            model_day.setdefault(r["m"], {})[r["d"]] = (r["i"], r["o"], r["cr"], r["cc"])
        for r in q_heat:
            heat[(r["d"], r["h"])] = r["t"]

    grand = UsageTotal()
    for t in by_project.values():
        grand.requests += t.requests
        grand.input_tokens += t.input_tokens
        grand.output_tokens += t.output_tokens
        grand.cache_read += t.cache_read
        grand.cache_creation += t.cache_creation
    for m, t in by_model.items():
        grand.models[m] = t.requests
    return UsageAggregates(
        by_project=by_project,
        # 每个进了合计的键都必须给序列(全坏 ts 的项目=30 个零点),
        # 与 daily_full 的「缺日补零、恒 30 天」对齐——前端折线不缺轴
        by_project_day={k: fill_daily(proj_day.get(k, {}), end=end, days=days)
                        for k in by_project},
        by_session=by_session,
        by_model=by_model,
        by_model_day={m: fill_daily(model_day.get(m, {}), end=end, days=days)
                      for m in by_model},
        heat=heat, grand=grand,
    )


def fill_daily(
    buckets: dict[str, tuple[int, int, int, int]], *, end: str, days: int = 30,
) -> list[tuple[str, int, int, int, int]]:
    """稀疏日桶 → 连续序列(缺日补零):daily_full 的 SQL 版配套,口径一致。"""
    from datetime import datetime, timedelta

    out: list[tuple[str, int, int, int, int]] = []
    end_d = datetime.fromisoformat(end)
    for i in range(days - 1, -1, -1):
        d = str(end_d - timedelta(days=i))[:10]
        b = buckets.get(d, (0, 0, 0, 0))
        out.append((d, b[0], b[1], b[2], b[3]))
    return out


# ---- 旧的全量扫描(参照实现,不再是生产路径) -------------------------------
# 2026-12-09 核心改造后生产走上面的增量索引。这两段保留的唯一用途是当**等价性
# 闸门的对照基准**:test_transcript_index 用它在同一批转录上算一遍,要求新底座
# 逐条相等。改这里的解析口径 = 改「用量怎么算」的基准,要和新实现一起改。
# 不要删:删了就没人证明新实现和改造前算得一样。


def _scan_all(root: Path) -> list[UsageRecord]:
    if not root.is_dir():
        return []
    out: list[UsageRecord] = []
    for proj_dir in root.iterdir():
        if not proj_dir.is_dir() or not _WORK_P.search(proj_dir.name):
            continue
        project_key = proj_dir.name.rsplit("-work-", 1)[-1]  # pN
        for jf in proj_dir.glob("*.jsonl"):
            out.extend(_scan_file(jf, project_key))
    return out


def _scan_file(path: Path, project_key: str) -> list[UsageRecord]:
    """【参照实现】单会话文件全量扫描:同 message.id 取末行(ts 顺序即文件行序)。"""
    session_id = path.stem
    latest: dict[str, UsageRecord] = {}
    try:
        with path.open(encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue  # 残行容忍
                if d.get("type") != "assistant":
                    continue
                msg = d.get("message", {})
                usage = msg.get("usage")
                mid = msg.get("id")
                model = str(msg.get("model", ""))
                if not usage or not mid or model.startswith("<"):
                    continue  # 合成行(<synthetic>)非真实计费,不计
                latest[mid] = UsageRecord(
                    session_id=session_id,
                    project_key=project_key,
                    model=model,
                    ts=str(d.get("timestamp", "")),
                    req_id=str(mid),
                    input_tokens=int(usage.get("input_tokens", 0)),
                    output_tokens=int(usage.get("output_tokens", 0)),
                    cache_read=int(usage.get("cache_read_input_tokens", 0)),
                    cache_creation=int(
                        usage.get("cache_creation_input_tokens", 0)),
                )
    except OSError:
        return []
    return list(latest.values())
