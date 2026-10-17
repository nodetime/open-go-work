"""领域规则:消息过滤与回复形态决策(直接回复 / 长文转外链)。

纯逻辑、无 IO——分享动作本身由应用层调端口完成,这里只决定"要不要"。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ReplyDecision:
    """决策结果:direct=原样直发;needs_share=需生成分享链接。"""

    kind: str  # "direct" | "needs_share"
    content: str  # direct 时的完整回复文本
    head: str  # needs_share 时的摘要头(完整行,不截半行)

    def __post_init__(self) -> None:
        assert self.kind in ("direct", "needs_share"), f"未知决策类型: {self.kind}"


class ReplyPolicy:
    """回复形态策略:超过 max_chars 的回答转外链,摘要头取完整行。"""

    def __init__(
        self,
        *,
        max_chars: int,
        head_chars: int = 600,
        thinking_ack: str = "🤔 思考中…",
        heartbeat_interval_sec: int = 1800,
    ) -> None:
        assert max_chars > 0 and head_chars > 0
        assert heartbeat_interval_sec >= 0
        self.max_chars = max_chars
        self._head_chars = head_chars
        self.thinking_ack = thinking_ack
        self.heartbeat_interval_sec = heartbeat_interval_sec

    def should_process(self, text: str) -> bool:
        """空白消息不进入处理流。"""
        return bool(text.strip())

    def heartbeat_text(self, elapsed_minutes: int) -> str:
        """长任务心跳文案:每个间隔到点仍未完成时推送。"""
        return f"⏳ 还在干活(已 {elapsed_minutes} 分钟),别急,好了第一时间告诉你…"

    def decide(self, answer_text: str) -> ReplyDecision:
        if len(answer_text) <= self.max_chars:
            return ReplyDecision(kind="direct", content=answer_text, head=answer_text)
        return ReplyDecision(kind="needs_share", content="", head=self._head_of(answer_text))

    def fallback_text(self, answer_text: str) -> str:
        """分享通道不可用时的兜底:截断到阈值并明示。"""
        return answer_text[: self.max_chars] + "\n\n…(已截断;分享通道不可用)"

    def _head_of(self, text: str) -> str:
        """摘要头:截到 head_chars 内,再回退到最后一个换行,不留半行。

        栅栏自愈:截断可能落在 ``` 代码块内部,留下未闭合栅栏——下游
        (markdown 通道)会把之后所有内容连同分享链接吞成代码块。故
        栅栏数为奇时补一行闭合,保证摘要在任何渲染器里形态自洽。
        """
        head = text[: self._head_chars]
        cut = head.rfind("\n")
        head = head[:cut] if cut > 0 else head
        if head.count("```") % 2:
            head += "\n```"
        return head
