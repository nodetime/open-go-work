#!/usr/bin/env python3
"""依赖前置检查与自动安装(幂等)——所有部署动作的第 0 步。

检查项:python3 ≥3.12 / uv / node 24(nvm) / claude CLI。
缺什么装什么;已装跳过;--check 只报告不安装(体检口径,doctor 复用)。
用法:python3 deploy/deps.py [--check]
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import DRY, home, ok, run, step, warn, which  # noqa: E402


def nvm_versions() -> list[Path]:
    return sorted((home() / ".nvm" / "versions" / "node").glob("*/bin"))


def detect_uv() -> str:
    for c in (which("uv"), str(home() / ".local" / "bin" / "uv")):
        if c and Path(c).exists():
            return c
    return ""


def detect_node_bin() -> str:
    """node bin 目录:nvm 最新版优先,回退系统 PATH。"""
    nv = nvm_versions()
    if nv:
        return str(nv[-1])
    if which("node"):
        return str(Path(which("node")).parent)  # type: ignore[arg-type]
    return ""


def detect_claude() -> str:
    nb = detect_node_bin()
    cand = Path(nb, "claude") if nb else None
    if cand and cand.exists():
        return str(cand)
    w = which("claude")
    return w or ""


def ensure_python() -> bool:
    good = sys.version_info >= (3, 12)
    (ok if good else warn)(
        f"python3 {sys.version.split()[0]}"
        + ("" if good else "(低于 3.12 不影响:服务所需的 Python 3.12 由 uv 自动下载;"
                           "系统 python3 只用来跑本脚本)"))
    return good


def ensure_uv() -> str:
    uv = detect_uv()
    if uv:
        ok(f"uv 已装:{uv}")
        return uv
    step("装 uv(官方脚本 → ~/.local/bin)")
    run(["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"])
    return str(home() / ".local" / "bin" / "uv")


def ensure_node() -> str:
    nb = detect_node_bin()
    if nb and (Path(nb) / "node").exists():
        ok(f"node 已装:{nb}")
        return nb
    step("装 Node 24(nvm 用户级;一条命令内 source+install,免二次跑)")
    run(["sh", "-c",
         "curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.1/install.sh | bash "
         "&& export NVM_DIR=\"$HOME/.nvm\" && . \"$NVM_DIR/nvm.sh\" && nvm install 24"])
    nb = detect_node_bin()
    if not nb:
        warn("nvm 安装后未探测到 node:请重跑本脚本(幂等会接着走)")
    return nb


def ensure_claude() -> str:
    claude = detect_claude()
    if claude:
        ok(f"claude CLI 已装:{claude}")
        return claude
    nb = detect_node_bin()
    if not nb:
        warn("先有 node 才能装 claude CLI;重跑本脚本会按序补齐")
        return ""
    step("装 claude CLI(npm 全局,进 nvm bin)")
    run(["sh", "-c", f"export PATH={nb}:$PATH && npm install -g @anthropic-ai/claude-code"])
    return detect_claude()


def main() -> None:
    check_only = "--check" in sys.argv
    if DRY or check_only:
        mode = "CHECK(只报告)" if check_only else "DRY-RUN"
        warn(f"{mode} 模式:不安装")
    step("① python3")
    ensure_python()
    step("② uv")
    ensure_uv() if not (DRY or check_only) else (ok(detect_uv()) if detect_uv() else warn("uv 缺失"))
    step("③ node 24(nvm)")
    ensure_node() if not (DRY or check_only) else (ok(detect_node_bin()) if detect_node_bin() else warn("node 缺失"))
    step("④ claude CLI")
    ensure_claude() if not (DRY or check_only) else (ok(detect_claude()) if detect_claude() else warn("claude CLI 缺失"))
    print("\n依赖就绪:后续动作 bootstrap / update 可直接跑"
          if not (DRY or check_only) else "\n(check 模式结束;补装跑 python3 deploy/deps.py)")


if __name__ == "__main__":
    main()
