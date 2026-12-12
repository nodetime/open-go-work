"""usage_overview(SQL 聚合下推)与 Python 参照实现的等价性闸门(2026-12-09 二段)。

/api/usage 的聚合从「记录回 Python,每项目/每模型各一遍过滤 + 逐条
fromisoformat」(实测接口 ~270ms)下推进 SQLite 七条 GROUP BY。等价基准 =
scan_usage 的记录喂给 domain.usage 的 aggregate_by_project / daily_full /
aggregate_by_session / aggregate_by_model / heatmap_cells——同一批数据两边
各算一遍,逐字段比对。改 SQL 口径必须连这里一起改。
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from domain.usage import (
    UsageRecord,
    aggregate_by_model,
    aggregate_by_project,
    aggregate_by_session,
    daily_full,
    heatmap_cells,
)
from infrastructure.usage import (
    fill_daily,
    open_usage_index,
    scan_usage,
    usage_overview,
)


def rec(sid: str, pkey: str, model: str, ts: str, inp: int, out: int,
        cr: int = 0, cc: int = 0) -> UsageRecord:
    return UsageRecord(session_id=sid, project_key=pkey, model=model, ts=ts,
                       req_id=f"{sid}-{pkey}-{model}-{ts}-{inp}-{out}-{cr}-{cc}",
                       input_tokens=inp, output_tokens=out, cache_read=cr,
                       cache_creation=cc)


def _write(root: Path, records: list[UsageRecord]) -> Path:
    for r in records:
        d = root / f"x-work-{r.project_key}"
        d.mkdir(parents=True, exist_ok=True)
        line = json.dumps({
            "type": "assistant",
            "message": {"id": r.req_id, "model": r.model, "usage": {
                "input_tokens": r.input_tokens, "output_tokens": r.output_tokens,
                "cache_read_input_tokens": r.cache_read,
                "cache_creation_input_tokens": r.cache_creation}},
            "timestamp": r.ts,
        }, ensure_ascii=False)
        (d / f"{r.session_id}.jsonl").open("a", encoding="utf-8").write(line + "\n")
    return root


def _reference(records: list[UsageRecord], end: str, tz: int = 8):
    """Python 参照:改造前 /api/usage 在路由里做的事,原样搬来当基准。"""
    by_project = aggregate_by_project(records)
    by_session = {k: {sid: (v.requests, v.total) for sid, v in
                      aggregate_by_session([r for r in records
                                            if r.project_key == k]).items()}
                  for k in by_project}
    by_model = aggregate_by_model(records)
    grand = {"requests": 0, "input_tokens": 0, "output_tokens": 0,
             "cache_read": 0, "cache_creation": 0, "models": {}}
    for t in by_project.values():
        grand["requests"] += t.requests
        grand["input_tokens"] += t.input_tokens
        grand["output_tokens"] += t.output_tokens
        grand["cache_read"] += t.cache_read
        grand["cache_creation"] += t.cache_creation
    for m, t in by_model.items():
        grand["models"][m] = t.requests
    return {
        "by_project": {k: (t.requests, t.input_tokens, t.output_tokens,
                           t.cache_read, t.cache_creation, dict(t.models))
                       for k, t in by_project.items()},
        "by_project_day": {k: daily_full([r for r in records
                                          if r.project_key == k],
                                         end=end, tz_shift=tz)
                           for k in by_project},
        "by_session": by_session,
        "by_model": {m: (t.requests, t.input_tokens, t.output_tokens,
                         t.cache_read, t.cache_creation, dict(t.models))
                     for m, t in by_model.items()},
        "by_model_day": {m: daily_full([r for r in records if r.model == m],
                                       end=end, tz_shift=tz)
                         for m in by_model},
        "heat": dict(heatmap_cells(records, tz_shift=tz)),
        "grand": grand,
    }


def _actual(root: Path, index, end: str, tz: int = 8):
    agg = usage_overview(root, index, end=end, tz=tz)
    return {
        "by_project": {k: (t.requests, t.input_tokens, t.output_tokens,
                           t.cache_read, t.cache_creation, dict(t.models))
                       for k, t in agg.by_project.items()},
        "by_project_day": agg.by_project_day,
        "by_session": agg.by_session,
        "by_model": {m: (t.requests, t.input_tokens, t.output_tokens,
                         t.cache_read, t.cache_creation, dict(t.models))
                     for m, t in agg.by_model.items()},
        "by_model_day": agg.by_model_day,
        "heat": dict(agg.heat),
        "grand": {"requests": agg.grand.requests,
                  "input_tokens": agg.grand.input_tokens,
                  "output_tokens": agg.grand.output_tokens,
                  "cache_read": agg.grand.cache_read,
                  "cache_creation": agg.grand.cache_creation,
                  "models": dict(agg.grand.models)},
    }


END = "2026-09-30"

CASES: dict[str, list[UsageRecord]] = {
    "基本混合": [
        # 15:30Z 与 16:30Z:+8 后跨日(23:30 / 次日 00:30),压日边界
        rec("s1", "p1", "glm-5.3", "2026-09-24T15:30:00Z", 100, 10, cr=1000),
        rec("s1", "p1", "glm-5.3", "2026-09-24T16:30:00Z", 300, 20, cr=700, cc=100),
        rec("s2", "p1", "glm-5.3-flash", "2026-09-24T03:00:00Z", 50, 5),
        rec("s3", "p2", "glm-5.3", "2026-09-29T07:59:59Z", 7, 1),
    ],
    "窗口外旧记录": [  # 远在 30 天窗口外:日序列全零,但合计/会话仍计
        rec("s1", "p1", "glm-5.3", "2025-01-01T00:00:00Z", 100, 10),
    ],
    "坏ts混合": [  # 坏 ts 不进日桶/热力,但合计/会话照计(旧口径如此)
        rec("s1", "p1", "glm-5.3", "", 100, 10),
        rec("s1", "p1", "glm-5.3", "垃圾", 200, 20),
        rec("s1", "p1", "glm-5.3", "2451545", 300, 30),  # SQLite 尤利安日形状
        rec("s1", "p1", "glm-5.3", "2026-13-45T99:99:99Z", 400, 40),
        rec("s2", "p1", "glm-5.3", "2026-09-24T15:30:00Z", 50, 5),
    ],
    "单条全零": [rec("only", "p1", "m", "2026-09-24T00:00:00Z", 0, 0)],
    "裸ISO无时区": [  # 无 Z/偏移:两侧都按 UTC 平移
        rec("s1", "p1", "glm-5.3", "2026-09-24T20:00:00", 10, 1),
    ],
}


@pytest.fixture(params=sorted(CASES), ids=sorted(CASES))
def built(tmp_path: Path, request):
    root = _write(tmp_path / "projects", CASES[request.param])
    index = open_usage_index(tmp_path / "idx.db")
    return root, index


def test_SQL聚合与Python参照逐字段相等(built):
    root, index = built
    records = scan_usage(root, index)
    got, want = _actual(root, index, END), _reference(records, END)
    assert got == want


def test_空目录_两侧同为空(tmp_path):
    index = open_usage_index(tmp_path / "idx.db")
    assert _actual(tmp_path / "none", index, END) == _reference([], END)


def test_显式时区偏移的ts_取正确平移不复刻旧bug(tmp_path):
    """已知分叉,专门断言:ts 带 +08:00 偏移时,SQL 先归 UTC 再 +8(正确);
    旧 Python 是「偏移上再 +8」的双重平移(会把 20:00+08:00 记到次日)。
    线上 14558/14558 条 ts 全是 ISO+Z,此形状为零——这里取正确行为。"""
    root = _write(tmp_path / "projects", [
        rec("s1", "p1", "glm-5.3", "2026-09-24T20:00:00+08:00", 10, 1)])
    index = open_usage_index(tmp_path / "idx.db")
    agg = usage_overview(root, index, end=END)
    day = [d for d, i, o, cr, cc in agg.by_project_day["p1"] if i == 10]
    assert day == ["2026-09-24"]  # 20:00+08:00 = 12:00Z,+8 仍是 24 日
    assert agg.heat == {("2026-09-24", 20): 11}


def test_不存在的日历日_滚入次月而不丢弃(tmp_path):
    """已知分叉之二:2026-02-30 这种不存在的日期,SQLite 归一到 2026-03-02,
    旧 Python 直接丢弃(合计两侧都计,只是日桶归属不同)。线上无此形状,
    取 SQL 的确定性归一,断言在此防止无意漂移。"""
    root = _write(tmp_path / "projects", [
        rec("s1", "p1", "glm-5.3", "2026-02-28T10:00:00Z", 1, 0),
        rec("s1", "p1", "glm-5.3", "2026-02-30T10:00:00Z", 2, 0)])
    index = open_usage_index(tmp_path / "idx.db")
    agg = usage_overview(root, index, end="2026-03-05")
    assert agg.by_project["p1"].requests == 2  # 合计照计
    # 02-28 正常归 28 日;02-30 被 SQLite 归一到 03-02
    days = {d: i for d, i, *_ in agg.by_project_day["p1"] if i}
    assert days == {"2026-02-28": 1, "2026-03-02": 2}


def test_日序列_缺日补零且恒三十天(tmp_path):
    root = _write(tmp_path / "projects", [
        rec("s1", "p1", "glm-5.3", "2026-09-24T15:30:00Z", 100, 10)])
    index = open_usage_index(tmp_path / "idx.db")
    series = usage_overview(root, index, end=END).by_project_day["p1"]
    assert len(series) == 30
    assert series[0][0] == "2026-09-01" and series[-1][0] == END
    nonzero = [(d, i, o, cr, cc) for d, i, o, cr, cc in series if i]
    assert nonzero == [("2026-09-24", 100, 10, 0, 0)]  # +8 后仍是 24 日 23:30


def test_fill_daily_窗口与补零():
    out = fill_daily({"2026-09-29": (1, 2, 3, 4)}, end="2026-09-30", days=5)
    assert out == [
        ("2026-09-26", 0, 0, 0, 0), ("2026-09-27", 0, 0, 0, 0),
        ("2026-09-28", 0, 0, 0, 0), ("2026-09-29", 1, 2, 3, 4),
        ("2026-09-30", 0, 0, 0, 0),
    ]


def test_线上转录_SQL聚合与Python参照逐字段相等(tmp_path):
    """真实数据闸门:预筛的教训(合成数据验不出格式差异)同样适用于聚合。"""
    root = Path.home() / ".claude" / "projects"
    if not root.is_dir() or not list(root.glob("*-work-p*/*.jsonl")):
        pytest.skip("本机没有转录")
    index = open_usage_index(tmp_path / "idx.db")  # 独立临时库,不碰生产索引
    records = scan_usage(root, index)
    if not records:
        pytest.skip("转录里没有用量记录")
    end = str(datetime.now(UTC) + timedelta(hours=8))[:10]

    # 两边比的必须是同一份快照。usage_overview 会先增量同步再聚合,而这台机器上转录
    # 随时在写(在生产机上跑测试时,跑测试的会话自己就在写)——两次同步之间多出来的
    # 记录会让 SQL 侧比参照多。那是用例的竞态,不是聚合的错(2026-12-12 实报:全量里
    # 偶发失败、单跑必过;临时目录里追加一行即可稳定复现)。第一次同步已把全部记录
    # 入库,这里按住第二次同步。usage_overview 自己的同步路径由合成数据用例覆盖。
    def _already_synced(_roots):
        return None

    index.sync = _already_synced
    assert _actual(root, index, end) == _reference(records, end)
