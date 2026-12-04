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
