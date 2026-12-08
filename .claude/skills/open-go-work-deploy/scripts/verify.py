"""SOP-2C 发版后核验:发版日志关键行、/health、/api/build 指纹、网关状态、重启后 ERROR 与缺包告警。

    python3 .claude/skills/open-go-work-deploy/scripts/verify.py [--unit ogw-release-XXXX] [--expect <commit>]

不给 --unit 时读今天所有 ogw-release-* 临时任务的日志;不给 --expect 时以本地 HEAD 为目标。
任一 [FAIL] 退出码 1。最后输出汇报三件套:目标 commit -> 重启时刻 -> build 指纹 + health。
"""
from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skill_common import (
    APP_BASE,
    REPO,
    UNIT_NAME,
    api_json,
    failed,
    http_get,
    info,
    passed,
    run_quiet,
    step,
    warn,
)

# 与 deploy/update.py 的输出耦合(单测校验 update.py 里确实打印这些关键字)
RELEASE_MARKER = "上线确认"
GATEWAY_MARKER = "网关一体化确认"
SMOKE_MARKER = "功能自检"
WARN_GLYPH = "⚠"  # update.py 告警行的前缀符号(deploy/_common.warn)
ERROR_MARKER = '"lvl": "ERROR"'
MISSING_PACK_MARKER = "技能包目录缺失"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
SHORT_SHA = 7


@dataclass
class ReleaseVerdict:
    confirmed: bool = False
    gateway_ok: bool = False
    smoke_warnings: list = field(default_factory=list)


def parse_release_journal(text: str, expected: str) -> ReleaseVerdict:
    """解析发版日志:上线确认行须含目标 commit;功能自检段里的告警逐条收集。"""
    verdict = ReleaseVerdict()
    in_smoke = False
    for raw in text.splitlines():
        line = _ANSI.sub("", raw).strip()
        if RELEASE_MARKER in line and expected[:SHORT_SHA] in line:
            verdict.confirmed = True
        if GATEWAY_MARKER in line:
            verdict.gateway_ok = True
        if SMOKE_MARKER in line:
            in_smoke = True
            continue
        if in_smoke and line.startswith(WARN_GLYPH):
            verdict.smoke_warnings.append(line[len(WARN_GLYPH):].strip())
    return verdict


def _release_journal(unit: str | None) -> str:
    target = unit or "ogw-release-*"
    since = [] if unit else ["--since", "today"]
    return run_quiet(["journalctl", "--user", "-u", target, *since, "--no-pager", "-o", "cat"])[1]


def _check_journal(unit: str | None, expected: str, problems: list) -> None:
    step("发版日志")
    text = _release_journal(unit)
    if RELEASE_MARKER not in text and SMOKE_MARKER not in text:
        info("没找到发版任务日志(前台发版看当时的终端输出);以下按服务现状核验")
        return
    verdict = parse_release_journal(text, expected)
    (passed if verdict.confirmed else failed)(
        f"上线确认 build == {expected}" if verdict.confirmed else f"日志里没有指向 {expected} 的上线确认")
    (passed if verdict.gateway_ok else failed)("网关一体化确认" if verdict.gateway_ok else "缺网关一体化确认")
    for item in verdict.smoke_warnings:
        warn(f"功能自检告警:{item}")
    if not (verdict.confirmed and verdict.gateway_ok):
        problems.append("发版日志")


def _check_service(expected: str, problems: list) -> str:
    step("服务现状")
    health = http_get(f"{APP_BASE}/health", timeout=5)[0]
    (passed if health == 200 else failed)(f"/health {health}")
    status, build = api_json("/api/build")
    commit = str((build or {}).get("commit", ""))[:SHORT_SHA]
    matched = status == 200 and commit == expected[:SHORT_SHA]
    (passed if matched else failed)(f"/api/build {commit or '读不到'}(目标 {expected[:SHORT_SHA]})")
    gateway = ((api_json("/api/models")[1] or {}).get("gateway") or {}).get("state", "?")
    (passed if gateway == "running" else failed)(f"网关状态 {gateway}")
    if health != 200 or not matched or gateway != "running":
        problems.append("服务现状")
    return commit


def _check_logs_since_restart(problems: list) -> str:
    step("重启后日志")
    started = run_quiet(["systemctl", "--user", "show", "-p", "ActiveEnterTimestamp", "--value", UNIT_NAME])[1].strip()
    if not started:
        info("读不到 systemd 重启时刻(非 systemd 托管),跳过")
        return "未知"
    logs = run_quiet(["journalctl", "--user", "-u", UNIT_NAME, "--since", started, "--no-pager", "-o", "cat"],
                     timeout=60)[1]
    errors, missing = logs.count(ERROR_MARKER), logs.count(MISSING_PACK_MARKER)
    (passed if errors == 0 else failed)(f"ERROR 日志 {errors} 行(自 {started})")
    (passed if missing == 0 else warn)(f"技能包目录缺失告警 {missing} 次")
    if errors:
        problems.append("ERROR 日志")
    return started


def main() -> None:
    parser = argparse.ArgumentParser(description="open-go-work 发版后核验")
    parser.add_argument("--unit", help="发版临时任务单元名(默认今天所有 ogw-release-*)")
    parser.add_argument("--expect", help="目标 commit(默认本地 HEAD)")
    args = parser.parse_args()
    head = run_quiet(["git", "-C", str(REPO), "rev-parse", f"--short={SHORT_SHA}", "HEAD"])[1].strip()
    expected = args.expect or head
    problems: list = []
    _check_journal(args.unit, expected, problems)
    commit = _check_service(expected, problems)
    started = _check_logs_since_restart(problems)
    step("汇报三件套")
    info(f"目标 commit {expected[:SHORT_SHA]} -> 重启时刻 {started} -> build {commit or '读不到'} + health")
    if problems:
        failed(f"未通过:{', '.join(problems)}。只能报「未验证」,按 references/runbook.md 排查")
        sys.exit(1)
    passed("发版核验通过")


if __name__ == "__main__":
    main()
