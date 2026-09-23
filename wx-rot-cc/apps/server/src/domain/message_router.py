"""领域规则:消息词法解析(纯函数,零 IO)。

把一条用户消息拆成:斜杠命令 / 开头井号串 / 剩余正文。
语义归属(井号词是项目名还是技能包唤醒词)由 application 层查库决定,
这里只负责词法,保证规则可全量单测。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_SLASH = re.compile(r"^/(\S+)(?:\s+(.*))?$")
_TAG = re.compile(r"^(#[^\s#]+)\s*")


@dataclass(frozen=True, slots=True)
class Parsed:
    """词法解析结果。"""

    # slash 值:switch | list | plan | new_session | sessions | model;None = 未知斜杠,留给正文
    slash: str | None = None
    slash_arg: str = ""
    tags: tuple[str, ...] = ()  # 开头连续的井号词(已去 #)
    prompt: str = ""


_KNOWN_SLASH = {
    "切换": "switch", "项目": "list", "plan": "plan", "方案": "plan",
    "新会话": "new_session", "会话": "sessions", "模型": "model",
}


class MessageRouter:
    def parse(self, text: str) -> Parsed:
        stripped = text.strip()
        if not stripped:
            return Parsed()

        m = _SLASH.match(stripped)
        if m:
            cmd = _KNOWN_SLASH.get(m.group(1))
            if cmd:
                return Parsed(slash=cmd, slash_arg=(m.group(2) or "").strip())

        tags: list[str] = []
        rest = stripped
        while True:
            m = _TAG.match(rest)
            if not m:
                break
            tags.append(m.group(1)[1:])
            rest = rest[m.end() :]
        return Parsed(tags=tuple(tags), prompt=rest.strip())
