"""领域规则:技能包选择(纯函数,零 IO)。

词法(井号串/斜杠命令)由 MessageRouter 负责解析,这里只做语义选择:
tags 点名 > 关键词命中 > 常驻包(always_on)。
未命中的 tags 视为指令噪音直接丢弃(点名失败不污染正文)。
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SkillPack:
    """一个技能包(值对象):目录名 + 中文唤醒词 + 触发词 + 该项目是否常驻。"""

    name: str
    title: str
    alias: str = ""  # 井号点名词,如「#文案」-> copywriting
    keywords: tuple[str, ...] = ()
    always_on: bool = False


@dataclass(frozen=True, slots=True)
class SkillSelection:
    """选择结果:要挂载的包 + 送进模型的正文。

    named 是本次主动命中(点名/关键词)的包,不含常驻——对外播报
    用(「🧩 技能:pptx」,WorkBuddy 式):常驻每次都在,播了是噪音。
    """

    packs: tuple[str, ...] = ()
    prompt: str = ""
    named: tuple[str, ...] = ()


class SkillRouter:
    def select(
        self, text: str, owned: list[SkillPack], tags: tuple[str, ...] = ()
    ) -> SkillSelection:
        always = self._always_on(owned)
        if tags:
            hit = {p.name for t in tags for p in owned if t in (p.name, p.alias)}
            return SkillSelection(packs=tuple(sorted(always | hit)), prompt=text,
                                  named=tuple(sorted(hit - always)))

        packs = set(always)
        stripped = text.strip()
        for p in owned:
            if p.keywords and any(k in stripped for k in p.keywords):
                packs.add(p.name)
        return SkillSelection(packs=tuple(sorted(packs)), prompt=text)

    @staticmethod
    def _always_on(owned: list[SkillPack]) -> set[str]:
        return {p.name for p in owned if p.always_on}
