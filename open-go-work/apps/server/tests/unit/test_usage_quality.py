"""token 质量指标用例(P1.5 欠账 + 2026-12-06 图表丰富化):
quality_stat 的 P50/P95/P99/均值五指标、latency_histogram 对数分桶(带分位
参考线)、usage_breakdown 饼图构成(供应商/模型/四维)。全纯函数,零 IO。"""
from __future__ import annotations

import pytest

from domain.usage import (
    QualityTurn,
    UsageRecord,
    aggregate_quality,
    latency_histogram,
    quality_stat,
    usage_breakdown,
)


def turn(ttft: int | None = None, **kw) -> QualityTurn:
    base = dict(ts="2026-12-06", model="m", queue_ms=100, gen_ms=1000,
                output_tokens=100)
    base.update(kw)
    return QualityTurn(ttft_ms=ttft, **base)


# ---------------------------------------------------------------- 分位
def test_质量分位_三指标各四统计量_P50_P95_P99_均值():
    # 100 个样本:ttft = 100,200,…,10000ms(等差,分位可手算)
    turns = [turn(ttft=100 * (i + 1)) for i in range(100)]
    s = quality_stat(turns)
    assert s["samples"] == 100
    assert s["ttft_p50_ms"] == 5100          # 最近邻:round(0.5*99)=50 → 索引50
    assert s["ttft_p95_ms"] == 9500          # round(0.95*99)=94 → 索引94
    assert s["ttft_p99_ms"] == 9900          # round(0.99*99)=98 → 索引98(最近邻)
    assert s["ttft_avg_ms"] == 5050          # 等差均值 (100+10000)/2
    # 三个指标的字段齐备(2026-12-06 之前排队/生成只有 P50,P95/P99 列永远是空的)
    for name in ("ttft", "queue", "gen"):
        for k in ("p50", "p95", "p99", "avg"):
            assert f"{name}_{k}_ms" in s, f"{name}_{k}_ms"


def test_质量分位_缺值样本不参与_其余指标照算():
    # queue 4 个样本里 3 个 100ms、1 个缺;ttft 3 个有效
    turns = [turn(ttft=None, queue_ms=None), turn(ttft=300), turn(ttft=100), turn(ttft=200)]
    s = quality_stat(turns)
    assert s["samples"] == 4
    assert s["ttft_p50_ms"] == 200 and s["ttft_p95_ms"] == 300 and s["ttft_p99_ms"] == 300
    assert s["queue_p50_ms"] == 100 and s["queue_avg_ms"] == 100
    # 各指标独立计数:ttft 只有 3 个有效样本,queue 有 3 个,互不串


def test_质量分位_无有效样本是None不是零():
    """核心语义:「没有有效样本」≠「真 0ms」。

    生产实测(2026-12-06):glm-5.3 的 59 轮全无 start 事件,排队值 100% 缺失;
    旧实现 _pct([]) 返回 0,界面上与「排队 0ms」无法区分。
    """
    s = quality_stat([turn(ttft=None, queue_ms=None, gen_ms=None)])
    assert s["samples"] == 1
    for k in ("ttft", "queue", "gen"):
        for stat in ("p50", "p95", "p99", "avg"):
            assert s[f"{k}_{stat}_ms"] is None, f"{k}_{stat}_ms"


def test_质量分位_真实的零值仍是零():
    """反向:真 0ms 的样本必须算数,不能被当成缺失。"""
    s = quality_stat([turn(ttft=0, queue_ms=0), turn(ttft=0, queue_ms=0)])
    assert s["ttft_p50_ms"] == 0 and s["ttft_p95_ms"] == 0 and s["ttft_avg_ms"] == 0
    assert s["queue_p50_ms"] == 0


def test_质量分位_空样本_各统计量None_仅samples为零():
    s = quality_stat([])
    assert s["samples"] == 0
    assert all(v is None for k, v in s.items() if k != "samples")


# ---------------------------------------------------------------- 直方图
def test_延迟直方图_对数分桶_带分位参考线():
    turns = [turn(ttft=50), turn(ttft=400), turn(ttft=900), turn(ttft=3000),
             turn(ttft=9000), turn(ttft=25000), turn(ttft=45_000), turn(ttft=150_000),
             turn(ttft=1_401_000)]
    h = latency_histogram(turns, lambda t: t.ttft_ms)
    labels = [b["label"] for b in h["buckets"]]
    counts = [b["count"] for b in h["buckets"]]
    # 对数等宽 11 桶固定序,尾部拉到 30 分钟(生产 P99=1401s 实测逼出来的设计)
    assert labels == [
        "<0.1s", "0.1-0.3s", "0.3-1s", "1-3s", "3-10s", "10-30s",
        "30s-1m", "1-3m", "3-10m", "10-30m", "≥30m",
    ]
    # 边界左闭右开:50 | 400,900 | 3000→[3,10) | 9000 | 25000 | 45000 | 150000 | 1401000
    assert counts == [1, 0, 2, 0, 2, 1, 1, 1, 0, 1, 0]
    assert sum(counts) == 9
    # 最近邻(与 quality_stat 同一个 _pct):9 样本 P50 idx=round(4)=4 → 9000
    assert h["p50_ms"] == 9000
    assert h["p95_ms"] == 1_401_000 and h["p99_ms"] == 1_401_000
    assert h["samples"] == 9


def test_延迟直方图_超长尾有独立桶_不糊成一根柱():
    """设计动机(生产 n=407 实测):P99=1401s 的长尾必须能落进「10-30m」,
    否则 56% 的样本挤末桶,直方图失去形状。"""
    turns = [turn(ttft=15_000) for _ in range(160)] + [turn(ttft=1_401_000) for _ in range(5)]
    h = latency_histogram(turns, lambda t: t.ttft_ms)
    by_label = {b["label"]: b["count"] for b in h["buckets"]}
    assert by_label["10-30s"] == 160
    assert by_label["10-30m"] == 5        # 长尾独立成桶,不是 ≥30s 一根柱
    assert by_label["≥30m"] == 0


def test_延迟直方图_缺值不计入_空样本全零桶():
    h = latency_histogram([turn(ttft=None), turn(ttft=200)], lambda t: t.ttft_ms)
    assert sum(b["count"] for b in h["buckets"]) == 1
    assert h["samples"] == 1
    # 单样本:三个分位都等于它
    assert h["p50_ms"] == h["p95_ms"] == h["p99_ms"] == 200
    empty = latency_histogram([], lambda t: t.ttft_ms)
    assert [b["count"] for b in empty["buckets"]] == [0] * 11  # 空桶也出,x 轴不跳档
    assert empty["p50_ms"] is None and empty["samples"] == 0  # 「没有」≠「零」


# ---------------------------------------------------------------- 饼图
def _rec(model: str, i: int, o: int, cr: int = 0, cc: int = 0) -> UsageRecord:
    return UsageRecord(session_id="s", project_key="p1", model=model, ts="2026-12-06T00:00:00Z",
                       req_id=f"{model}-{i}-{o}", input_tokens=i, output_tokens=o,
                       cache_read=cr, cache_creation=cc)


def test_用量构成_饼图_按供应商与按模型与四维():
    recs = [_rec("glm-5.3", 100, 10, 30, 5), _rec("deepseek-flash", 40, 10)]
    vendor = {"glm-5.3": "智谱", "deepseek-flash": "DeepSeek"}
    b = usage_breakdown(recs, vendor_of=lambda m: vendor.get(m, "其他"))
    assert b["by_vendor"] == [
        {"name": "智谱", "value": 145, "requests": 1},
        {"name": "DeepSeek", "value": 50, "requests": 1},
    ]
    assert b["by_model"] == [
        {"name": "glm-5.3", "value": 145, "requests": 1, "vendor": "智谱"},
        {"name": "deepseek-flash", "value": 50, "requests": 1, "vendor": "DeepSeek"},
    ]
    assert b["by_dim"] == [
        {"name": "输入", "value": 140}, {"name": "缓存读", "value": 30},
        {"name": "输出", "value": 20}, {"name": "缓存写", "value": 5},
    ]


def test_用量构成_饼图_空记录与零值维度():
    b = usage_breakdown([], vendor_of=lambda m: "其他")
    assert b == {"by_vendor": [], "by_model": [], "by_dim": []}
    # 零值维度不出现在饼图里(饼图上 0 扇区无意义)
    b2 = usage_breakdown([_rec("m", 10, 0)], vendor_of=lambda m: "X")
    assert [d["name"] for d in b2["by_dim"]] == ["输入"]


def test_用量构成_饼图_多请求同模型合并_按量降序():
    recs = [_rec("b", 10, 0), _rec("b", 20, 0), _rec("a", 100, 0), _rec("c", 1, 0)]
    b = usage_breakdown(recs, vendor_of=lambda m: "X")
    assert [m["name"] for m in b["by_model"]] == ["a", "b", "c"]
    assert b["by_model"][1]["value"] == 30 and b["by_model"][1]["requests"] == 2
    assert b["by_vendor"] == [{"name": "X", "value": 131, "requests": 4}]


def test_聚合质量_逐模型也带P99():
    turns = [turn(ttft=v, model="x") for v in (100, 200, 300, 400, 500, 600)]
    q = aggregate_quality(turns)
    assert q["models"]["x"]["ttft_p99_ms"] == 600
    assert set(q["models"]["x"]) >= {"ttft_p99_ms", "ttft_avg_ms"}


@pytest.mark.parametrize("bad", [-1, -5000])
def test_负值样本不参与分位(bad):
    s = quality_stat([turn(ttft=bad), turn(ttft=100)])
    assert s["ttft_p50_ms"] == 100
