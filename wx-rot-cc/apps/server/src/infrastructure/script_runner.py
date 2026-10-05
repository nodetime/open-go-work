"""受控脚本执行器:定时任务的零模型开销形态。

只跑 scripts_root 目录下的白名单文件(按名引用,禁路径穿越),
.py 走 python3、.sh 走 bash;输出取尾部摘要落执行历史。
指令任务走 ClaudeRunner(花 token),脚本任务走这里(秒级、稳),
运维类周期活(日报/巡检/清理)天然适合后者。
"""
from __future__ import annotations

import ast
import asyncio
import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*\.(py|sh)$")
_OUTPUT_TAIL = 2000  # 历史里留尾部 2k,够看结果又不撑库


class ScriptExecutionError(RuntimeError):
    pass


class SubprocessScriptRunner:
    def __init__(self, scripts_root: Path, timeout: int = 120) -> None:
        self._root = scripts_root
        self._timeout = timeout

    def list(self) -> list[dict[str, str]]:
        """控制台登记用:列出可绑定的脚本与其文档行。"""
        out: list[dict[str, str]] = []
        if not self._root.is_dir():
            return out
        for f in sorted(self._root.iterdir()):
            if not _NAME_RE.match(f.name) or not f.is_file():
                continue
            out.append({"name": f.name, "doc": _doc_of(f)})
        return out

    def resolve(self, name: str) -> Path:
        """名字→受控路径:拒绝穿越与未登记后缀,是唯一入口校验。"""
        if not _NAME_RE.match(name):
            raise ScriptExecutionError(f"脚本名不合法: {name}")
        p = (self._root / name).resolve()
        if self._root.resolve() not in p.parents:
            raise ScriptExecutionError(f"脚本不在受控目录: {name}")
        if not p.is_file():
            raise ScriptExecutionError(f"脚本不存在: {name}")
        return p

    async def run(self, name: str) -> str:
        p = self.resolve(name)
        argv = ["python3", str(p)] if p.suffix == ".py" else ["bash", str(p)]
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=str(self._root),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            raw, _ = await asyncio.wait_for(proc.communicate(), timeout=self._timeout)
        except TimeoutError:
            proc.kill()
            await proc.communicate()
            raise ScriptExecutionError(f"脚本超时(>{self._timeout}s): {name}") from None
        text = raw.decode(errors="replace").strip()
        if proc.returncode != 0:
            raise ScriptExecutionError(
                f"脚本退出码 {proc.returncode}: {name}\n{text[-400:]}"
            )
        logger.info("script-run ok: %s (%d chars)", name, len(text))
        return text[-_OUTPUT_TAIL:] or "(无输出)"


def _doc_of(f: Path) -> str:
    """脚本说明:.py 取 docstring 首行(ast 解析),.sh 取首行 # 注释。"""
    try:
        text = f.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    if f.suffix == ".py":
        try:
            return (ast.get_docstring(ast.parse(text)) or "").split("\n")[0]
        except SyntaxError:
            return ""
    m = re.match(r"^#!.*\n#\s*(.+)", text)
    return m.group(1).strip() if m else ""
