"""ClaudeRunner 端口实现:subprocess 调 claude CLI(headless)。

会话接续:--output-format json 从 stdout 拿 session_id,再次调用带 --resume。
可靠性:带 session 的执行失败(会话过期/不存在)自动降级为新会话重跑一次;
首次执行失败与超时不重试——重跑只会双倍耗时,不解决任何问题。
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Sequence

from application.ports import ClaudeExecutionError, ClaudeResult, ClaudeTimeoutError
from config import Settings


class ClaudeCliRunner:
    def __init__(self, settings: Settings) -> None:
        self._s = settings

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
    ) -> ClaudeResult:
        try:
            return await self._exec(prompt, session_id, packs, cwd, model, permission_mode)
        except ClaudeTimeoutError:
            raise  # 超时重跑只会双倍耗时,不重试
        except ClaudeExecutionError:
            if not session_id:
                raise  # 首次执行就失败:与会话无关,不重试
            # 会话可能已过期/被清理:降级为新会话重跑一次
            return await self._exec(prompt, None, packs, cwd, model, permission_mode)

    def _pack_dirs(self, packs: Sequence[str]) -> list[str]:
        """白名单校验:包名必须在 pack_root 下且带 plugin 元数据,防路径穿越。"""
        root = self._s.pack_root.resolve()
        dirs: list[str] = []
        for name in packs:
            d = (self._s.pack_root / name).resolve()
            if not d.is_relative_to(root) or not (d / ".claude-plugin").is_dir():
                raise ClaudeExecutionError(f"非法技能包: {name}")
            dirs.append(str(d))
        return dirs

    async def _exec(
        self,
        prompt: str,
        session_id: str | None,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
    ) -> ClaudeResult:
        args = ["claude", "-p", prompt, "--output-format", "json"]
        if session_id:
            args += ["--resume", session_id]
        if permission_mode:
            args += ["--permission-mode", permission_mode]
        if model or self._s.claude_model:  # 单次路由优先于全局默认
            args += ["--model", model or self._s.claude_model]
        for d in self._pack_dirs(packs):
            args += ["--plugin-dir", d]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                cwd=cwd or str(self._s.claude_cwd),  # 项目工作区锚点
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except FileNotFoundError as e:
            raise ClaudeExecutionError("找不到 claude 命令,请确认已安装并位于 PATH") from e

        try:
            stdout, stderr = await asyncio.wait_for(
                proc.communicate(), timeout=self._s.claude_timeout
            )
        except TimeoutError as e:
            proc.kill()
            await proc.communicate()
            raise ClaudeTimeoutError(f"claude 执行超时(>{self._s.claude_timeout}s),已终止") from e

        if proc.returncode != 0:
            detail = stderr.decode(errors="replace").strip()[:300]
            raise ClaudeExecutionError(f"claude 退出码 {proc.returncode}: {detail or '无输出'}")
        return self._parse(stdout.decode(errors="replace"))

    @staticmethod
    def _parse(raw: str) -> ClaudeResult:
        """stdout 为 JSON:取 result(正文)与 session_id;解析失败退化为纯文本。"""
        try:
            data = json.loads(raw)
            return ClaudeResult(
                text=(data.get("result") or "").strip(),
                session_id=data.get("session_id"),
            )
        except (json.JSONDecodeError, AttributeError):
            return ClaudeResult(text=raw.strip(), session_id=None)
