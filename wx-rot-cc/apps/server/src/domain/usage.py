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
