"""平台内置插件(项目本体提供):结构完整 + 防环境绑定回潮。

内置插件对所有会话常驻挂载,任何一台 Linux 拿到仓库即具备完整能力——
所以插件内容里不许出现某台机器的路径、改名前的旧名、写死的密钥。
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from infrastructure.claude_runner import BUILTIN_PACK_ROOT, PLATFORM_PACKS

# 线上自迭代留下的环境绑定特征:出现即说明又耦合回了某台机器
_FORBIDDEN = {
    "/home/admin": "写死线上用户主目录",
    "python3.12": "写死 Python 小版本",
    ".local/lib/python": "写死用户级 site-packages 路径",
    "~/.claude/skills": "依赖用户级技能目录(内置插件路径用 $OGW_PACKS_DIR)",
    ".config/wxrot": "改名前的旧配置目录",
    "wxrot_key": "改名前的旧前端存储键",
}
_HARDCODED_KEY = re.compile(r"_key['\"]\s*,\s*['\"][0-9a-f]{32}['\"]")


def _pack_files() -> list[Path]:
    return [p for name in PLATFORM_PACKS for p in (BUILTIN_PACK_ROOT / name).rglob("*")
            if p.is_file() and "__pycache__" not in p.parts]


def test_should_ship_one_take_and_zhihu_read_when_listing_platform_packs():
    assert {"oss-share", "one-take", "zhihu-read"} <= set(PLATFORM_PACKS)


@pytest.mark.parametrize("name", PLATFORM_PACKS)
def test_should_have_plugin_manifest_and_skill_when_builtin(name: str):
    root = BUILTIN_PACK_ROOT / name
    assert (root / ".claude-plugin" / "plugin.json").is_file()
    assert (root / "skills" / name / "SKILL.md").is_file()


def test_should_not_bind_any_machine_when_scanning_builtin_packs():
    hits = []
    for path in _pack_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits += [f"{path.relative_to(BUILTIN_PACK_ROOT)}: {why}"
                 for pattern, why in _FORBIDDEN.items() if pattern in text]
        if _HARDCODED_KEY.search(text):
            hits.append(f"{path.relative_to(BUILTIN_PACK_ROOT)}: 写死的管理台 key")
    assert not hits, "\n".join(hits)
