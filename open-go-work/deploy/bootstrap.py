#!/usr/bin/env python3
"""(兼容入口)新机一键部署 = 依赖前置(deps.py)+ 仓库根 ./ogw up --supervisor systemd。

2026-12-07 部署合并:安装与启动逻辑唯一来源是 deploy/local(网关栈 + systemd 托管 + 模型写入),
本脚本只保留给既有文档与部署技能调用,不再自带一套(旧实现读的模板名改名后已失效,且不建网关)。
用法:python3 deploy/bootstrap.py [--dry-run]    --dry-run = 只做 ./ogw check 体检,零副作用
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import DRY, ROOT, step, warn

OGW = ROOT.parent / "ogw"  # 仓库根入口(经 uv 提供的 Python 3.12 运行)


def main() -> None:
    if DRY:
        warn("DRY-RUN 模式:只体检不动手")
        os.execv(str(OGW), [str(OGW), "check"])
    step("① 依赖前置(缺什么装什么,幂等;详见 deploy/deps.py)")
    import deps

    deps.ensure_uv()
    deps.ensure_node()
    deps.ensure_claude()
    step("② 交给 ./ogw up --supervisor systemd(网关栈 + 服务托管 + 模型写入 + 体检)")
    os.execv(str(OGW), [str(OGW), "up", "--supervisor", "systemd"])


if __name__ == "__main__":
    main()
