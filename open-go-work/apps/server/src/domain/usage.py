"""领域规则:token 用量记录与聚合(纯函数,零 IO;扫描实现在 infrastructure)。

口径:assistant 行 message.usage(API 计费口径);同 message.id 多行只计末行。
上下文占用 = 最末一次请求的 input + cache_read + cache_creation(粗略)。
"""
from __future__ import annotations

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


def _pct(sorted_vals: list[float], pct: float) -> int:
    """分位(输入须升序;空返回 0)。最近邻法,样本少时稳定。"""
    if not sorted_vals:
        return 0
    i = min(len(sorted_vals) - 1, round(pct * (len(sorted_vals) - 1)))
    return int(sorted_vals[i])


def quality_stat(turns: list[QualityTurn]) -> dict[str, int]:
    """一组轮次的时序分布:P50/P95 首token、排队、生成、吞吐、输出量。"""

    def vals(f) -> list[float]:
        return sorted(v for v in (f(t) for t in turns) if v is not None and v >= 0)

    ttft = vals(lambda t: t.ttft_ms)
    queue = vals(lambda t: t.queue_ms)
    gen = vals(lambda t: t.gen_ms)
    api = vals(lambda t: t.api_ms)
    out = vals(lambda t: float(t.output_tokens) if t.output_tokens > 0 else None)
    # 吞吐:输出 tokens / 生成时长(排除 <200ms 的零头轮,除数太小放大噪声)
    tps = sorted(
        float(round(t.output_tokens / (t.gen_ms / 1000)))
        for t in turns
        if t.output_tokens > 0 and t.gen_ms is not None and t.gen_ms >= 200
    )
    return {
        "samples": len(turns),
        "ttft_p50_ms": _pct(ttft, 0.5),
        "ttft_p95_ms": _pct(ttft, 0.95),
        "queue_p50_ms": _pct(queue, 0.5),
        "gen_p50_ms": _pct(gen, 0.5),
        "api_p50_ms": _pct(api, 0.5),
        "tps_p50": _pct(tps, 0.5),
        "output_p50": _pct(out, 0.5),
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
