"""回数字选择的内存态:一次展示,两分钟内回纯数字消费,过期作废。

重启丢失无妨(菜单重发即可);单写者假设与聚合器一致。
"""
from __future__ import annotations

import time

_MENU_HEADER = {
    "session": "💬 当前项目的会话:",
    "model": "🧠 可用模型:",
    "rewind": "⏪ 回滚到哪条消息之前:",
}
_MENU_TAIL = {
    "session": "回数字切换,0 取消",
    "model": "回数字设为当前会话模型,0 跟随默认",
    "rewind": "回复数字回滚到该条之前,0 取消",
}


class PendingChoices:
    def __init__(self, ttl_sec: float = 120.0) -> None:
        self._ttl = ttl_sec
        # sender -> (kind, values, 到期时刻, numbers|None);numbers 给出时,
        # 菜单行首与回数字都用 numbers[i](真实轮号),消费按号取 values[i]
        self._pending: dict[str, tuple[str, list[str | None], float,
                                       list[int] | None]] = {}

    def offer(self, sender: str, kind: str,
              values: list[str | None], labels: list[str],
              *, numbers: list[int] | None = None) -> str:
        self._pending[sender] = (kind, values, time.monotonic(), numbers)
        lines = [_MENU_HEADER.get(kind, "选择:")]
        for i, label in enumerate(labels):
            no = numbers[i] if numbers else i
            lines.append(f"{no}. {label}")
        lines.append(f"{_MENU_TAIL.get(kind, '')}({int(self._ttl / 60)} 分钟内有效)")
        return "\n".join(lines)

    def take(self, sender: str, text: str) -> tuple[str, str | None] | None:
        hit = self._pending.get(sender)
        if hit is None or not text.isdigit():
            return None
        kind, values, at, numbers = hit
        if time.monotonic() - at > self._ttl:
            del self._pending[sender]
            return None
        n = int(text)
        if numbers is not None:
            # 按号消费:数字必须真在菜单上,否则放行(不劫持无关裸数字)
            if n not in numbers:
                return None
            del self._pending[sender]
            return kind, values[numbers.index(n)]
        if n >= len(values):
            return None
        del self._pending[sender]
        return kind, values[n]

    def clear(self, sender: str) -> None:
        """主动作废待选:带参直切/建新线等命令不入菜单流程,防旧菜单劫持裸数字。"""
        self._pending.pop(sender, None)
