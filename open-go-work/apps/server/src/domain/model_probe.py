"""领域数据:探测结论(纯数据,零 IO;实现在 infrastructure,经 ports 协议注入)。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProbeResult:
    """单模型探测结论:2xx 即通(思考模型 max_tokens=1 不吐字也算链路通)。"""

    ok: bool
    latency_ms: int
    detail: str
