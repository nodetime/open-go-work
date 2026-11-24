#!/usr/bin/env python3
"""open-go-work 单机体检:12 项逐查,只读零副作用,输出人类/数字员工双读报告。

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
    r = subprocess.run(["systemctl", "--user", *args, "open-go-work"],
                       capture_output=True, text=True, check=False)
    return (r.stdout or r.stderr).strip()


def main() -> None:
    print(f"open-go-work 体检({SERVER})\n")
    # 1-3 依赖
    import deps

    py = which("python3") or which("python")
    check("python3 ≥3.12", bool(py) and sys.version_info >= (3, 12),
          sys.version.split()[0] if py else "未找到")
    uv_path = deps.detect_uv()
    check("uv", bool(uv_path), uv_path or "缺 → python3 deploy/deps.py 自动装")
    nb = deps.detect_node_bin()
    check("node/nvm bin", bool(nb) and (Path(nb) / "node").exists(), nb or "缺 → python3 deploy/deps.py")
    claude = deps.detect_claude()
    check("claude CLI", bool(claude), claude or "缺 → python3 deploy/deps.py")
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
    check("数据目录", (data / "open-go-work.db").exists(),
          "open-go-work.db " + ("在" if (data / "open-go-work.db").exists() else "缺"))
    creds = data / "creds.json"
    check("iLink 凭据(已绑微信)", creds.exists(),
          "已绑定" if creds.exists() else "未绑定(管理台扫码)")

    bad = [n for n, p, _ in RESULTS if not p]
    print(f"\n{'全部通过 ✅' if not bad else f'{len(bad)} 项未过 ❌:' + '; '.join(bad)}")
    if bad:
        print("排障参考:.claude/skills/open-go-work-deploy/references/runbook.md")


if __name__ == "__main__":
    main()
