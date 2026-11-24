#!/usr/bin/env python3
"""open-go-work 升级发版:pull → 依赖 → 构建 → 迁移 → restart → 验证关卡。

验证铁律(与部署纪律同源,固化进脚本):
  restart 后必须 build 指纹 == 目标 commit 且 /health 200——
  is-active 不算数;失败自动吐 journal 尾部免二次排查。
  迁移先于 restart:新代码起手就要的列,旧库给不出(2026-10-17
  615f49c 发版漏跑 e011,turn_event 落库断 3 分钟,实案)。
用法:python3 deploy/update.py [--skip-pull]
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    SERVER, WEB, admin_key, fail, http_json, ok, port_open, run, step, warn,
)

PORT = 8300


def target_commit() -> str:
    root = Path(__file__).resolve().parent.parent
    out = run(["git", "-C", str(root), "rev-parse", "HEAD"], capture=True)
    return (out or "")[:7]


def journal_tail(n: int = 25) -> str:
    try:
        r = subprocess.run(
            ["journalctl", "--user", "-u", "open-go-work", "-n", str(n),
             "--no-pager", "-o", "cat"],
            capture_output=True, text=True, check=False,
        )
        return r.stdout
    except Exception:
        return "(journalctl 不可用)"


def migrate() -> None:
    step("⑤ 数据库迁移(alembic upgrade head——schema 先于新代码就位)")
    run(["uv", "run", "alembic", "upgrade", "head"], check=True, cwd=str(SERVER))


def verify(expected: str) -> None:
    step("⑦ 验证关卡(指纹 + health;is-active 不算数)")
    base = f"http://127.0.0.1:{PORT}"
    hdr = {"X-Admin-Key": admin_key()} if admin_key() else {}
    for i in range(20):  # 最多等 60s 起稳
        if port_open(PORT):
            health = http_json(f"{base}/health")
            build = http_json(f"{base}/api/build", headers=hdr)
            if health and build and build.get("commit", "").startswith(expected):
                ok(f"上线确认:build {build['commit'][:7]} == {expected},health OK")
                return
        time.sleep(3)
    fail(f"验证未通过(60s):期望指纹 {expected}\n--- journal 尾部 ---\n{journal_tail()}")


def main() -> None:
    root = Path(__file__).resolve().parent.parent
    step("⓪ 依赖前置(缺则自动装,幂等)")
    import deps

    deps.ensure_uv()
    deps.ensure_node()
    if "--skip-pull" not in sys.argv:
        step("① 拉取最新代码")
        run(["git", "-C", str(root), "pull", "--ff-only"])
    expected = target_commit()
    step(f"② 目标版本:{expected}")
    step("③ 后端依赖(uv sync;gateway extra 必带——uv 精确同步,漏了会把 litellm 卸掉)")
    run(["uv", "sync", "--group", "dev", "--extra", "gateway"],
        check=True, cwd=str(SERVER))
    step("④ 前端构建")
    run(["npm", "run", "build", "--prefix", str(WEB)], check=True)
    migrate()
    step("⑥ 重启服务(优雅关停 120s:在途轮排干,CC 是子进程)")
    run(["systemctl", "--user", "restart", "open-go-work"])
    verify(expected)
    warn("若在途任务被排干打断,相关轮次会标 ⏹ 已中断——用户重发即可")


if __name__ == "__main__":
    main()
