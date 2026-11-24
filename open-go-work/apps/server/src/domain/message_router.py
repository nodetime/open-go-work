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

    # slash 值:switch | list | plan | new_session | sessions | model | compact
    #           | rename | rewind | mode | site;
    # None = 未知斜杠,留给正文
    slash: str | None = None
    slash_arg: str = ""
    tags: tuple[str, ...] = ()  # 开头连续的井号词(已去 #)
    prompt: str = ""


def split_workflow(text: str) -> tuple[str, bool]:
    """剥 /workflow 前缀(ADR-003 D7):返回 (任务文本, 是否编排意图)。

    编排意图只做提示增强——用不用 Workflow 工具仍由 CC 自主判断;
    纯前缀无任务文本时原样返回(空校验由调用方接管)。
    """
    t = text.strip()
    if t.startswith("/workflow"):
        body = t.removeprefix("/workflow").strip()
        return (body, True) if body else (t, True)
    return t, False


_KNOWN_SLASH = {
    "切换": "switch", "项目": "list", "plan": "plan", "方案": "plan",
    "新会话": "new_session", "会话": "sessions", "模型": "model",
    "compact": "compact",  # CC 原生名;「压缩」只活在描述文案里
    "改名": "rename", "rename": "rename",  # 中英双名,与 web 端铅笔改名对等
    "rewind": "rewind",  # 回滚:无参出菜单,带轮号直达(与 web 端回滚同语义)
    "回滚": "rewind",  # 中文别名,对齐切换/会话/模型惯例
    "模式": "mode",  # 会话三模式(auto/plan/全放权):无参出菜单,带数字直达
    "mode": "mode",  # 英文名,与 /mode 惯例对齐
    "站点": "site",  # 项目站点发布与管理(ADR-013):无参即列表,带子命令直达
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
