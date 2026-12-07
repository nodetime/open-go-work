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


PLATFORM_SKILLS = ("oss-share", "one-take", "zhihu-read")


def test_should_ship_one_take_and_zhihu_read_when_listing_platform_packs():
    # 单包多技能(2026-12-07 合并):三个平台技能住在 platform 一个包里,
    # 常驻挂载只占一个 --plugin-dir
    assert PLATFORM_PACKS == ("platform",)


@pytest.mark.parametrize("name", PLATFORM_PACKS)
def test_should_have_plugin_manifest_and_skill_when_builtin(name: str):
    root = BUILTIN_PACK_ROOT / name
    assert (root / ".claude-plugin" / "plugin.json").is_file()
    for skill in PLATFORM_SKILLS:
        assert (root / "skills" / skill / "SKILL.md").is_file(), f"platform 缺技能 {skill}"


def test_should_not_bind_any_machine_when_scanning_builtin_packs():
    hits = []
    for path in _pack_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        hits += [f"{path.relative_to(BUILTIN_PACK_ROOT)}: {why}"
                 for pattern, why in _FORBIDDEN.items() if pattern in text]
        if _HARDCODED_KEY.search(text):
            hits.append(f"{path.relative_to(BUILTIN_PACK_ROOT)}: 写死的管理台 key")
    assert not hits, "\n".join(hits)


def test_should_resolve_every_pack_dir_reference_in_builtin_skills():
    """交叉断链锁(2026-12-07 实案):platform 合并当天,oss_admin 常量、
    bin/oss-share 启动器、SKILL.md 里的 $OGW_PACKS_DIR/<名>/ 引用三处
    全部指向已搬空的旧目录——当时没有任何测试能抓(常量跟测试同步绿)。
    此后:SKILL.md 里每个 $OGW_PACKS_DIR/… 引用与 bin/oss-share 的目标
    脚本,必须在仓库里真实存在。"""
    import re as _re

    root = BUILTIN_PACK_ROOT
    for md in root.rglob("SKILL.md"):
        for m in _re.finditer(r"\$OGW_PACKS_DIR/([A-Za-z0-9_./-]+)", md.read_text("utf-8")):
            rel = m.group(1).rstrip(")`\"',。:")
            assert (root / rel).exists(), f"{md.relative_to(root)} 引用断链: $OGW_PACKS_DIR/{rel}"
    bin_ref = _re.search(
        r"exec \"[^\"]*\" \"\$HERE/(\.\./packs/[^\"]+)\"",
        (root.parent / "bin" / "oss-share").read_text("utf-8"))
    assert bin_ref, "bin/oss-share 启动器结构变了,检查目标路径断言"
    target = (root.parent / "bin" / bin_ref.group(1)).resolve()
    assert target.is_file(), f"bin/oss-share 目标断链: {target}"
