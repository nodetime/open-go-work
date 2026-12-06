"""ogw 的环境与进程小工具:路径常量、统一输出、子进程、探测(仅标准库)。"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NoReturn

HERE = Path(__file__).resolve().parent
DEPLOY = HERE.parent
PROJECT = DEPLOY.parent
SERVER = PROJECT / "apps" / "server"
WEB = PROJECT / "apps" / "web"
STATE = HERE / ".state"

APP_PORT = int(os.environ.get("OGW_LOCAL_APP_PORT", "8300"))
APP_HOST = os.environ.get("OGW_LOCAL_HOST", "0.0.0.0")
_HTTP_POLL_SEC = 2


def info(msg: str) -> None:
    print(f"[INFO] {msg}")


def passed(msg: str) -> None:
    print(f"\033[32m[PASS]\033[0m {msg}")


def warn(msg: str) -> None:
    print(f"\033[33m[WARN]\033[0m {msg}")


def die(msg: str) -> NoReturn:
    print(f"\033[31m[FAIL]\033[0m {msg}")
    sys.exit(1)


def step(msg: str) -> None:
    print(f"\n\033[1m=== {msg}\033[0m")


def run(cmd: list[str], *, cwd: Path | None = None, capture: bool = False) -> str:
    """执行命令,失败即带命令与输出尾部退出。"""
    result = subprocess.run(cmd, cwd=cwd, text=True, capture_output=capture, check=False)
    if result.returncode != 0:
        tail = ((result.stderr or "") + (result.stdout or "")).strip()[-800:] if capture else ""
        die(f"命令失败({result.returncode}):{' '.join(cmd)}\n{tail}")
    return (result.stdout or "").strip() if capture else ""


def find_tool(name: str) -> str | None:
    """PATH -> ~/.local/bin(uv 默认落点)-> nvm 最新版 bin。"""
    candidates = [shutil.which(name), str(Path.home() / ".local" / "bin" / name)]
    nvm = sorted((Path.home() / ".nvm" / "versions" / "node").glob(f"*/bin/{name}"))
    candidates += [str(p) for p in nvm[-1:]]
    return next((c for c in candidates if c and Path(c).exists()), None)


def require_tool(name: str) -> str:
    return find_tool(name) or die(f"缺 {name},先跑 ./ogw check")


def port_open(port: int) -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def http_get(url: str, headers: dict[str, str] | None = None,
             timeout: float = 5) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except (urllib.error.URLError, OSError):
        return 0, ""


def wait_http(url: str, seconds: int, label: str) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        status, _ = http_get(url, timeout=3)
        if 200 <= status < 500:
            passed(f"{label} 就绪({url})")
            return
        time.sleep(_HTTP_POLL_SEC)
    target = "gateway" if "liveliness" in url else "app"
    die(f"{label} {seconds}s 内未就绪:{url}\n  排查:./ogw logs {target}")
