"""平台内置命令对 CC 子进程可见:apps/server/bin 前置 PATH + OGW_PYTHON=服务解释器。

bin/ 里是平台内置命令的启动器(如 oss-share),服务解释器自带它们的依赖(oss2/markdown)。
智能体在任何机器上直接敲命令即可,不往用户主目录(~/.local/bin、~/.claude/skills)写任何东西。
由组装根在启动时对 os.environ 调用一次;CC 子进程合并 os.environ 起进程,自然继承。
"""
from __future__ import annotations

import os
import sys
from collections.abc import MutableMapping
from pathlib import Path

from infrastructure.pw_manager import resolve_skill_python

PLATFORM_BIN = Path(__file__).resolve().parents[2] / "bin"
BUILTIN_PACKS_DIR = Path(__file__).resolve().parents[2] / "packs"


def expose_platform_tools(environ: MutableMapping[str, str], skill_python: str = "") -> None:
    """幂等:bin 目录只保留一份且置于 PATH 首位;导出内置插件依赖的三个变量。

    - OGW_PYTHON:服务解释器(平台工具如 oss-share 用,自带 oss2/markdown)
    - OGW_SKILL_PYTHON:技能脚本解释器(one-take 等用,依赖由设置页一键补齐)
    - OGW_PACKS_DIR:内置插件根目录(SKILL.md 引脚本路径只认它,不写死任何机器路径)
    """
    environ["OGW_SKILL_PYTHON"] = resolve_skill_python(skill_python)  # 先于改 PATH 解析
    entries = [e for e in environ.get("PATH", "").split(os.pathsep)
               if e and e != str(PLATFORM_BIN)]
    environ["PATH"] = os.pathsep.join([str(PLATFORM_BIN), *entries])
    environ["OGW_PYTHON"] = sys.executable
    environ["OGW_PACKS_DIR"] = str(BUILTIN_PACKS_DIR)
