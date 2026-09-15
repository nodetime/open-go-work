"""领域规则:技能包选择(纯函数,零 IO)。

一条消息 + 用户已开通的包 → 选中哪些包、实际送进模型的正文。
选择三档优先级:井号点名 > 关键词命中 > 常驻包(always_on)。
点名未开通的包不报错、不剥离——整条消息按普通文本处理,体验平滑。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_DIRECTIVE = re.compile(r"^#(\S+)\s*")


@dataclass(frozen=True, slots=True)
class SkillPack:
    """一个技能包(值对象):目录名 + 中文唤醒词 + 触发词 + 该用户是否常驻。"""

    name: str
    title: str
    alias: str = ""  # 井号点名词,如「#文案」-> copywriting
    keywords: tuple[str, ...] = ()
    always_on: bool = False


@dataclass(frozen=True, slots=True)
class SkillSelection:
    """选择结果:要挂载的包 + 剥离指令后的正文。"""

    packs: tuple[str, ...] = ()
    prompt: str = ""


class SkillRouter:
    def select(self, text: str, owned: list[SkillPack]) -> SkillSelection:
        stripped = text.strip()
        m = _DIRECTIVE.match(stripped)
        if m:
            word = m.group(1)
            hit = next((p for p in owned if word in (p.name, p.alias)), None)
            if hit is not None:
                rest = stripped[m.end() :].strip()
                packs = self._always_on(owned) | {hit.name}
                return SkillSelection(packs=tuple(sorted(packs)), prompt=rest)
            return SkillSelection(prompt=text)  # 未开通:原样,井号保留

        packs = self._always_on(owned)
        for p in owned:
            if p.keywords and any(k in stripped for k in p.keywords):
                packs.add(p.name)
        return SkillSelection(packs=tuple(sorted(packs)), prompt=text)

    @staticmethod
    def _always_on(owned: list[SkillPack]) -> set[str]:
        return {p.name for p in owned if p.always_on}
