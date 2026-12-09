"""领域规则:token 用量记录与聚合(纯函数,零 IO;扫描实现在 infrastructure)。

口径:assistant 行 message.usage(API 计费口径);同 message.id 多行只计末行。
上下文占用 = 最末一次请求的 input + cache_read + cache_creation(粗略)。
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class UsageRecord:
    """一次模型请求的用量(已按 message.id 去重)。"""

    session_id: str
    project_key: str  # 工作目录尾段,如 p1
    model: str
    ts: str
    req_id: str  # message.id,去重指纹
    input_tokens: int
    output_tokens: int
    cache_read: int
    cache_creation: int


@dataclass(slots=True)
class UsageTotal:
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_creation: int = 0
    models: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        """全口径合计(缓存读虽便宜也计入,标注列区分)。"""
        return (
            self.input_tokens + self.output_tokens
            + self.cache_read + self.cache_creation
        )

    def add(self, r: UsageRecord) -> None:
        self.requests += 1
        self.input_tokens += r.input_tokens
        self.output_tokens += r.output_tokens
        self.cache_read += r.cache_read
        self.cache_creation += r.cache_creation
        self.models[r.model] = self.models.get(r.model, 0) + 1


def _fold(records: list[UsageRecord]) -> UsageTotal:
    t = UsageTotal()
    for r in records:
        t.add(r)
    return t


def aggregate_by_project(records: list[UsageRecord]) -> dict[str, UsageTotal]:
    out: dict[str, UsageTotal] = {}
    for r in records:
        out.setdefault(r.project_key, UsageTotal()).add(r)
    return out


def aggregate_by_session(records: list[UsageRecord]) -> dict[str, UsageTotal]:
    out: dict[str, UsageTotal] = {}
    for r in records:
        out.setdefault(r.session_id, UsageTotal()).add(r)
    return out


def aggregate_by_model(records: list[UsageRecord]) -> dict[str, UsageTotal]:
    """按模型聚合(2026-12-06 用量页细化:模型/供应商维度的曲线与对比)。"""
    out: dict[str, UsageTotal] = {}
    for r in records:
        out.setdefault(r.model, UsageTotal()).add(r)
    return out


@dataclass(frozen=True)
class UsageAggregates:
    """用量页需要的全部聚合形状(2026-12-09 聚合下推):SQL 在 infrastructure
    侧产出此结构,api 只见 domain 形状——与 scan_usage 返回 UsageRecord 同一模式。
    日序列已是缺日补零的连续窗口(口径同 daily_full):五元组
    (date, input, output, cache_read, cache_creation)。"""

    by_project: dict[str, UsageTotal]
    by_project_day: dict[str, list[tuple[str, int, int, int, int]]]
    by_session: dict[str, dict[str, tuple[int, int]]]  # 项目 → (会话 → 请求数,总token)
    by_model: dict[str, UsageTotal]
    by_model_day: dict[str, list[tuple[str, int, int, int, int]]]
    heat: dict[tuple[str, int], int]  # (本地日, 时) → 总token
    grand: UsageTotal


_VENDOR_LABELS: dict[str, str] = {
    "open.bigmodel.cn": "智谱",
    "api.deepseek.com": "DeepSeek",
    "api.anthropic.com": "Anthropic",
    "api.moonshot.cn": "Moonshot",
}


def vendor_of(base_url: str) -> str:
    """base_url 域名 → 供应商标签(用量页分组维度;未知域名原样展示)。"""
    try:
        host = base_url.split("//", 1)[-1].split("/", 1)[0].lower()
    except (ValueError, IndexError):
        return "其他"
    if not host:
        return "其他"
    for domain, label in _VENDOR_LABELS.items():
        if host == domain or host.endswith("." + domain):
            return label
    return host


def daily_series(
    records: list[UsageRecord], *, end: str, days: int = 30, tz_shift: int = 0
) -> list[tuple[str, int]]:
    """按本地日聚合的连续序列(缺日补零):(date, total) 供折线图。"""
    from datetime import datetime, timedelta

    def _day(ts: str) -> str:
        try:
            return str(
                datetime.fromisoformat(ts.replace("Z", "+00:00"))
                + timedelta(hours=tz_shift)
            )[:10]
        except ValueError:
            return ""

    buckets: dict[str, int] = {}
    for r in records:
        d = _day(r.ts)
        if d:
            buckets[d] = buckets.get(d, 0) + (
                r.input_tokens + r.output_tokens + r.cache_read + r.cache_creation
            )
    out: list[tuple[str, int]] = []
    end_d = datetime.fromisoformat(end)
    for i in range(days - 1, -1, -1):
        d = str(end_d - timedelta(days=i))[:10]
        out.append((d, buckets.get(d, 0)))
    return out


def daily_full(
    records: list[UsageRecord], *, end: str, days: int = 30, tz_shift: int = 0
) -> list[tuple[str, int, int, int, int]]:
    """按本地日的四维序列(缺日补零):(date, input, output, cache_read, cache_creation)。"""
    from datetime import datetime, timedelta

    def _day(ts: str) -> str:
        try:
            return str(
                datetime.fromisoformat(ts.replace("Z", "+00:00"))
                + timedelta(hours=tz_shift)
            )[:10]
        except ValueError:
            return ""

    buckets: dict[str, list[int]] = {}
    for r in records:
        d = _day(r.ts)
        if not d:
            continue
        b = buckets.setdefault(d, [0, 0, 0, 0])
        b[0] += r.input_tokens
        b[1] += r.output_tokens
        b[2] += r.cache_read
        b[3] += r.cache_creation
    out: list[tuple[str, int, int, int, int]] = []
    end_d = datetime.fromisoformat(end)
    for i in range(days - 1, -1, -1):
        d = str(end_d - timedelta(days=i))[:10]
        b = buckets.get(d, [0, 0, 0, 0])
        out.append((d, b[0], b[1], b[2], b[3]))
    return out


def heatmap_cells(
    records: list[UsageRecord], *, tz_shift: int = 0
) -> dict[tuple[str, int], int]:
    """(本地日, 小时段) → total 的稀疏矩阵,供天x小时热力图。"""
    from datetime import datetime, timedelta

    cells: dict[tuple[str, int], int] = {}
    for r in records:
        try:
            local = datetime.fromisoformat(r.ts.replace("Z", "+00:00")) + timedelta(
                hours=tz_shift
            )
        except ValueError:
            continue
        key = (str(local)[:10], local.hour)
        cells[key] = cells.get(key, 0) + (
            r.input_tokens + r.output_tokens + r.cache_read + r.cache_creation
        )
    return cells


def context_of(records: list[UsageRecord], session_id: str) -> int:
    """当前上下文占用:该会话时间最末一次请求的 input+cache_read+cache_creation。"""
    last = max(
        (r for r in records if r.session_id == session_id),
        key=lambda r: r.ts,
        default=None,
    )
    if last is None:
        return 0
    return last.input_tokens + last.cache_read + last.cache_creation


# 模型上下文窗口(名字小写包含匹配,先命中先用;未命中走默认)。
# 2026-12-05 供水位环分母;用户实情:全系 glm-5.3+(百万窗口),故默认 1M;
# 精确值以模型登记(context_window 列,设置页可改)优先,本表仅兜底。
_MODEL_WINDOWS: list[tuple[str, int]] = [
    ("glm-5", 1_000_000),
    ("glm-4.6", 200_000),
    ("glm-4.5", 128_000),
    ("qwen3-max", 262_144),
]


def model_window(model: str) -> int:
    """模型上下文窗口大小(token),未知型号默认 1M(当前全系 glm-5.3+)。"""
    m = (model or "").lower()
    for key, win in _MODEL_WINDOWS:
        if key in m:
            return win
    return 1_000_000


def est_tokens(text: str) -> int:
    """粗估 token(展示用,标注估算):CJK 按字计,其余按 4 字符/token。"""
    cjk = sum(1 for ch in text if "一" <= ch <= "鿿")
    return cjk + (len(text) - cjk) // 4


def context_breakdown(history: list[dict]) -> tuple[int, list[tuple[str, int]]]:
    """历史消息构成:总估算 + 最大轮次 top5(相邻 user/assistant 聚为一轮)。"""
    turns: list[tuple[str, int]] = []
    cur_label, cur_tokens = "", 0
    for m in history:
        text = str(m.get("text") or "")
        t = est_tokens(text)
        if str(m.get("role")) == "user":
            if cur_tokens:
                turns.append((cur_label, cur_tokens))
            cur_label, cur_tokens = text[:24], t
        else:
            cur_tokens += t
            if not cur_label:
                cur_label = text[:24] or "(回复)"
    if cur_tokens:
        turns.append((cur_label, cur_tokens))
    return sum(t for _, t in turns), sorted(turns, key=lambda x: -x[1])[:5]


# ---------------- token 质量指标(P1.5,2026-12-06) ----------------
# 数据源 turn_event 时序(prompt→start→首 text/thinking→result)+ result
# payload 的 usage/duration_api_ms/modelUsage(单表全量,无需转录 join)。


@dataclass(frozen=True, slots=True)
class QualityTurn:
    """一轮的时序样本:排队/首 token/生成/总时长 + 输出量与吞吐原料。"""

    ts: str  # 本轮日(北京时区日期串,日趋势分组键)
    model: str
    queue_ms: int | None = None  # prompt→start(无 start 行为 None,旧数据)
    ttft_ms: int | None = None  # start(缺则 prompt)→首个 text/thinking
    gen_ms: int | None = None  # 首 text/thinking→result
    api_ms: int | None = None  # CC 自记 duration_api_ms(result payload)
    output_tokens: int = 0  # result payload usage.output_tokens


def _pct(sorted_vals: Sequence[float], pct: float) -> int | None:
    """分位(输入须升序;无样本返回 None)。最近邻法,样本少时稳定。

    无样本返回 None 而非 0(2026-12-06):「没有有效样本」≠「真 0ms」。
    生产实测 glm-5.3 的 59 轮全无 start 事件(排队值 100% 缺失),旧实现
    返回 0 → 界面上和「排队 0ms」无法区分;None 让前端如实显示「—」。

    Sequence 而非 list:list 不变型,直方图这边的 list[int] 喂不进
    list[float](mypy 报 arg-type);Sequence 协变,两个调用方都过。
    """
    if not sorted_vals:
        return None
    i = min(len(sorted_vals) - 1, round(pct * (len(sorted_vals) - 1)))
    return int(sorted_vals[i])


def quality_stat(turns: list[QualityTurn]) -> dict[str, int | None]:
    """一组轮次的时序分布:首token/排队/纯生成 三指标乘 (P50/P95/P99/均值) + 吞吐/输出 P50。

    - 每个指标四个统计量齐备(2026-12-06 图表丰富化):P99 看长尾,均值与 P50
      并看偏态(均值 ≫ P50 = 有长尾拖累)。
    - 无有效样本的统计量为 None(不是 0):glm-5.3 等模型部分链路不记 start
      事件,排队值 100% 缺失,必须与「排队 0ms」区分开。
    - api_ms 不对外(duration_api_ms 实测为会话累计,非单轮值,展示会误导),
      仅为兼容旧调用方保留 api_p50_ms。
    """

    def vals(f: Callable[[QualityTurn], int | None]) -> list[int]:
        return sorted(v for v in (f(t) for t in turns) if v is not None and v >= 0)

    def block(v: list[int]) -> dict[str, int | None]:
        return {
            "p50": _pct(v, 0.5), "p95": _pct(v, 0.95),
            "p99": _pct(v, 0.99), "avg": round(sum(v) / len(v)) if v else None,
        }

    ttft = block(vals(lambda t: t.ttft_ms))
    queue = block(vals(lambda t: t.queue_ms))
    gen = block(vals(lambda t: t.gen_ms))
    api = vals(lambda t: t.api_ms)
    out = vals(lambda t: t.output_tokens if t.output_tokens > 0 else None)
    # 吞吐:输出 tokens / 生成时长(排除 <200ms 的零头轮,除数太小放大噪声)
    tps = sorted(
        round(t.output_tokens / (t.gen_ms / 1000))
        for t in turns
        if t.output_tokens > 0 and t.gen_ms is not None and t.gen_ms >= 200
    )
    flat: dict[str, int | None] = {"samples": len(turns)}
    for name, b in (("ttft", ttft), ("queue", queue), ("gen", gen)):
        for k, v in b.items():
            flat[f"{name}_{k}_ms"] = v
    flat.update({
        "api_p50_ms": _pct(api, 0.5),
        "tps_p50": _pct(tps, 0.5),
        "output_p50": _pct(out, 0.5),
    })
    return flat


# ---------------------------------------------------------------- 图表数据(2026-12-06 丰富化)
# 直方图与饼图的纯函数数据源:输出即「前端拿去直接画」的形状。

# 时序直方图桶(上界秒,左闭右开;最后一桶兜超长尾)。
# 对数等宽:线性桶会被长尾压成一根柱,主体才看得清形状。
# 尾部必须拉到 30 分钟——2026-12-06 生产实测(n=407):首 token P99=1401s,
# 尾部截在 30s 时 94 轮 TTFT / 230 轮生成时长(56%)全糊进末桶,直方图等于白画;
# 拉长后 P99 落进「10-30m」桶,长尾形状才出得来。
_HIST_EDGES: list[tuple[float, str]] = [
    (0.1, "<0.1s"), (0.3, "0.1-0.3s"), (1.0, "0.3-1s"), (3.0, "1-3s"),
    (10.0, "3-10s"), (30.0, "10-30s"),
    (60.0, "30s-1m"), (180.0, "1-3m"), (600.0, "3-10m"), (1800.0, "10-30m"),
    (float("inf"), "≥30m"),
]

def latency_histogram(
    turns: list[QualityTurn],
    pick: Callable[[QualityTurn], int | None],
    edges: list[tuple[float, str]] | None = None,
) -> dict[str, object]:
    """时序样本的对数分桶直方图 + P50/P95/P99 参考线。

    pick 取样本值(None/负值剔除);各档固定顺序输出(空桶也出,前端 x 轴
    不跳档)。返回 {buckets:[{label,lo_ms,count}], p50_ms,p95_ms,p99_ms,samples};
    无样本时分位为 None(与 quality_stat 同语义:「没有」≠「零」)。
    """
    es = edges or _HIST_EDGES
    vals = sorted(v for v in (pick(t) for t in turns) if v is not None and v >= 0)
    buckets: list[dict] = []
    prev = 0.0
    for hi, label in es:
        n = sum(1 for v in vals if prev <= v / 1000 < hi)
        buckets.append({"label": label, "lo_ms": int(prev * 1000), "count": n})
        prev = hi
    return {
        "buckets": buckets,
        "p50_ms": _pct(vals, 0.5),
        "p95_ms": _pct(vals, 0.95),
        "p99_ms": _pct(vals, 0.99),
        "samples": len(vals),
    }


def usage_breakdown(records: list[UsageRecord], vendor_of) -> dict:
    """饼图构成三视角:按供应商 / 按模型 / 四维(token 类型)。按量降序,
    零值维度不出(0 扇区无意义);vendor_of 是 model 别名 → 供应商标签的函数。
    """
    by_model: dict[str, dict] = {}
    dims = {"输入": 0, "缓存读": 0, "输出": 0, "缓存写": 0}
    for r in records:
        m = by_model.setdefault(r.model, {"value": 0, "requests": 0})
        m["value"] += r.input_tokens + r.output_tokens + r.cache_read + r.cache_creation
        m["requests"] += 1
        dims["输入"] += r.input_tokens
        dims["缓存读"] += r.cache_read
        dims["输出"] += r.output_tokens
        dims["缓存写"] += r.cache_creation
    by_vendor: dict[str, dict] = {}
    for model, m in by_model.items():
        v = by_vendor.setdefault(vendor_of(model), {"value": 0, "requests": 0})
        v["value"] += m["value"]
        v["requests"] += m["requests"]
    return {
        "by_vendor": [
            {"name": k, **v} for k, v in sorted(by_vendor.items(), key=lambda kv: -kv[1]["value"])
        ],
        "by_model": [
            {"name": k, **v, "vendor": vendor_of(k)}
            for k, v in sorted(by_model.items(), key=lambda kv: -kv[1]["value"])
        ],
        "by_dim": [
            {"name": k, "value": v} for k, v in dims.items() if v > 0
        ],
    }


def aggregate_quality(turns: list[QualityTurn]) -> dict:
    """整体 + 按模型 + 按日(首token P50 趋势)三层聚合。"""
    by_model: dict[str, list[QualityTurn]] = {}
    by_day: dict[str, list[QualityTurn]] = {}
    for t in turns:
        by_model.setdefault(t.model, []).append(t)
        by_day.setdefault(t.ts, []).append(t)
    return {
        "overall": quality_stat(turns),
        "models": {m: quality_stat(ts) for m, ts in sorted(by_model.items())},
        "daily": [
            {"date": d, **{k: v for k, v in quality_stat(ts).items()
                            if k in ("samples", "ttft_p50_ms")}}
            for d, ts in sorted(by_day.items())
        ],
    }
