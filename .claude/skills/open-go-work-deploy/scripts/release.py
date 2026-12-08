"""SOP-2 服务器发版编排:只读预检 -> 选路 -> 执行 deploy/update.py。默认只出计划,--yes 才执行。

    python3 .claude/skills/open-go-work-deploy/scripts/release.py          # 只读预检 + 发版计划
    python3 .claude/skills/open-go-work-deploy/scripts/release.py --yes    # 执行(平台会话先取得用户确认)
    python3 .claude/skills/open-go-work-deploy/scripts/release.py --rollback <提交> [--yes]   # 回滚(SOP-5)

选路:平台会话(OGW_PACKS_DIR 非空)-> systemd 临时任务,重启后照常跑完,启动后立即结束本轮;
服务外 -> 前台跑 update.py;后台进程托管的开发机 -> 不发版,改用 git pull --ff-only && ./ogw up。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skill_common import (
    OGW_STATE,
    PROJECT,
    REPO,
    UNIT_NAME,
    api_json,
    failed,
    find_tool,
    in_platform_session,
    info,
    passed,
    run_quiet,
    step,
    tool_env,
    warn,
)
from stack_lib import prepend_missing_dirs

ROUTE_TRANSIENT = "transient"
ROUTE_FOREGROUND = "foreground"
ROUTE_DEV = "dev"
ROUTE_NO_UNIT = "no-unit"
DEFAULT_DELAY_SEC = 60  # 给平台会话留出回复用户并结束本轮的时间
SYSTEM_PATH = "/usr/local/bin:/usr/bin:/bin"
RISKY_PATHS = ("open-go-work/apps/server/migrations", "open-go-work/deploy/systemd")
RELEASE_SCRIPT = """set -euo pipefail
sleep {delay}
cd "$1/open-go-work"
test -z "$(git status --porcelain)"
test "$(git rev-parse --abbrev-ref HEAD)" = main
git pull --ff-only
python3 deploy/update.py --skip-pull
"""
ROLLBACK_SCRIPT = """set -euo pipefail
sleep {delay}
cd "$1/open-go-work"
test -z "$(git status --porcelain)"
git checkout --detach {target}
python3 deploy/update.py --skip-pull
"""
_COMMIT_RE = re.compile(r"^[0-9a-f]{7,40}$")
MIGRATIONS = "open-go-work/apps/server/migrations"


@dataclass
class Precheck:
    ok: bool = True
    commits: list = field(default_factory=list)
    plan: ReleasePlan = field(default_factory=lambda: ReleasePlan(False))


# 「需要发版」的三种原因。是否要发版不能只看本地相对 GitHub:代码可能已经拉到磁盘,
# 但线上跑的还是上一个提交(2026-12-08 实案——平台会话先手动 git pull 再发版,旧版脚本
# 据此判「无需发版」直接退出,服务没被动过)。
REASON_BEHIND = "behind"            # 本地落后 GitHub,要拉代码
REASON_NOT_LIVE = "not_live"        # 线上运行的提交不是本地 HEAD,代码没生效
REASON_UNKNOWN_BUILD = "unknown"    # 读不到线上版本(服务未起/key 不对):不拦,按需要发版处理


@dataclass(frozen=True)
class ReleasePlan:
    needed: bool
    reason: str = ""


def running_matches_head(running: str | None, head: str) -> bool:
    """/api/build 给的是短号(7 位),本地 HEAD 是 40 位:按前缀比。

    任一侧为空、或短号不是 HEAD 的前缀,都算不匹配——拿不准时宁可多判一次「需要发版」
    (多跑一次 update.py 只是多一次重启),也不要漏掉一次没生效的代码。
    """
    if not running or not head:
        return False
    return head.startswith(running) and len(running) >= 7


def plan_release(*, behind: int, running_commit: str | None, head: str) -> ReleasePlan:
    """是否需要发版(纯逻辑,供 prechecks 调用)。

    behind:本地落后 GitHub 的提交数;running_commit:/api/build 报的线上提交(读不到为 None);
    head:本地 HEAD 完整提交号。head 故意不给默认值——拿什么当基准必须由调用方明说。
    「要拉代码」和「代码已在磁盘但没生效」是两个独立的事实,任一成立就要发版。
    """
    if behind > 0:
        return ReleasePlan(True, REASON_BEHIND)
    if running_commit is None:
        return ReleasePlan(True, REASON_UNKNOWN_BUILD)
    if not running_matches_head(running_commit, head):
        return ReleasePlan(True, REASON_NOT_LIVE)
    return ReleasePlan(False)


def decide_route(in_service: bool, supervisor_mode: str | None, unit_loaded: bool) -> str:
    if supervisor_mode == "process":
        return ROUTE_DEV
    if not unit_loaded:
        return ROUTE_NO_UNIT
    return ROUTE_TRANSIENT if in_service else ROUTE_FOREGROUND


def build_release_script(delay_sec: int, rollback_to: str | None = None) -> str:
    """临时任务脚本。发版:先拉代码再跑 update.py --skip-pull,执行的是新版发版脚本;
    回滚:checkout 到目标提交再跑。目标会写进脚本,只收十六进制提交号,杜绝命令注入。"""
    if rollback_to is None:
        return RELEASE_SCRIPT.format(delay=delay_sec)
    if not _COMMIT_RE.match(rollback_to):
        raise ValueError(f"回滚目标必须是 7-40 位十六进制提交号:{rollback_to!r}")
    return ROLLBACK_SCRIPT.format(delay=delay_sec, target=rollback_to)


def _git(*args: str, timeout: float = 30) -> tuple:
    return run_quiet(["git", "-C", str(REPO), *args], timeout=timeout)


def prechecks() -> Precheck:
    """全部只读(fetch 只更新远端引用)。任一硬条件不满足即 ok=False。"""
    result = Precheck()
    step("只读预检")
    checks = [
        (_git("status", "--porcelain")[1].strip() == "", "工作区干净", "工作区有未提交改动,先处理再发版"),
        (_git("rev-parse", "--abbrev-ref", "HEAD")[1].strip() == "main", "当前在 main", "当前不在 main"),
        (_git("fetch", "origin", timeout=90)[0] == 0, "已获取 GitHub 最新引用", "git fetch origin 失败"),
    ]
    for ok, good, bad in checks:
        (passed if ok else failed)(good if ok else bad)
        result.ok = result.ok and ok
    if not result.ok:
        return result
    ahead = _git("rev-list", "--count", "origin/main..HEAD")[1].strip()
    if ahead != "0":
        failed(f"本机领先 GitHub {ahead} 个提交:先问用户如何处理,不要直接发版")
        result.ok = False
        return result
    result.commits = [line for line in _git("log", "--oneline", "HEAD..origin/main")[1].splitlines() if line]
    head = _git("rev-parse", "HEAD")[1].strip()
    behind = _git("rev-list", "--count", "HEAD..origin/main")[1].strip()
    running = running_commit()
    result.plan = plan_release(behind=int(behind or 0), running_commit=running, head=head)
    if result.plan.reason == REASON_BEHIND:
        info(f"本地落后 GitHub {behind} 个提交,线上运行 {running or '未知'}")
    elif result.plan.reason == REASON_NOT_LIVE:
        info(f"本地已是 GitHub 最新,但线上运行的还是 {running},不是本地 HEAD {head[:7]}:"
             "代码已在磁盘、尚未生效,仍需发版")
    elif result.plan.reason == REASON_UNKNOWN_BUILD:
        warn("读不到线上运行的版本(服务未起或管理台 key 不对):按需要发版处理")
    else:
        info(f"本地与 GitHub 一致,线上运行的已是 {head[:7]}")
    risky = [line for line in _git("diff", "--name-only", "HEAD", "origin/main", "--", *RISKY_PATHS)[1].splitlines()
             if line]
    if any(path.startswith(MIGRATIONS) for path in risky):
        warn("本次含数据库迁移:发版会执行;回滚到迁移之前的版本需要人工评估,先告诉用户")
    if any("/deploy/systemd/" in path for path in risky):
        warn("本次改了 systemd 模板:update.py 不会重写 unit,./ogw 机器另跑 ./ogw up,手工配置的服务器人工改")
    _report_in_flight()
    return result


def rollback_prechecks(target: str) -> bool:
    """回滚预检(只读):工作区干净、目标提交在本地;跨越数据库迁移与被覆盖的运行时数据给出提示。"""
    step(f"只读预检(回滚到 {target})")
    clean = _git("status", "--porcelain")[1].strip() == ""
    (passed if clean else failed)("工作区干净" if clean else "工作区有未提交改动,先处理再回滚")
    exists = _git("cat-file", "-e", f"{target}^{{commit}}")[0] == 0
    (passed if exists else failed)(f"目标提交 {target} 存在" if exists
                                   else f"本地找不到提交 {target}:先 git fetch origin")
    if clean and exists:
        if [line for line in _git("diff", "--name-only", target, "HEAD", "--", MIGRATIONS)[1].splitlines() if line]:
            warn("回滚跨越数据库迁移:迁移只前滚,降级要人工评估。先告诉用户,不要直接执行")
        warn("checkout 会用目标版本的入库文件覆盖同路径的被忽略目录(如曾移出仓库、仍被授权的技能包):先复制备份")
    _report_in_flight()
    return clean and exists


def running_commit() -> str | None:
    """线上正在运行的提交(取 /api/build)。读不到返回 None,由调用方决定如何处理。"""
    status, body = api_json("/api/build")
    commit = (body or {}).get("commit") if status == 200 else None
    return str(commit).strip() or None if commit else None


def _report_in_flight() -> None:
    status, busy = api_json("/api/im-busy")
    running = sum(1 for r in (busy or {}).get("running", []) if r.get("running")) if status == 200 else -1
    if running < 0:
        warn("读不到在途任务(服务未运行或管理台 key 不对);update.py 重启前仍会等待排空")
    else:
        note = "(平台会话时其中一个是你自己)" if in_platform_session() else ""
        info(f"在途任务 {running} 个{note};update.py 重启前会等它们排空")


def _launch_transient(delay_sec: int, rollback_to: str | None = None) -> None:
    unit = f"ogw-{'rollback' if rollback_to else 'release'}-{time.strftime('%m%d%H%M%S')}"
    script = Path("/tmp") / f"{unit}.sh"
    script.write_text(build_release_script(delay_sec, rollback_to), encoding="utf-8")
    dirs = [str(Path(tool).parent) for tool in map(find_tool, ("uv", "node")) if tool]
    code, output = run_quiet(["systemd-run", "--user", "--collect", f"--unit={unit}",
                              f"--setenv=PATH={prepend_missing_dirs(SYSTEM_PATH, dirs)}",
                              "/bin/bash", str(script), str(REPO)])
    if code != 0:
        failed(f"临时任务没有启动:{output.strip()[-300:]}")
        sys.exit(1)
    passed(f"已启动发版临时任务 {unit}({delay_sec} 秒后开始)")
    expect = f" --expect {rollback_to}" if rollback_to else ""
    info("现在告诉用户单元名与重启时间点,然后立即结束本轮,不要等待或轮询;"
         f"重启后的新一轮运行 scripts/verify.py --unit {unit}{expect}")


def _run_foreground(rollback_to: str | None = None) -> None:
    update = [sys.executable, "deploy/update.py"]
    if rollback_to:
        step(f"回滚:checkout {rollback_to} 后前台执行 deploy/update.py --skip-pull")
        if run_quiet(["git", "-C", str(REPO), "checkout", "--detach", rollback_to])[0] != 0:
            failed(f"git checkout --detach {rollback_to} 失败")
            sys.exit(1)
        update.append("--skip-pull")
    else:
        step("前台执行 deploy/update.py(含 git pull --ff-only)")
    code = subprocess.run(update, cwd=PROJECT, env=tool_env(), check=False).returncode
    if code != 0:
        failed(f"update.py 失败,退出码 {code};按 references/runbook.md 排查,必要时走 SOP-5 回滚")
        sys.exit(code)
    passed("update.py 完成;再运行 scripts/verify.py 做发版后核验")


def main() -> None:
    parser = argparse.ArgumentParser(description="open-go-work 服务器发版编排")
    parser.add_argument("--yes", action="store_true", help="执行发版(默认只做只读预检并给出计划)")
    parser.add_argument("--delay", type=int, default=DEFAULT_DELAY_SEC, help="临时任务启动前等待的秒数")
    parser.add_argument("--rollback", metavar="COMMIT", help="回滚到指定提交(SOP-5),同样默认只出计划")
    args = parser.parse_args()
    mode_file = OGW_STATE / "supervisor"
    mode = mode_file.read_text().strip() if mode_file.exists() else None
    unit_loaded = run_quiet(["systemctl", "--user", "cat", UNIT_NAME])[0] == 0
    route = decide_route(in_platform_session(), mode, unit_loaded)
    if route == ROUTE_DEV:
        info("后台进程托管的开发机不走本脚本:发版 git pull --ff-only && ./ogw up;回滚 git checkout <提交> && ./ogw up")
        return
    if route == ROUTE_NO_UNIT:
        failed(f"找不到 systemd user unit {UNIT_NAME}:先按 SOP-1 部署,或用部署用户直接 SSH 登录再试")
        sys.exit(1)
    if args.rollback:
        _rollback(args, route)
        return
    check = prechecks()
    if not check.ok:
        sys.exit(1)
    if not check.plan.needed:
        passed("本地、GitHub、线上三者一致,无需发版")
        return
    what = f"发版计划({len(check.commits)} 个提交,方式:{route})" if check.commits else \
        f"发版计划(无新提交;线上未运行当前代码,方式:{route})"
    step(what)
    for line in check.commits:
        info(line)
    if not args.yes:
        hint = (";平台会话:先告诉用户约 1 分钟后开始、停机约 30 秒、本轮会结束,取得确认"
                if route == ROUTE_TRANSIENT else "")
        info(f"只读预检完成。确认后加 --yes 执行{hint}")
        return
    if route == ROUTE_TRANSIENT:
        _launch_transient(args.delay)
    else:
        _run_foreground()


def _rollback(args: argparse.Namespace, route: str) -> None:
    try:
        build_release_script(args.delay, args.rollback)  # 先校验目标格式
    except ValueError as e:
        failed(str(e))
        sys.exit(1)
    if not rollback_prechecks(args.rollback):
        sys.exit(1)
    if not args.yes:
        info(f"只读预检完成。回滚需先取得用户确认,再加 --yes 执行(方式:{route})")
        return
    if route == ROUTE_TRANSIENT:
        _launch_transient(args.delay, args.rollback)
    else:
        _run_foreground(args.rollback)


if __name__ == "__main__":
    main()
