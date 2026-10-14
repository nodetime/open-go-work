#!/usr/bin/env python3
"""wx-rot-cc 单机体检:12 项逐查,只读零副作用,输出人类/数字员工双读报告。

用法:python3 deploy/doctor.py
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    SERVER, admin_key, http_json, node_bin_dir, ok, port_open, unit_path,
    warn, which,
)

PORT = 8300
RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    RESULTS.append((name, passed, detail))
    mark = "\033[32m✓\033[0m" if passed else "\033[31m✗\033[0m"
    print(f"{mark} {name}" + (f"  {detail}" if detail else ""))


def sysctl(*args: str) -> str:
    r = subprocess.run(["systemctl", "--user", *args, "wx-rot-cc"],
                       capture_output=True, text=True, check=False)
    return (r.stdout or r.stderr).strip()


def main() -> None:
    print(f"wx-rot-cc 体检({SERVER})\n")
    # 1-3 依赖
    py = which("python3") or which("python")
    check("python3 ≥3.12", bool(py) and sys.version_info >= (3, 12),
          sys.version.split()[0] if py else "未找到")
    uv_path = which("uv") or str(Path.home() / ".local" / "bin" / "uv")
    check("uv", Path(uv_path).exists(), uv_path if Path(uv_path).exists() else "缺(跑 bootstrap 自动装)")
    nb = node_bin_dir()
    check("node/nvm bin", Path(nb, "node").exists() or which("node") is not None, nb)
    claude = Path(nb, "claude")
    check("claude CLI", claude.exists() or which("claude") is not None,
          str(claude) if claude.exists() else "缺(bootstrap 自动装)")
    # 4-5 装配
    check("后端 venv", (SERVER / ".venv" / "bin" / "python").exists(),
          "uv sync 产物")
    check(".env 配置", (SERVER / ".env").exists(),
          "有" if (SERVER / ".env").exists() else "缺(bootstrap 起草)")
    # 6-7 服务
    check("systemd unit", unit_path().exists(),
          str(unit_path()) if unit_path().exists() else "缺(bootstrap 安装)")
    active = sysctl("is-active")
    check("服务状态", active == "active", active)
    # 8-10 在线
    check(f"端口 {PORT}", port_open(PORT))
    hdr = {"X-Admin-Key": admin_key()} if admin_key() else {}
    health = http_json(f"http://127.0.0.1:{PORT}/health")
    check("/health", bool(health), str(health or ""))
    build = http_json(f"http://127.0.0.1:{PORT}/api/build", headers=hdr)
    check("build 指纹", bool(build),
          f"{build.get('commit', '?')[:7]} {build.get('branch', '')}" if build else "API 不通或 key 错")
    # 11-12 数据
    data = SERVER / "data"
    check("数据目录", (data / "wxrot.db").exists(),
          "wxrot.db " + ("在" if (data / "wxrot.db").exists() else "缺"))
    creds = data / "creds.json"
    check("iLink 凭据(已绑微信)", creds.exists(),
          "已绑定" if creds.exists() else "未绑定(管理台扫码)")

    bad = [n for n, p, _ in RESULTS if not p]
    print(f"\n{'全部通过 ✅' if not bad else f'{len(bad)} 项未过 ❌:' + '; '.join(bad)}")
    if bad:
        print("排障参考:.claude/skills/wxrot-deploy/references/runbook.md")


if __name__ == "__main__":
    main()
