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

PLATFORM_BIN = Path(__file__).resolve().parents[2] / "bin"


def expose_platform_tools(environ: MutableMapping[str, str]) -> None:
    """幂等:bin 目录只保留一份且置于 PATH 首位。"""
    entries = [e for e in environ.get("PATH", "").split(os.pathsep)
               if e and e != str(PLATFORM_BIN)]
    environ["PATH"] = os.pathsep.join([str(PLATFORM_BIN), *entries])
    environ["OGW_PYTHON"] = sys.executable
