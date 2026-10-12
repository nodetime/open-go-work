"""项目级 CC 设置口:plansDirectory(计划文件目录,相对项目根)。

CC 原生读项目 cwd/.claude/settings.json;这里只做读/写/校验的纯工程,
值域:相对路径、不越项目根(禁绝对路径与 ..);空串=清除回退全局默认
(全局当前值 .claude/plans,已在 ~/.claude/settings.json 配好)。
"""
from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath

GLOBAL_DEFAULT = ".claude/plans"


def _settings_path(cwd: str) -> Path:
    return Path(cwd) / ".claude" / "settings.json"


def read_plan_dir(cwd: str) -> str:
    """项目级 plansDirectory;未设/文件坏 → 空串(=用全局默认)。"""
    f = _settings_path(cwd)
    try:
        return str(json.loads(f.read_text(encoding="utf-8")).get(
            "plansDirectory") or "")
    except Exception:
        return ""


def write_plan_dir(cwd: str, value: str) -> None:
    """写 plansDirectory(合并不覆盖其他字段);空串=清除该键。"""
    value = (value or "").strip()
    if value:
        _validate(value)
    f = _settings_path(cwd)
    f.parent.mkdir(parents=True, exist_ok=True)
    data: dict = {}
    if f.exists():
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    if value:
        data["plansDirectory"] = value
    else:
        data.pop("plansDirectory", None)
    tmp = f.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                   encoding="utf-8")
    os.replace(tmp, f)


def latest_plan_file(cwd: str) -> str | None:
    """项目计划目录里最新的 .md(相对 cwd 路径);目录空/不存在 → None。

    CC 写计划文件是事实上的产物(ExitPlanMode 前必写),取 mtime 最新
    即当前会话的计划;目录用项目级 plansDirectory,未设回退全局默认。
    """
    rel = read_plan_dir(cwd) or GLOBAL_DEFAULT
    d = Path(cwd) / rel
    if not d.is_dir():
        return None
    try:
        f = max(d.glob("*.md"), key=lambda x: x.stat().st_mtime)
    except ValueError:  # 空目录
        return None
    return str(f.relative_to(cwd))


def _validate(value: str) -> None:
    p = PurePosixPath(value)
    if p.is_absolute() or value.startswith("~"):
        raise ValueError("计划目录须是相对项目根的路径")
    if any(part == ".." for part in p.parts):
        raise ValueError("计划目录不允许包含 ..")
