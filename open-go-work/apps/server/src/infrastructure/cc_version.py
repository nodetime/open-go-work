"""npm 全局包 @anthropic-ai/claude-code 的版本管理器。

关键事实:npm 替换的是磁盘文件,正在跑的 claude 进程不受影响,
新版本自下一个子进程(下一次对话/定时任务)生效——升级动作
对服务进程零扰动,也不需要重启服务。
"""
from __future__ import annotations

import json
import re
import subprocess

PKG = "@anthropic-ai/claude-code"
_VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
_EXTRACT_RE = re.compile(r"\d+\.\d+\.\d+")  # 从 "2.1.263 (Claude Code)" 抽版本


class CCVersionError(RuntimeError):
    """版本探测/安装失败。"""


def valid_version(v: str) -> bool:
    return bool(_VERSION_RE.match(v))


class NpmCCVersionManager:
    def __init__(self, timeout: int = 300) -> None:
        self._timeout = timeout

    def _run(self, *argv: str) -> str:
        try:
            r = subprocess.run(
                argv, capture_output=True, text=True, timeout=self._timeout
            )
        except (TimeoutError, FileNotFoundError) as e:
            raise CCVersionError(f"{' '.join(argv[:2])} 执行失败: {e}") from e
        if r.returncode != 0:
            raise CCVersionError(
                f"{' '.join(argv[:3])} 退出码 {r.returncode}: {r.stderr.strip()[:300]}"
            )
        return r.stdout.strip()

    def current(self) -> str:
        m = _EXTRACT_RE.search(self._run("claude", "--version"))
        if not m:
            raise CCVersionError("claude --version 输出无法解析版本号")
        return m.group()

    def latest(self) -> str:
        out = self._run("npm", "view", PKG, "version")
        if not valid_version(out):
            raise CCVersionError(f"npm view 返回异常: {out[:100]}")
        return out

    def versions(self, limit: int = 30) -> list[str]:
        out = self._run("npm", "view", PKG, "versions", "--json")
        try:
            raw = json.loads(out)
        except json.JSONDecodeError as e:
            raise CCVersionError(f"版本列表解析失败: {out[:100]}") from e
        stable = [v for v in raw if valid_version(str(v))]
        return stable[-limit:][::-1]  # 新 → 旧

    def install(self, version: str) -> None:
        if not valid_version(version):
            raise CCVersionError(f"非法版本号: {version}")
        self._run(
            "npm", "install", "-g", f"{PKG}@{version}",
            "--no-fund", "--no-audit",
        )
