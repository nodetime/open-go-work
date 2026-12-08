"""SOP-0 依赖与版本检查(装 uv 之前也能跑):前置工具与最低版本、Docker、systemd、linger、机器归属。

    python3 .claude/skills/open-go-work-deploy/scripts/preflight.py [--server]

版本清单只读 deploy/local/stack_lib.REQUIREMENTS(与根 README、./ogw check 同源)。
任一 [FAIL] 退出码 1。--server:按服务器要求另查 systemd user 与 linger。
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skill_common import (
    APP_ENV,
    MIN_PYTHON,
    OGW_STATE,
    REQUIREMENTS,
    Requirement,
    failed,
    find_tool,
    foreign_config_keys,
    format_version,
    in_platform_session,
    info,
    parse_version,
    passed,
    run_quiet,
    step,
)

MACHINE_OGW = "ogw"        # ./ogw 管理(有 deploy/local/.state/secrets.env)
MACHINE_MANUAL = "manual"  # 手工配置的服务器(如线上):.env 已由别的方式配好管理台 key 等
MACHINE_FRESH = "fresh"    # 还没部署过
NEXT_STEP = {
    MACHINE_OGW: "./ogw 管理的机器:开发机走 SOP-3(git pull --ff-only && ./ogw up),服务器发版走 SOP-2",
    MACHINE_MANUAL: "手工配置的服务器:发版走 SOP-2(scripts/release.py),不要跑 ./ogw up",
    MACHINE_FRESH: "新机器:补齐上面的 [FAIL] 后走 SOP-1(./ogw up)",
}


def classify_machine(state_exists: bool, env_text: str | None) -> str:
    if state_exists:
        return MACHINE_OGW
    if env_text and foreign_config_keys(env_text):
        return MACHINE_MANUAL
    return MACHINE_FRESH


def judge(requirement: Requirement, version_output: str) -> tuple:
    """(是否满足, 说明)。取不到版本号按不满足处理。"""
    version = parse_version(version_output)
    need = format_version(requirement.minimum)
    if not version:
        return False, f"{requirement.tool} 版本未知(需 {need}+):{requirement.install}"
    if version < requirement.minimum:
        return False, f"{requirement.tool} {format_version(version)} 低于 {need}:{requirement.install}"
    return True, f"{requirement.tool} {format_version(version)}"


def _check_tools(problems: list) -> None:
    step("前置工具与最低版本(来源 deploy/local/stack_lib.REQUIREMENTS)")
    for requirement in REQUIREMENTS:
        path = find_tool(requirement.tool)
        if not path:
            problems.append(requirement.tool)
            failed(f"缺 {requirement.tool}({requirement.purpose}):{requirement.install}")
            continue
        code, output = run_quiet([path, "--version"])
        ok, detail = judge(requirement, output if code == 0 else "")
        if ok:
            passed(detail)
        else:
            problems.append(requirement.tool)
            failed(f"{detail}")
    uv = find_tool("uv")
    want = format_version(MIN_PYTHON)
    if uv and run_quiet([uv, "python", "find", f">={want}"])[0] == 0:
        passed(f"Python {want}+ 可用(uv 管理)")
    else:
        info(f"Python {want}+:不用装,uv 首次运行时自动下载")


def _check_docker(problems: list) -> None:
    step("Docker")
    if run_quiet(["docker", "compose", "version"])[0] != 0:
        problems.append("docker compose")
        failed("缺 docker compose v2:Linux 用 curl -fsSL https://get.docker.com | sudo sh(需 sudo,先问用户)")
        return
    if run_quiet(["docker", "info"])[0] != 0:
        problems.append("docker 权限")
        failed('当前用户跑不了 docker info:sudo usermod -aG docker "$USER" 后重新登录')
        return
    passed("docker compose v2 可用,当前用户可直接执行 docker")


def _check_server(problems: list) -> None:
    step("服务器托管(systemd user + linger)")
    if run_quiet(["systemctl", "--user", "show-environment"])[0] != 0:
        problems.append("systemd user")
        failed("拿不到 systemd user:用部署用户直接 SSH 登录(su / sudo -i 切换的会话没有)")
    else:
        passed("systemd user 可用")
    user = getpass.getuser()
    code, output = run_quiet(["loginctl", "show-user", user, "--property=Linger", "--value"])
    if code == 0 and output.strip() == "yes":
        passed("linger 已开启(开机自启、退出登录不停)")
    else:
        problems.append("linger")
        failed(f"未开 linger:sudo loginctl enable-linger {user}(需 sudo,先问用户)")


def main() -> None:
    parser = argparse.ArgumentParser(description="open-go-work 部署前置检查")
    parser.add_argument("--server", action="store_true", help="按服务器要求另查 systemd user 与 linger")
    args = parser.parse_args()
    step("执行环境")
    info(f"脚本解释器:python {sys.version.split()[0]}(系统 python3 3.8+ 即可)")
    info("平台会话:是(重启服务会结束本轮)" if in_platform_session() else "平台会话:否")
    machine = classify_machine((OGW_STATE / "secrets.env").exists(),
                               APP_ENV.read_text(encoding="utf-8") if APP_ENV.exists() else None)
    info(f"机器归属:{machine}")
    problems: list = []
    _check_tools(problems)
    _check_docker(problems)
    if args.server:
        _check_server(problems)
    step("结论")
    info(NEXT_STEP[machine])
    if problems:
        failed(f"{len(problems)} 项未通过:{', '.join(problems)}")
        sys.exit(1)
    passed("全部通过")


if __name__ == "__main__":
    main()
