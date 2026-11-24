#!/usr/bin/env python3
"""open-go-work 新机一键部署(幂等,可重复跑;--dry-run 只打印不动手)。

前置:裸 Ubuntu + python3(本脚本仅标准库)。依次:
  依赖(uv/node/claude CLI,只装缺的)→ 后端 uv sync → .env 起草 →
  前端构建 → systemd unit 实例化安装 → 起服务 → 健康验证。
用法:python3 deploy/bootstrap.py [--dry-run]
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _common import (  # noqa: E402
    DRY, ROOT, SERVER, WEB, ensure_cmd, fail, home, node_bin_dir, ok,
    run, step, unit_path, warn,
)

PORT = 8300


def backend() -> None:
    step("后端依赖(uv sync,含 dev 组)")
    uv = ensure_cmd("uv", "重跑本脚本自动安装;或手动 curl astral.sh/uv 安装")
    run([uv, "sync", "--group", "dev"], check=True)
    env = SERVER / ".env"
    if not env.exists():
        src = ROOT / "deploy" / "env.example"
        run(["cp", str(src), str(env)])
        warn(".env 已起草:公网部署必改 ADMIN_KEY/ADMIN_PASSWORD 再起服务")
    else:
        ok(".env 已存在,跳过(不覆盖)")


def frontend() -> None:
    step("前端构建(npm → dist,server 自动托管)")
    npm = ensure_cmd("npm", "先装 Node(本脚本上一步自动装)")
    run([npm, "install", "--prefix", str(WEB)])
    run([npm, "run", "build", "--prefix", str(WEB)])
    if (WEB / "dist" / "index.html").exists() or DRY:
        ok("dist 构建完成")
    else:
        fail("dist/index.html 缺失,检查 npm run build 输出")


def systemd_unit() -> None:
    step("systemd user unit 实例化安装")
    tpl = (ROOT / "deploy" / "systemd" / "open-go-work.service").read_text()
    uv = ensure_cmd("uv", "先跑依赖安装步骤")
    content = (
        tpl.replace("{{SERVER_DIR}}", str(SERVER))
        .replace("{{UV_BIN}}", uv)
        .replace("{{NODE_BIN}}", node_bin_dir())
        .replace("{{PORT}}", str(PORT))
        .replace("{{HOME}}", str(home()))
    )
    if DRY:
        print(f"[dry-run] 写入 {unit_path()}\n{content}")
        return
    unit_path().parent.mkdir(parents=True, exist_ok=True)
    unit_path().write_text(content)
    run(["systemctl", "--user", "daemon-reload"])
    run(["systemctl", "--user", "enable", "--now", "open-go-work"])
    ok("服务已安装并启动(扫码绑定:浏览器开 http://<ip>:8300/ → 管理台 → 绑定微信)")


def main() -> None:
    if DRY:
        warn("DRY-RUN 模式:只打印将执行的动作,零副作用")
    step("① 依赖前置(检查+自动装,幂等;详见 deploy/deps.py)")
    import deps

    deps.ensure_uv()
    deps.ensure_node()
    deps.ensure_claude()
    step("② 后端装配")
    backend()
    step("③ 前端构建")
    frontend()
    step("④ systemd 落位与启动")
    systemd_unit()
    if not DRY:
        print("\n下一步:浏览器开管理台 → 登录 → 「绑定微信」扫码。"
              "验证与排障:python3 deploy/doctor.py")


if __name__ == "__main__":
    main()
