"""部署技能脚本公共件:仓库定位、复用 deploy/local 的单一来源、安全执行、读管理台 key。

只用标准库,兼容 Python 3.8+:全新服务器装 uv 之前,系统 python3 就要能跑这些脚本。
版本清单、端口、unit 名都从 deploy/local 导入,本目录不另存一份。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parents[1]
REPO = SKILL_DIR.parents[2]  # .claude/skills/<技能> -> 仓库根
PROJECT = REPO / "open-go-work"
DEPLOY = PROJECT / "deploy"
SERVER = PROJECT / "apps" / "server"
APP_ENV = SERVER / ".env"
OGW_STATE = DEPLOY / "local" / ".state"

sys.path.insert(0, str(DEPLOY / "local"))
from shell import APP_PORT, die, find_tool, http_get, info, passed, step, warn  # noqa: E402
from stack_lib import (  # noqa: E402
    MIN_PYTHON,
    REQUIREMENTS,
    Requirement,
    foreign_config_keys,
    format_version,
    parse_version,
    prepend_missing_dirs,
)
from supervisor import UNIT_NAME  # noqa: E402

APP_BASE = f"http://127.0.0.1:{APP_PORT}"
NOT_FOUND_CODE = 127

__all__ = [
    "APP_BASE", "APP_ENV", "DEPLOY", "MIN_PYTHON", "OGW_STATE", "PROJECT", "REPO", "REQUIREMENTS",
    "SERVER", "UNIT_NAME", "Requirement", "api_json", "die", "failed", "find_tool", "foreign_config_keys",
    "format_version", "http_get", "in_platform_session", "info", "parse_version", "passed", "read_admin_key",
    "run_quiet", "step", "tool_env", "warn",
]


def failed(msg: str) -> None:
    """[FAIL] 一行但不退出(检查类脚本要把所有问题一次报全)。"""
    print(f"\033[31m[FAIL]\033[0m {msg}")


def tool_env() -> dict:
    """当前环境 + uv/node 所在目录:刚装完 nvm 时 node 不在 PATH,claude/npm 的 shebang 会失败。"""
    env = dict(os.environ)
    dirs = [str(Path(tool).parent) for tool in map(find_tool, ("uv", "node")) if tool]
    env["PATH"] = prepend_missing_dirs(env.get("PATH", ""), dirs)
    return env


def run_quiet(cmd: list, timeout: float = 30, cwd: Path | None = None) -> tuple:
    """执行命令返回 (退出码, 输出);命令不存在返回 127,超时返回 124,不抛异常。"""
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                                env=tool_env(), check=False)
    except FileNotFoundError:
        return NOT_FOUND_CODE, ""
    except subprocess.TimeoutExpired:
        return 124, f"超时({timeout:g}s)"
    return result.returncode, (result.stdout or "") + (result.stderr or "")


def in_platform_session() -> bool:
    """非空 = 本进程是 open-go-work 服务拉起的会话(重启服务会结束它)。"""
    return bool(os.environ.get("OGW_PACKS_DIR"))


def read_admin_key() -> str:
    """apps/server/.env 里最后一个生效的 OGW_ADMIN_KEY(托管区在末尾,后者覆盖前者);只在本进程内用,不打印。"""
    if not APP_ENV.exists():
        return ""
    value = ""
    for line in APP_ENV.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("OGW_ADMIN_KEY="):
            value = stripped.split("=", 1)[1].strip()
    return value


def api_json(path: str, timeout: float = 8.0) -> tuple:
    """带管理台 key 的本机 GET,返回 (HTTP 状态码, JSON 或 None)。"""
    key = read_admin_key()
    status, body = http_get(f"{APP_BASE}{path}", {"X-Admin-Key": key} if key else None, timeout=timeout)
    try:
        return status, json.loads(body) if body else None
    except ValueError:
        return status, None
