"""定时任务域:一条任务 = 数字员工的周期性指令,或一个受控脚本。

cron 为标准五段表达式。指令任务(kind=prompt)执行即 ClaudeRunner
(可挂技能包);脚本任务(kind=script)零模型开销,直接跑服务端
scripts 目录下的白名单脚本(如运维日报)。域只管规则(表达式/
类型校验、人话描述),不管调度器。
"""
from __future__ import annotations

from dataclasses import dataclass

_MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_WEEK_ZH = "一二三四五六日"

JOB_KINDS = ("prompt", "script")  # prompt=数字员工指令 / script=受控脚本


@dataclass(frozen=True, slots=True)
class CronJob:
    id: int | None
    name: str
    cron: str  # 五段:分 时 日 月 周
    prompt: str  # 指令任务=给数字员工的指令;脚本任务=脚本名(如 daily_report.py)
    packs: tuple[str, ...] = ()  # 随行技能包(如 zhipu-mcp),仅指令任务有意义
    kind: str = "prompt"
    enabled: bool = True
    last_run_at: str | None = None  # ISO 文本,展示用
    next_run_at: str | None = None
    # 归属项目:指令任务在该项目工作区(及其归属机器)执行;None = 全局默认工作区(原行为)
    project_id: int | None = None


@dataclass(frozen=True, slots=True)
class CronRun:
    id: int | None
    job_id: int
    status: str  # running / ok / failed
    started_at: str
    finished_at: str | None = None
    output: str = ""  # 产出摘要(截断)
    error: str = ""


def validate_cron(expr: str) -> tuple[bool, str]:
    """轻校验:五段、无非法字符;不做完整语义解析(APScheduler 会再拦)。"""
    parts = expr.split()
    if len(parts) != 5:
        return False, "cron 需五段:分 时 日 月 周"
    for p in parts:
        if not p and p not in ("?",):
            return False, f"空段: {expr}"
        ok = all(c.isdigit() or c in "*/,-?" for c in p)
        if not ok:
            return False, f"非法字符: {p}"
    return True, ""


def validate_job_kind(kind: str) -> tuple[bool, str]:
    if kind not in JOB_KINDS:
        return False, f"任务类型需为 {' 或 '.join(JOB_KINDS)}"
    return True, ""


def describe_cron(expr: str) -> str:
    """cron 人话(覆盖常用形态,兜底原样返回)。"""
    parts = expr.split()
    if len(parts) != 5:
        return expr
    minute, hour, dom, month, dow = parts
    if month != "*":
        return expr
    if dom == "*" and dow == "*":
        if hour == "*":
            if minute == "*":
                return "每分钟"
            if minute.isdigit():
                return f"每小时第 {minute} 分"
            if minute.startswith("*/") and minute[2:].isdigit():
                return f"每 {minute[2:]} 分钟"
            return expr
        if hour.isdigit() and minute.isdigit():
            return f"每天 {int(hour):02d}:{int(minute):02d}"
        return expr
    if dom == "*" and dow != "*" and dow.isdigit() and hour.isdigit() and minute.isdigit():
        # 12-05 审计修复:周分支缺 isdigit 守卫——合法 cron(如 0 * * * 1)在
        # hour="*" 时 int() 崩 ValueError:create 报 422 但行已入库,GET /api/schedule
        # 持续 500。补守卫,不满足回退原样返回(与月分支同纪律)。
        n = int(dow) % 7
        week = "日" if n == 0 else _WEEK_ZH[n - 1]  # 0/7=周日,1-6=周一~六
        return f"每周{week} {int(hour):02d}:{int(minute):02d}"
    if dom != "*" and dow == "*" and hour.isdigit() and minute.isdigit():
        return f"每月 {int(dom)} 日 {int(hour):02d}:{int(minute):02d}"
    return expr
