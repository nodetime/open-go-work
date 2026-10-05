"""ClaudeRunner 端口实现:subprocess 调 claude CLI(headless)。

会话接续:--output-format json 从 stdout 拿 session_id,再次调用带 --resume。
可靠性:带 session 的执行失败(会话过期/不存在)自动降级为新会话重跑一次;
首次执行失败与超时不重试——重跑只会双倍耗时,不解决任何问题。
模型路由分两通道,最终只产出一个 --model,优先级 direct_model > model >
全局默认:网关别名(model)传 --model 时 env 注入网关
(ANTHROPIC_BASE_URL/API_KEY)指向 LiteLLM,网关未运行则记 ERROR 并降级为默认
模型直连——CC 不认识别名,硬传必失败;env 直连模型(direct_model)只传
--model 不绑网关,与网关状态无关(存量零变化路径)。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from collections.abc import Sequence

from application.ports import (
    ClaudeExecutionError,
    ClaudeFatalError,
    ClaudeResult,
    ClaudeTimeoutError,
    ModelGateway,
)
from config import Settings

logger = logging.getLogger(__name__)


class ClaudeCliRunner:
    """ports.ClaudeRunner 的 subprocess 实现:每次调用起一个 claude -p 进程。

    无常驻、无连接池——CC CLI 本身就是一次一进程的模型;这里只负责
    参数组装、env 注入与失败分级,状态(会话 id)由调用方持久化。
    """

    def __init__(self, settings: Settings, *, gateway: ModelGateway | None = None) -> None:
        self._s = settings
        self._gateway = gateway
        self._active: dict[int, asyncio.subprocess.Process] = {}  # abort 一键全杀

    def abort_active(self) -> int:
        """强杀全部进行中的 claude 子进程,返回杀掉数(控制台急停按钮)。"""
        n = 0
        for proc in list(self._active.values()):
            try:
                proc.kill()
                n += 1
            except Exception:
                pass
        self._active.clear()
        return n

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
        direct_model: str | None = None,
        recorder=None,
    ) -> ClaudeResult:
        """执行入口,唯一带重试语义的一层(参数契约见 ports.ClaudeRunner)。

        失败分级:
        - 超时:直接抛——同样的负载重跑只会再等一次 4h,不解决任何问题;
        - 带会话失败:会话可能过期/被清理,与本次负载无关 → 降级新会话重跑
          一次(丢失的是上下文连续性,保住的是这轮任务);
        - 新会话失败:负载本身的问题,重试无意义,抛给上游走用户可见报错。
        """
        kw = dict(packs=packs, cwd=cwd, model=model,
                  permission_mode=permission_mode,
                  direct_model=direct_model, recorder=recorder)
        try:
            return await self._exec(prompt, session_id, **kw)
        except ClaudeTimeoutError:
            raise  # 超时重跑只会双倍耗时,不重试
        except ClaudeFatalError:
            raise  # 确定性失败(行缓冲超限/空 prompt):重跑必然二次撞墙
        except ClaudeExecutionError:
            if not session_id:
                raise  # 首次执行就失败:与会话无关,不重试
            # 会话可能已过期/被清理:降级为新会话重跑一次。
            # recorder 重开一轮:旧轮留作失败尝试的过程账,不与新流混叠;
            # 新轮重锚 prompt——调用方只在首轮锚一次,降级轮的提问气泡
            # 由这里补(记录的是实际重发的完整 prompt)。
            if recorder is not None:
                recorder.begin()
                recorder.append(kind="prompt", text=prompt[:4000], payload=prompt)
            return await self._exec(prompt, None, **kw)

    def _model_args(
        self, model: str | None, direct_model: str | None
    ) -> tuple[list[str], dict[str, str] | None]:
        """模型路由:优先级 direct_model(env 直连)> 别名(网关)> 全局默认。

        别名(单次路由或全局默认)只有网关认识:网关运行才放行,env 指向
        网关让 CC 经它访问任意 provider;否则降级默认直连(全局默认同样
        走网关——10-05 事故:此前只传 --model 不注 env,CLI 报
        unrecognized_model)。
        """
        if direct_model:  # env 直连(存量零变化路径):不绑网关
            return ["--model", direct_model], None
        final_model = model or self._s.claude_model  # 单次路由优先于全局默认
        if not final_model:
            return [], None
        if self._gateway is not None and self._gateway.is_running():
            return ["--model", final_model], {
                "ANTHROPIC_BASE_URL": self._gateway.base_url(),
                "ANTHROPIC_API_KEY": self._gateway.api_key(),
            }
        logger.error("模型 %s 需走网关但网关未运行,本次降级为默认模型直连", final_model)
        return [], None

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
        direct_model: str | None = None,
        recorder=None,
    ) -> ClaudeResult:
        """单次 subprocess 执行(无重试),干三件事:拼 argv、备 env、收结果。

        argv:基础 -p+json,按需追加 --resume/--permission-mode/--model/--plugin-dir;
        模型最终只有一个 --model,优先级 direct_model > model(网关别名)>
        全局默认(claude_model),网关别名只在网关运行时放行,否则降级默认;
        env:网关通道注 ANTHROPIC_BASE_URL/API_KEY(CC 经网关访问任意 provider),
        ZHIPU_API_KEY 全通道随行(插件 .mcp.json 的 ${ZHIPU_API_KEY} 在子进程展开);
        结果:退出码非零抛 ClaudeExecutionError,超时 kill 后抛 ClaudeTimeoutError,
        正常则 _parse 从 JSON 里取 result+session_id。
        """
        if not (prompt or "").strip():
            raise ClaudeFatalError("prompt 为空:拒绝起 claude(空指令 CLI 必报错)")
        args = ["claude", "-p", prompt, "--output-format", "stream-json", "--verbose"]
        if session_id:
            args += ["--resume", session_id]
        if permission_mode:
            args += ["--permission-mode", permission_mode]
        model_argv, env = self._model_args(model, direct_model)
        args += model_argv
        if self._s.zhipu_api_key:
            # 连接器 key 随行所有通道:插件 .mcp.json 的 ${ZHIPU_API_KEY} 在子进程展开
            env = {**(env or {}), "ZHIPU_API_KEY": self._s.zhipu_api_key}
        for d in self._pack_dirs(packs):
            args += ["--plugin-dir", d]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                cwd=cwd or str(self._s.claude_cwd),  # 项目工作区锚点
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={**os.environ, **env} if env else None,  # 合并 os.environ:PATH 等不丢
                # 行缓冲上限 16MB:stream-json 的单行事件可能很大(整份工具输出
                # 一行 JSON),默认 64KB 会抛 "Separator is not found"
                limit=16 * 1024 * 1024,
            )
            self._active[id(proc)] = proc
        except FileNotFoundError as e:
            raise ClaudeFatalError("找不到 claude 命令,请确认已安装并位于 PATH") from e

        # stream-json:逐行事件流(ADR-001)。整体 deadline 保持原超时语义;
        # 每行即刻消费——recorder 在手时逐事件落库,写入时刻上下文最全。
        deadline = asyncio.get_running_loop().time() + self._s.claude_timeout
        err_buf = bytearray()

        async def _drain_err() -> None:
            assert proc.stderr is not None
            while True:
                chunk = await proc.stderr.read(65536)
                if not chunk:
                    return
                err_buf.extend(chunk)

        err_task = asyncio.create_task(_drain_err())
        result_ev: dict | None = None
        try:
            assert proc.stdout is not None
            while True:
                remain = deadline - asyncio.get_running_loop().time()
                if remain <= 0:
                    raise TimeoutError
                try:
                    line = await asyncio.wait_for(
                        proc.stdout.readline(), timeout=remain
                    )
                except ValueError as e:
                    # 单行事件超 16MB 行缓冲:确定性失败(重跑必然复现),
                    # kill 进程后直抛,不进会话降级重试分支
                    proc.kill()
                    raise ClaudeFatalError(
                        f"stream-json 单行事件超行缓冲上限(16MB): {e}"
                    ) from e
                if not line:
                    break  # 流结束
                got = self._consume(line.decode(errors="replace"), recorder)
                if isinstance(got, dict):
                    result_ev = got
            await asyncio.wait_for(
                proc.wait(), timeout=max(1.0, deadline - asyncio.get_running_loop().time())
            )
        except TimeoutError as e:
            proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=10)
            raise ClaudeTimeoutError(f"claude 执行超时(>{self._s.claude_timeout}s),已终止") from e
        finally:
            self._active.pop(id(proc), None)
            with contextlib.suppress(Exception):
                await err_task

        if proc.returncode != 0:
            detail = err_buf.decode(errors="replace").strip()[:300]
            raise ClaudeExecutionError(f"claude 退出码 {proc.returncode}: {detail or '无输出'}")
        if result_ev is None:
            raise ClaudeExecutionError("stream-json 流中无 result 终态行")
        return ClaudeResult(
            text=(result_ev.get("result") or "").strip(),
            session_id=result_ev.get("session_id"),
        )

    @staticmethod
    def _consume(raw: str, recorder) -> dict | None:
        """消费一行事件:assistant/user 拆 content 块逐条落账,result 返回终态。

        recorder 有状态(已 begin 绑 session/turn),append 零上下文参数;
        坏行静默跳过;落账失败由 recorder 自身兜底,不阻断执行。
        """
        raw = raw.strip()
        if not raw:
            return None
        try:
            ev = json.loads(raw)
        except json.JSONDecodeError:
            return None
        etype = ev.get("type")
        if etype == "result":
            # 终态也落账:text 列是 4000 截断摘要,payload 全量保真——
            # 轮次视图以它取全文回复,超长回复刷新后不再永久截尾
            if recorder is not None:
                recorder.append(
                    kind="result",
                    text=str(ev.get("result") or "")[:4000],
                    payload=json.dumps(ev, ensure_ascii=False),
                )
            return ev
        if etype not in ("assistant", "user") or recorder is None:
            return None
        blocks = (ev.get("message") or {}).get("content") or []
        if isinstance(blocks, str):
            blocks = [{"type": "text", "text": blocks}]
        for b in blocks:
            if not isinstance(b, dict):
                continue
            btype = b.get("type")
            if btype == "tool_use":
                inp = b.get("input") or {}
                # 摘要取首个非空入参值(路径/命令等,列表 UI 直接可读)
                head = next((str(v) for v in inp.values() if v), "")
                recorder.append(kind="tool_use", tool=str(b.get("name") or "")[:64],
                                text=head[:60],
                                payload=json.dumps(b, ensure_ascii=False))
            elif btype == "tool_result":
                c = b.get("content")
                body = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                recorder.append(kind="tool_result", text=body[:4000],
                                payload=json.dumps(b, ensure_ascii=False))
            elif btype in ("text", "thinking"):
                recorder.append(kind=btype, text=str(b.get("text") or "")[:4000],
                                payload=json.dumps(b, ensure_ascii=False))
        return None
