"""usage 采集用例:CC jsonl 转录 → token 消耗记录 → 聚合(项目/会话/上下文)。

数据源口径:assistant 行的 message.usage(API 计费口径);同一 message.id
多行(CC 流式每块一行)只计末行,免重复累计;user/attachment 等行跳过。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import infrastructure.usage as usage_mod
from domain.usage import UsageRecord, aggregate_by_project, context_of
from infrastructure.usage import open_usage_index

_scan = usage_mod.scan_usage


@pytest.fixture(autouse=True)
def _index(tmp_path: Path, monkeypatch):
    """2026-12-09 起 scan_usage 需要一个索引库(由组装根注入)。

    每个用例各自一个临时库,自动注入——测试体里的 scan_usage(root) 原样不动,
    断言一字未改:这里验的是行为(去重、聚合、不误扫、合成行不计费),行为没变。"""
    idx = open_usage_index(tmp_path / "transcript_index.db")
    monkeypatch.setattr(usage_mod, "scan_usage", lambda root: _scan(root, idx))
    yield


def write_jsonl(path: Path, lines: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for ln in lines:
            f.write(json.dumps(ln, ensure_ascii=False) + "\n")


def assistant(sid: str, msg_id: str, model: str, ts: str, **usage) -> dict:
    return {
        "type": "assistant", "sessionId": sid, "timestamp": ts,
        "message": {"id": msg_id, "role": "assistant", "model": model, "usage": {
            "input_tokens": usage.get("inp", 0),
            "output_tokens": usage.get("out", 0),
            "cache_read_input_tokens": usage.get("cr", 0),
            "cache_creation_input_tokens": usage.get("cc", 0),
        }},
    }


def _projects_root(tmp_path: Path) -> Path:
    """仿 ~/.claude/projects 目录布局:项目目录名 = cwd 路径转义(-work-pN 结尾)。"""
    return tmp_path / "projects"


def test_扫描提取usage_同message去重取末行(tmp_path):
    root = _projects_root(tmp_path)
    write_jsonl(root / "-home-admin-x-work-p1" / "s1.jsonl", [
        {"type": "user", "sessionId": "s1", "message": {"role": "user"}},
        assistant("s1", "m1", "glm-5.3", "2026-09-24T01:00:00Z", inp=100, out=10, cr=50, cc=5),
        assistant("s1", "m1", "glm-5.3", "2026-09-24T01:00:01Z", inp=100, out=40, cr=50, cc=5),
        assistant("s1", "m2", "glm-5.3-flash", "2026-09-24T02:00:00Z", inp=200, out=20),
    ])
    recs = usage_mod.scan_usage(root)
    assert len(recs) == 2  # m1 两行只计一行
    m1 = next(r for r in recs if r.req_id == "m1")
    assert m1.output_tokens == 40  # 取末行(流式最终值)
    assert m1.project_key == "p1" and m1.session_id == "s1"
    assert m1.model == "glm-5.3"


def test_多项目多会话聚合(tmp_path):
    root = _projects_root(tmp_path)
    write_jsonl(root / "-home-admin-x-work-p1" / "s1.jsonl", [
        assistant("s1", "a", "glm-5.3", "2026-09-24T01:00:00Z", inp=100, out=10, cr=1000),
    ])
    write_jsonl(root / "-home-admin-x-work-p1" / "s2.jsonl", [
        assistant("s2", "b", "glm-5.3", "2026-09-24T02:00:00Z", inp=50, out=5, cc=200),
    ])
    write_jsonl(root / "-home-admin-x-work-p2" / "s3.jsonl", [
        assistant("s3", "c", "glm-5.3-flash", "2026-09-24T03:00:00Z", inp=10, out=1),
    ])
    recs = usage_mod.scan_usage(root)
    by_proj = aggregate_by_project(recs)
    assert set(by_proj) == {"p1", "p2"}
    p1 = by_proj["p1"]
    assert p1.requests == 2 and p1.input_tokens == 150 and p1.output_tokens == 15
    assert p1.cache_read == 1000 and p1.cache_creation == 200
    assert p1.models == {"glm-5.3": 2}
    assert by_proj["p2"].models == {"glm-5.3-flash": 1}


def test_上下文占用取该会话最末一条(tmp_path):
    root = _projects_root(tmp_path)
    write_jsonl(root / "-home-admin-x-work-p1" / "s1.jsonl", [
        assistant("s1", "old", "glm-5.3", "2026-09-24T01:00:00Z", inp=100, out=10, cr=50),
        assistant("s1", "new", "glm-5.3", "2026-09-24T09:00:00Z", inp=300, out=20, cr=700, cc=100),
    ])
    recs = usage_mod.scan_usage(root)
    ctx = context_of(recs, "s1")
    assert ctx == 300 + 700 + 100  # 最末请求的 input+cache_read+cache_creation ≈ 上下文
    assert context_of(recs, "nobody") == 0


def test_非work目录与其他项目不误扫(tmp_path):
    root = _projects_root(tmp_path)
    write_jsonl(root / "-home-admin-somethingelse" / "s9.jsonl", [
        assistant("s9", "x", "m", "2026-09-24T01:00:00Z", inp=1, out=1),
    ])
    assert usage_mod.scan_usage(root) == []


def test_合成行不计费(tmp_path):
    root = _projects_root(tmp_path)
    write_jsonl(root / "-home-admin-x-work-p1" / "s1.jsonl", [
        assistant("s1", "syn", "<synthetic>", "2026-09-24T01:00:00Z", inp=999),
        assistant("s1", "real", "glm-5.3", "2026-09-24T02:00:00Z", inp=10),
    ])
    recs = usage_mod.scan_usage(root)
    assert [r.model for r in recs] == ["glm-5.3"]


def test_每日序列补零连续():
    from domain.usage import daily_series
    recs = [
        rec_of("2026-09-22T10:00:00Z", 100),
        rec_of("2026-09-24T10:00:00Z", 50),
    ]
    days = daily_series(recs, end="2026-09-24", days=3)
    assert days == [("2026-09-22", 100), ("2026-09-23", 0), ("2026-09-24", 50)]


def test_热力气泡_天乘小时():
    from domain.usage import heatmap_cells
    recs = [rec_of("2026-09-24T01:30:00Z", 10), rec_of("2026-09-24T01:59:00Z", 5),
            rec_of("2026-09-24T16:00:00Z", 7)]
    cells = heatmap_cells(recs, tz_shift=8)
    assert cells[("2026-09-24", 9)] == 15   # UTC 1 点段 → 本地 9 点段累加
    assert cells[("2026-09-25", 0)] == 7    # UTC 16 + 8 = 24 → 次日 0 点
    assert ("2026-09-24", 8) not in cells


def rec_of(ts: str, total: int) -> UsageRecord:
    return UsageRecord(session_id="s", project_key="p1", model="m", ts=ts,
                       req_id=ts, input_tokens=total, output_tokens=0,
                       cache_read=0, cache_creation=0)


def test_会话维度聚合():
    from domain.usage import aggregate_by_session
    recs = [
        rec_of("2026-09-24T01:00:00Z", 10),
        UsageRecord(session_id="s2", project_key="p1", model="m",
                    ts="2026-09-24T02:00:00Z", req_id="r2",
                    input_tokens=5, output_tokens=1, cache_read=0, cache_creation=0),
    ]
    by = aggregate_by_session(recs)
    assert set(by) == {"s", "s2"} and by["s"].input_tokens == 10


def test_每日多维序列_四维各自累计():
    from domain.usage import daily_full
    recs = [
        UsageRecord(session_id="s", project_key="p1", model="m",
                    ts="2026-09-24T01:00:00Z", req_id="a",
                    input_tokens=100, output_tokens=10, cache_read=50, cache_creation=5),
        UsageRecord(session_id="s", project_key="p1", model="m",
                    ts="2026-09-24T05:00:00Z", req_id="b",
                    input_tokens=1, output_tokens=2, cache_read=3, cache_creation=4),
    ]
    days = daily_full(recs, end="2026-09-24", days=2)
    assert days[0] == ("2026-09-23", 0, 0, 0, 0)  # 缺日补零
    d, inp, out, cr, cc = days[1]
    assert (d, inp, out, cr, cc) == ("2026-09-24", 101, 12, 53, 9)


def test_模型窗口映射_命中与默认():
    from domain.usage import model_window
    assert model_window("GLM-4.5-Air") == 128_000  # 小写包含匹配命中
    assert model_window("glm-5.3") == 1_000_000  # glm-5 系百万(用户实情 12-05)
    assert model_window("glm-4.6-flash") == 200_000
    assert model_window("") == 1_000_000  # 无模型走默认档(全系 glm-5.3+)


def test_模型维度聚合():
    """2026-12-06 用量细化:按 model 分组,各组四维与请求数独立累计。"""
    from domain.usage import aggregate_by_model
    recs = [
        UsageRecord(session_id="s", project_key="p1", model="glm-5.3",
                    ts="2026-12-06T01:00:00Z", req_id="a",
                    input_tokens=100, output_tokens=10, cache_read=0, cache_creation=0),
        UsageRecord(session_id="s", project_key="p1", model="deepseek-flash",
                    ts="2026-12-06T02:00:00Z", req_id="b",
                    input_tokens=7, output_tokens=3, cache_read=0, cache_creation=0),
        UsageRecord(session_id="s2", project_key="p2", model="glm-5.3",
                    ts="2026-12-06T03:00:00Z", req_id="c",
                    input_tokens=1, output_tokens=0, cache_read=0, cache_creation=0),
    ]
    by = aggregate_by_model(recs)
    assert set(by) == {"glm-5.3", "deepseek-flash"}
    assert by["glm-5.3"].requests == 2 and by["glm-5.3"].input_tokens == 101
    assert by["deepseek-flash"].requests == 1 and by["deepseek-flash"].total == 10


def test_供应商标签_域名推导与未知():
    """vendor_of:已知域名 → 友好名;子域名命中;未知 → 域名原样;空/畸形 → 其他。"""
    from domain.usage import vendor_of
    assert vendor_of("https://open.bigmodel.cn/api/anthropic") == "智谱"
    assert vendor_of("https://api.deepseek.com/anthropic") == "DeepSeek"
    assert vendor_of("https://api.anthropic.com") == "Anthropic"
    assert vendor_of("https://cn.api.deepseek.com") == "DeepSeek"  # 子域名
    assert vendor_of("https://example.com/v1") == "example.com"  # 未知域名原样
    assert vendor_of("") == "其他"
    assert vendor_of("not a url") == "not a url"
