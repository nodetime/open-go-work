"""平台工具对 CC 子进程可见:bin 目录前置 PATH + 服务解释器,oss-share 命令开箱即用。"""
from __future__ import annotations

import os
import subprocess
import sys

from infrastructure.platform_tools import PLATFORM_BIN, expose_platform_tools


def test_should_prepend_platform_bin_and_python_when_exposing_tools():
    env = {"PATH": "/usr/bin"}
    expose_platform_tools(env)
    assert env["PATH"].split(os.pathsep)[0] == str(PLATFORM_BIN)
    assert env["OGW_PYTHON"] == sys.executable


def test_should_not_duplicate_path_when_called_twice():
    env = {"PATH": "/usr/bin"}
    expose_platform_tools(env)
    expose_platform_tools(env)
    assert env["PATH"].split(os.pathsep).count(str(PLATFORM_BIN)) == 1


def test_should_run_bundled_oss_share_when_invoked_by_name():
    """智能体在 shell 里敲 oss-share:启动器 -> 服务解释器 -> 仓库内脚本(--help 不需要配置)。"""
    env = dict(os.environ)
    expose_platform_tools(env)
    result = subprocess.run(["oss-share", "--help"], env=env, capture_output=True,
                            text=True, timeout=30, check=False)
    assert result.returncode == 0, result.stderr
    assert "pub" in result.stdout
