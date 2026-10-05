"""构建信息:进程启动时读一次 git 指纹(commit/branch/时间)。

运行代码即 git 工作区(build 即部署),进程生命周期内不变;
SaaS 化交付时这是定位「客户跑的是哪一版」的唯一凭据。
"""
from __future__ import annotations

import subprocess


def read_git_info(repo_root: str = "../..") -> dict[str, str]:
    """读 git 指纹;任何失败返回 unknown 占位(不炸启动)。"""

    def _git(*args: str) -> str:
        try:
            r = subprocess.run(
                ["git", "-C", repo_root, *args],
                capture_output=True, text=True, timeout=5,
            )
            return r.stdout.strip() if r.returncode == 0 else ""
        except (TimeoutError, FileNotFoundError):
            return ""

    commit = _git("rev-parse", "--short", "HEAD") or "unknown"
    branch = _git("rev-parse", "--abbrev-ref", "HEAD") or "unknown"
    at = _git("log", "-1", "--format=%ci") or ""
    dirty = bool(_git("status", "--porcelain"))
    return {
        "commit": commit, "branch": branch,
        "committed_at": at[:19],  # 去时区尾巴,展示用
        "dirty": "有未提交改动" if dirty else "干净",
    }
