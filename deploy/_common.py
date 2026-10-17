"""部署脚本公共库:仅标准库(bootstrap 场景新机无第三方包,零依赖可跑)。"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

# deploy/ 的父目录即仓库根(monorepo)
ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "wx-rot-cc" / "apps" / "server"
WEB = ROOT / "wx-rot-cc" / "apps" / "web"

DRY = "--dry-run" in sys.argv  # 全局干跑:只打印将执行的动作


def _subprocess_env() -> dict:
    """非交互 shell(SSH 脚本/cron)常缺 XDG_RUNTIME_DIR,连不上
    systemd user bus——systemctl/--user 全线挂。缺则补 /run/user/<uid>。"""
    env = dict(os.environ)
    if not env.get("XDG_RUNTIME_DIR"):
        runtime = f"/run/user/{os.getuid()}"
        if Path(runtime).is_dir():
            env["XDG_RUNTIME_DIR"] = runtime
    return env


def ok(msg: str) -> None:
    print(f"\033[32m✓\033[0m {msg}")


def warn(msg: str) -> None:
    print(f"\033[33m⚠\033[0m {msg}")


def fail(msg: str) -> None:
    print(f"\033[31m✗\033[0m {msg}")
    sys.exit(1)


def step(msg: str) -> None:
    print(f"\033[1m== {msg}\033[0m")


def run(cmd: list[str], *, check: bool = True, capture: bool = False, cwd=None):
    """执行命令;DRY 模式只打印。capture=True 返回 stdout 文本。"""
    shown = " ".join(str(c) for c in cmd)
    if DRY:
        print(f"\033[2m[dry-run] {shown}\033[0m")
        return ""
    r = subprocess.run(
        cmd, check=False, capture_output=capture, text=True, cwd=cwd,
        env=_subprocess_env(),
    )
    if check and r.returncode != 0:
        err = getattr(r, "stderr", "") or ""
        fail(f"命令失败({r.returncode}):{shown}\n{err.strip()[:500]}")
    return r.stdout.strip() if capture else None


def which(name: str) -> str | None:
    return shutil.which(name)


def ensure_cmd(name: str, hint: str) -> str:
    """找命令:PATH → ~/.local/bin(uv 默认安装位)→ nvm bin(node 系)。"""
    for c in (which(name),
              str(home() / ".local" / "bin" / name),
              str(Path(node_bin_dir()) / name)):
        if c and Path(c).exists():
            return c
    fail(f"缺命令 {name}:{hint}")
    return ""


def python3() -> str:
    return sys.executable or "python3"


def home() -> Path:
    return Path.home()


def port_open(port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def http_json(url: str, headers: dict[str, str] | None = None, timeout: float = 3.0):
    """GET 并解析 JSON;失败返回 None(体检不因网络抖动中断)。"""
    import json
    import urllib.request

    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:
        return None


def admin_key(env_file: Path | None = None) -> str:
    """从 .env 读管理键(仅本脚本内使用,不打印)。"""
    p = env_file or (SERVER / ".env")
    if not p.exists():
        return ""
    for line in p.read_text().splitlines():
        if line.startswith("WXROT_ADMIN_KEY="):
            return line.split("=", 1)[1].strip()
    return ""


def unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / "wx-rot-cc.service"


def node_bin_dir() -> str:
    """探测 node bin 目录:nvm 优先(claude CLI 挂在 nvm 下),回退系统。"""
    for candidate in [
        os.environ.get("WXROT_NODE_BIN", ""),
        str(sorted(Path.home().glob(".nvm/versions/node/*/bin"))[-1])
        if any(Path.home().glob(".nvm/versions/node/*/bin"))
        else "",
    ]:
        if candidate and (Path(candidate) / "node").exists():
            return candidate
    return str(Path("/usr/bin"))


def default_port() -> int:
    env = SERVER / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith("WXROT_GATEWAY_PORT"):
                continue  # 网关口不是服务口
    return 8300  # 服务端口固定 8300(README/前端代理同源约定)
