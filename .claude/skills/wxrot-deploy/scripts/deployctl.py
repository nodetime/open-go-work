#!/usr/bin/env python3
"""部署薄封装:转发到 deploy/ 的唯一事实脚本(本文件不含任何部署逻辑)。

用法:python3 deployctl.py {bootstrap|update|doctor} [额外参数原样透传]
"""
from __future__ import annotations

import runpy
import sys
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[4] / "deploy"
ACTIONS = {"bootstrap": "bootstrap.py", "update": "update.py", "doctor": "doctor.py"}


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] not in ACTIONS:
        print(__doc__)
        sys.exit(2 if len(sys.argv) > 1 else 0)
    action = sys.argv[1]
    sys.argv = [str(DEPLOY / ACTIONS[action])] + sys.argv[2:]
    runpy.run_path(sys.argv[0], run_name="__main__")


if __name__ == "__main__":
    main()
