"""ClaudeRunner 端口实现:subprocess 调 claude CLI(headless)。

会话接续:--output-format json 从 stdout 拿 session_id,再次调用带 --resume。
可靠性:带 session 的执行失败(会话过期/不存在)自动降级为新会话重跑一次;
首次执行失败与超时不重试——重跑只会双倍耗时,不解决任何问题。
模型路由单通道(ADR-014 D2),最终只产出一个 --model,优先级 model >
全局默认(claude_model),一律按网关别名处理:传 --model 时 env 注入网关
(ANTHROPIC_BASE_URL/API_KEY)指向 LiteLLM 且显式覆盖子进程继承的同名变量
(项目 settings.json / os.environ 里的全局直连配置不再漏注回落);
网关不可用抛 GatewayUnavailableError 快速失败,绝不静默降级直连。
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shlex
import signal
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from application.ports import (
    ClaudeExecutionError,
    ClaudeFatalError,
    ClaudeResult,
    ClaudeTimeoutError,
    GatewayUnavailableError,
    ModelGateway,
    RemoteSessionLauncher,
    TurnRecorder,
)
from config import Settings
from domain.model_router import subscription_model

logger = logging.getLogger(__name__)

# kill 后等待 stderr 排干的窗口:MCP 孙进程可能持有写端不退出,
# 没有这个上限,超时/急停路径的 run() 会跟着 stderr 永不返回
ERR_DRAIN_TIMEOUT = 10.0
# stderr 累积上限:4h 任务期间 claude 及其 MCP 子进程的 stderr 全量驻留
# 内存,失败时其实只取尾部 300 字;超限丢弃,防多并发内存无界
ERR_BUF_CAP = 256 * 1024
# 事件表 payload 落账上限:Write 类工具的整份文件回显会到 MB 级,
# 超限截断保头并加标记,防 turn_event 表无界膨胀(result 终态例外——
# 它是超长回复全文的唯一载体)
PAYLOAD_CAP = 256 * 1024
# 平台内置包:不经项目授权、对所有会话常驻挂载(平台能力的智能体侧说明书)。
# 代码相对定位(不随 OGW_PACK_ROOT 漂移):内置包与平台代码同版本发布。
# 单包多技能(2026-12-07 合并):oss-share/one-take/zhihu-read 三个技能住在
# packs/platform/skills/ 下——常驻挂载只占一个 --plugin-dir(此前三个
# 目录三份长路径,每轮调度重复 ~500 字符);技能名不变,调度/唤醒零影响。
BUILTIN_PACK_ROOT = Path(__file__).resolve().parents[2] / "packs"
PLATFORM_PACKS: tuple[str, ...] = ("platform",)


def _cap_payload(s: str) -> str:
    """payload 落账上限:超限截断保头,尾部加标记。"""
    if len(s) <= PAYLOAD_CAP:
        return s
    return s[:PAYLOAD_CAP] + f"…(payload 超限截断,原文 {len(s)} 字符)"


# 每轮更改(参照 Orca):CC 工具结果自带的补丁封顶后落 edit_patch 事件。分块与总行数
# 与 Orca 前端同口径;单行再截断,压缩代码的超长行不能把补丁撑过 PAYLOAD_CAP 变成坏 JSON
PATCH_HUNK_CAP = 50
PATCH_LINE_CAP = 2000
PATCH_LINE_CHARS = 1000


def _int_or_zero(v: object) -> int:
    return v if isinstance(v, int) else 0


def _first_tool_use_id(ev: dict) -> str:
    """同一 user 事件里第一个工具结果块的 tool_use_id(补丁与调用的配对键)。"""
    blocks = (ev.get("message") or {}).get("content") or []
    for b in blocks if isinstance(blocks, list) else []:
        if isinstance(b, dict) and b.get("type") == "tool_result":
            return str(b.get("tool_use_id") or "")
    return ""


def _edit_patch(ev: dict) -> dict | None:
    """stream-json user 事件的 tool_use_result -> 精简补丁;没有补丁给 None。

    增删数按全部行统计(精确),落库的行封顶(封顶即 truncated);只取补丁行,
    originalFile 与 Write 的 content 原文不落账。Write 新建时 CC 给的补丁为空,
    内容整份按新增行入块。
    """
    res = ev.get("tool_use_result")
    if not isinstance(res, dict):
        return None
    path = res.get("filePath")
    if not isinstance(path, str) or not path:
        return None
    kind = "create" if res.get("type") == "create" else "update"
    raw = res.get("structuredPatch")
    raw_hunks = [h for h in raw if isinstance(h, dict)] if isinstance(raw, list) else []
    content = res.get("content")
    if not raw_hunks and kind == "create" and isinstance(content, str):
        new_lines = content.splitlines()
        raw_hunks = [{"oldStart": 0, "oldLines": 0, "newStart": 1, "newLines": len(new_lines),
                      "lines": [f"+{line}" for line in new_lines]}]
    hunks: list[dict] = []
    added = removed = kept = 0
    truncated = len(raw_hunks) > PATCH_HUNK_CAP
    for h in raw_hunks:
        lines = [x for x in h.get("lines") or [] if isinstance(x, str)]
        added += sum(1 for x in lines if x.startswith("+"))
        removed += sum(1 for x in lines if x.startswith("-"))
        room = PATCH_LINE_CAP - kept
        if len(hunks) >= PATCH_HUNK_CAP or room <= 0:
            truncated = True
            continue
        head = lines[:room]
        shown = [x[:PATCH_LINE_CHARS] for x in head]
        long_line = any(len(x) > PATCH_LINE_CHARS for x in head)
        truncated = truncated or len(lines) > room or long_line
        kept += len(shown)
        hunks.append({
            "old_start": _int_or_zero(h.get("oldStart")),
            "old_lines": _int_or_zero(h.get("oldLines")),
            "new_start": _int_or_zero(h.get("newStart")),
            "new_lines": _int_or_zero(h.get("newLines")),
            "lines": shown,
        })
    if not hunks:
        return None
    return {"ref": _first_tool_use_id(ev), "file_path": path, "kind": kind, "hunks": hunks,
            "added": added, "removed": removed, "truncated": truncated}


# 密钥模式:CC 排查问题时会 cat 配置文件,工具输出/回复原文回显的
# 密钥若明文落库就是永久泄露面(turn_event 无保留期,前端可查)
_SECRET_PATTERNS = (
    re.compile(r"(OSS_SECRET_ACCESS_KEY=)[^\s\"']+"),
    re.compile(r"(OSS_ACCESS_KEY_ID=)[^\s\"']+"),
    re.compile(r"(ANTHROPIC_API_KEY=)[^\s\"']+"),
    re.compile(r"(ZHIPU_API_KEY=)[^\s\"']+"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._-]{16,}"),
)


def _redact(s: str) -> str:
    """落账前脱敏:已知密钥模式替换为 REDACTED。"""
    for pat in _SECRET_PATTERNS:
        s = pat.sub(
            lambda m: (m.group(1) if m.groups() else "") + "***REDACTED***", s)
    return s


# env 键名脱敏标记:_redact_env 专用——键名命中即整值打码,与值格式无关
_SENSITIVE_KEY_MARKS = ("KEY", "TOKEN", "SECRET", "PASSWORD")


# 结果行 / 内容行只认行首几十个字符:工具结果一行可达 16MB,不为识别再多解析一遍
_RESULT_HEAD = re.compile(r'^\s*\{\s*"type"\s*:\s*"result"')
_CONTENT_HEAD = re.compile(r'^\s*\{\s*"type"\s*:\s*"(?:assistant|user)"')
# 空壳结果的宽限期:CC 吐完空结果后,要等模型的首个回复块才有下一行(思考长的
# 时候几十秒),给足余量。真·空结果极少见,晚 3 分钟结算可以接受;不许挂死
_EMPTY_RESULT_GRACE_SEC = 180.0


def _has_content(raw: str) -> bool:
    """内容行里有没有非空的 text/thinking/tool_use 块(空 assistant 行不算)。"""
    try:
        ev = json.loads(raw)
    except json.JSONDecodeError:
        return False
    blocks = (ev.get("message") or {}).get("content") or []
    if isinstance(blocks, str):
        return bool(blocks.strip())
    for b in blocks:
        if not isinstance(b, dict):
            continue
        if str(b.get("text") or "").strip() or b.get("type") in ("tool_use", "tool_result"):
            return True
    return False


def _is_empty_shell(raw: str) -> bool:
    """空壳结果的长相:0 轮次、正文为空。有正文的 0 轮次结果(本地指令的即时
    回复之类)照常结算——扣住它的代价是让正常回复白等一个宽限期。"""
    try:
        d = json.loads(raw)
    except json.JSONDecodeError:
        return False
    return d.get("num_turns") == 0 and not str(d.get("result") or "").strip()


@dataclass
class _PendingTurn:
    """一次待结算的轮:future 收 result 事件,recorder 是本轮账本。"""

    future: asyncio.Future
    recorder: TurnRecorder | None
    prompt: str
    saw_output: bool = False  # 这一轮收到过 CC 的内容行(assistant / user)
    held_raw: str | None = None  # 被扣住的空壳结果原文(结算时才落账)
    held_timer: asyncio.TimerHandle | None = None  # 宽限计时器
    # P0 对账:随 stdin user 行顶层进 CC 的消息 uuid(None=不带,如 /compact)
    msg_uuid: str | None = None
    # P1 真插队:这轮的 user 行已经写进 stdin(忙时直写/已被喂过)——
    # _advance 再轮到它时不重写(CC 已收到,重写=同一条消息执行两遍)
    stdin_sent: bool = False
    # Interrupt & send(2026-12-06):从被转向的旧会话偷渡来的轮——
    # 它的 stdin 行在旧进程里,transcript 有,resume 后上下文在,但新
    # 进程的 result 对不了它的账(实验七 B 段:resume 首轮回显
    # uuids=None)。首个 result 到达时与转向轮一并结算。
    steered: bool = False


def _record_result(recorder, ev: dict) -> None:
    """result 行落账(轮结算与 S3 自唤醒收口共用):text 列是 4000 截断
    摘要,payload 全量保真——轮次视图以它取全文回复;P0 对账的吸收清单
    (user_message_uuids,按吸收顺序)只在真有非空数组时传,旧版 CC 无此
    字段/空数组都落 NULL,读端统一给空列表。"""
    extra: dict[str, str] = {}
    echoed = ev.get("user_message_uuids")
    if isinstance(echoed, list) and echoed:
        extra["absorbed_uuids"] = json.dumps(
            [str(u) for u in echoed], ensure_ascii=False)
    recorder.append(
        kind="result",
        text=_redact(str(ev.get("result") or ""))[:4000],
        payload=_redact(json.dumps(ev, ensure_ascii=False)),
        **extra,
    )


def _mark_started(recorder) -> None:
    """轮真正交给 CC 之后落一笔 start(界面区分「排队中 / 执行中」的唯一依据)。

    只许在确认送达之后调(池路径 stdin drain 成功、one-shot 进程已登记):
    断管/起不来进程却留 start,界面就把一条没发出去的消息当成执行中。
    recorder.append 自身已失败安全;这里再兜一层,测试替身/异常实现抛错
    也不许炸主流程——状态留痕是增强字段,不是执行链的一环。
    """
    if recorder is None:
        return
    try:
        recorder.append(kind="start")
    except Exception:
        logger.warning("start 事件落账失败(不影响执行)", exc_info=True)


class _PooledSession:
    """长驻 CC 进程包装(ADR-004 D2):stdin 喂消息,FIFO 等 result。

    一个进程服务一个 cc_session_id(单写者,防 session 文件竞争);
    reader 常驻循环逐行 _consume,轮边界 = result;进程退出/断流时
    在途与排队中的 future 全部唤醒报错(绝不悬挂调用方)。
    """

    def __init__(self, sid: str, fingerprint: tuple, proc,
                 on_feed: Callable[[str], None] | None = None) -> None:
        self.sid = sid
        self.fingerprint = fingerprint
        self._proc = proc
        self.closed = False
        # stdin 喂轮回调(runner 传入:同步调度快照的 prompt,排障可见)
        self._on_feed = on_feed
        self._current: _PendingTurn | None = None
        self._pending: deque[_PendingTurn] = deque()
        self._lock = asyncio.Lock()  # 入队 + stdin 写入原子(顺序 = 轮序)
        self.last_active = time.monotonic()
        self._reader_task: asyncio.Task | None = None
        self._err_task: asyncio.Task | None = None
        self._err_buf = bytearray()
        self._settle_tasks: set[asyncio.Task] = set()  # 宽限期结算任务(持引用防 GC)
        # P1 真插队:已被某条 result 的 user_message_uuids 回显吸收过的 uuid
        # (_advance 据此跳过已吸收的队头,兜底 result 处理未及移除的窗口)
        self._absorbed: set[str] = set()
        # P1 S2 失败闸门:error 终态后置位——排队消息不再自动喂入,等 resume
        self._paused = False
        # P1 S3 自唤醒收口:最近一个带 recorder 结算的轮——无等待方的 result
        # 记到它的账上(该会话最近一轮)
        self._last_recorder: object | None = None

    # ---- 生命周期 ------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self._current is not None or bool(self._pending)

    @property
    def idle(self) -> bool:
        return not self.busy

    def touch(self) -> None:
        self.last_active = time.monotonic()

    async def start(self) -> None:
        """起 reader/stderr 常驻任务(进程须已 spawn,stdout 为 PIPE)。"""
        self._reader_task = asyncio.create_task(self._reader())
        if self._proc.stderr is not None:
            self._err_task = asyncio.create_task(self._drain_err())

    async def submit(
        self, prompt: str, recorder, msg_uuid: str | None = None
    ) -> asyncio.Future:
        """喂一轮:返回收 result 的 future。

        空闲则占 current 并立即写 stdin;忙时**带 uuid 的消息也直写 stdin**
        (P1 真插队,2026-12-01/02 沙盒实验钉死):CC 自己决定并进在跑的
        轮(工具做完就看到)还是排成下一轮,归属由 result 的
        user_message_uuids 回显对账(见 _reader)。无 uuid 的提交
        (/compact、旧调用方)仍只入队不写——result 无法对账,直写会错
        归属(ADR-004 D9 串行化的教训)。失败闸门内(_paused)一律只入队。
        断管 = 进程已死:取消本轮并回收。
        msg_uuid:消息级对账 id(P0),随 user 行顶层进 CC。
        """
        async with self._lock:
            if self.closed:
                raise ClaudeExecutionError(
                    f"会话 {self.sid[:8]} 进程已回收,本次未送达(下次将重起)")
            turn = _PendingTurn(
                future=asyncio.get_running_loop().create_future(),
                recorder=recorder, prompt=prompt, msg_uuid=msg_uuid)
            # 占位须同时看队列:结算间隙(当前轮清位、_advance 未及喂)新到
            # 消息若只看 _current 会插队于已排队者之前——FIFO 由队列先行
            if self._current is None and not self._pending and not self._paused:
                self._current = turn
                await self._write_turn(turn)
            else:
                self._pending.append(turn)
                if turn.msg_uuid and not self._paused:
                    # 真插队:忙时直写。锁内写与 _advance 的喂入互斥,
                    # stdin 行序 = submit 序(CC 按 stdin 到达序处理)
                    await self._write_turn(turn)
            self.touch()
            return turn.future

    async def _write_turn(self, turn: _PendingTurn) -> None:
        """把一轮 user 行写进 stdin(须持锁调用;断管即封门回收)。

        写入成功才落 start:排队的轮要到 _advance 走到这里才有 start,
        排队期间账本里只有 prompt——界面据此区分排队中与执行中。
        uuid 是顶层字段才生效(放 message 对象内会被 CC 忽略,实验钉死,
        2026-12-02);未生成(None=脚本类调用)则不写该键,不发脏值。
        """
        obj = {"type": "user", "message": {"role": "user", "content": turn.prompt}}
        if turn.msg_uuid:
            obj["uuid"] = turn.msg_uuid
        line = json.dumps(obj, ensure_ascii=False) + "\n"
        try:
            self._proc.stdin.write(line.encode())
            await self._proc.stdin.drain()
            if self._on_feed is not None:
                self._on_feed(turn.prompt)
        except (BrokenPipeError, ConnectionResetError) as e:
            turn.future.cancel()  # 未送达,不需要结果
            self.closed = True  # 锁内先封门,close 只做收尾
            logging.getLogger(__name__).error(
                "池会话 %s stdin 断管,进程回收: %s", self.sid[:8], e)
            await self.close()
            raise ClaudeExecutionError(
                f"stdin 写入失败(进程已回收): {e}") from e
        turn.stdin_sent = True
        _mark_started(turn.recorder)

    async def close(self, *, grace: float = 15.0, fatal: bool = False,
                    msg: str | None = None) -> None:
        """SIGTERM → wait(grace) → kill 兜底;未完成轮全部报错。幂等。

        fatal=True(急停)报 ClaudeFatalError——顶层分级不降级重跑,
        否则急停完又自动重跑,违背急停意图;其余回收(指纹切换/TTL/
        超时)报可降级的 ClaudeExecutionError,调用方走 one-shot 自愈。
        msg 显式覆盖终态文案(Interrupt & send 的转向文案)。
        """
        if self.closed:
            return
        self.closed = True  # 先封门:submit 不再进入
        if not self._detach_if_unlinked():
            await self._terminate(grace)
        # 文案分叉(急停温和化补漏):急停是用户动作,报「已停止」不许吓人
        # (此前复用回收文案,用户实报误以为系统乱杀);非急停回收是可降级
        # 中断,上游 run() 会自愈重跑,用户侧至多看到温和的 ⏹ 提示
        final = msg or (
            "⏹ 本轮已停止(停止按钮或服务重启)——对话历史已保存,重发任务即可继续"
            if fatal else
            "⏹ 本轮被中断(会话回收/切换)——已自动重试,若未续上重发即可"
        )
        self._fail_all(
            final, fatal=ClaudeFatalError if fatal else ClaudeExecutionError)
        for t in (self._reader_task, self._err_task):
            if t is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(t, timeout=5)

    async def _terminate(self, grace: float) -> None:
        with contextlib.suppress(ProcessLookupError, OSError):
            self._proc.send_signal(signal.SIGTERM)
        try:
            await asyncio.wait_for(self._proc.wait(), timeout=grace)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError, OSError):
                self._proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self._proc.wait(), timeout=5)

    def _detach_if_unlinked(self) -> bool:
        """远端且节点链路已断:信号送不到,退出帧也不会来,照本地的节奏逐段空等就是 30 秒
        (服务关停时服务器框架先于应用断开节点连接;网络抖动;打断重发时节点离线)。
        进程按设计留在节点上,节点重连时按无主会话回收;这里只收尾本地状态。"""
        remote_and_unlinked = getattr(self._proc, "is_remote", False) and not self._proc.linked
        if remote_and_unlinked:
            self._proc.detach()
        return remote_and_unlinked

    # ---- Interrupt & send(2026-12-06,学 Orca #53791/#55298/#56669) ----
    # CC 无头模式没有 turn-only 温和打断(实验四/七双验:interrupt 一发
    # 进程即退)——转向的实现 = SIGTERM 杀进程 + 调用方立即 --resume 带新
    # 指令重起。语义分三条(Orca 同款):
    #   ① 在途轮结算「⏹ 已打断,转向新指令」——Fatal 级(不降级重跑),
    #     不是 error(不触发失败闸门,#56669 交接语义);
    #   ② 排队轮不牺牲:偷渡给重起的新会话(它们的 stdin 行已在旧进程
    #     transcript 里,resume 后上下文仍在),首个 result 一并结算;
    #   ③ 转向消息本身由调用方随重起 submit(忙时直写,stdin 到达即跑)。

    async def steal_and_seal(self) -> list[_PendingTurn]:
        """(持池锁调用)转向收口的同步段:毫秒级,不许有进程等待。

        在途轮立即结算转向文案;排队轮偷出返回(连同 future——不结算,
        由重起会话的 steer 机制接手);封门;SIGTERM 已发但**不等退出**
        ——等退在 graceful_exit(锁外),期间池层不得 spawn 新进程
        (新旧进程同开一份 transcript 会交错写坏,resume 接不回)。
        """
        async with self._lock:
            if self.closed:
                return list(self._pending)
            cur = self._current
            self._current = None
            stolen = list(self._pending)
            self._pending.clear()
            self.closed = True  # 封门:submit/advance 不再进入
            if cur is not None and not cur.future.done():
                cur.future.set_exception(ClaudeFatalError(
                    "⏹ 本轮已打断,转向新指令——对话历史已保存,新指令的回复见下一条"))
        with contextlib.suppress(ProcessLookupError, OSError):
            self._proc.send_signal(signal.SIGTERM)
        return stolen

    async def graceful_exit(self, *, grace: float = 15.0) -> None:
        """(锁外)等转向封存的进程退出:SIGTERM 宽限 → kill 兜底 → 收 reader。"""
        if not self._detach_if_unlinked():
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=grace)
            except TimeoutError:
                with contextlib.suppress(ProcessLookupError, OSError):
                    self._proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self._proc.wait(), timeout=5)
        for t in (self._reader_task, self._err_task):
            if t is not None:
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(t, timeout=5)

    def adopt_stolen(self, stolen: list[_PendingTurn]) -> None:
        """收留偷渡轮(须在新会话起进程后、submit 转向消息前调用)。

        标 steered:首个 result 到达时这些轮(含转向消息轮)一并结算——
        resume 后的回显不可依赖(实验七 B 段 uuids=None),对账机制对
        它们失效,转向语义收口:一条新回答覆盖上下文里所有未回消息。
        """
        for t in stolen:
            t.steered = True
        self._pending.extend(stolen)

    # ---- 内部 ----------------------------------------------------------
    async def _reader(self) -> None:
        """stdout 常驻循环:事件逐行落账,result 结算**发起它的那轮**。"""
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break  # EOF:进程退出/被杀
                raw = line.decode(errors="replace")
                cur = self._current
                if cur is not None and not cur.future.done():
                    if _CONTENT_HEAD.match(raw):
                        self._note_output(cur, raw)
                    elif (_RESULT_HEAD.match(raw) and cur.recorder is not None
                          and not cur.saw_output and _is_empty_shell(raw)):
                        self._hold_empty_result(cur, raw)
                        continue
                got = ClaudeCliRunner._consume(
                    raw, cur.recorder if cur is not None else None)
                if isinstance(got, dict):  # result:本轮终态
                    self.touch()
                    echoed = self._echoed_uuids(got)
                    if (cur is None and self._pending
                            and any(p.steered and not p.future.done()
                                    for p in self._pending)):
                        # Interrupt & send 转向收口:重起后首个 result——
                        # 偷渡轮的回显不可依赖(实验七 B 段 resume 后
                        # uuids=None),转向语义一条新回答覆盖全部未回消息
                        await self._settle_steered(got)
                    elif cur is not None and not cur.future.done():
                        if (echoed
                                and (cur.msg_uuid is None
                                     or cur.msg_uuid not in echoed)
                                and self._match_pending(echoed)):
                            # CC 先为某个直写轮开了轮(它的 stdin 行早于 current
                            # 的——老式轮被 _advance 喂晚于直写):结算被回显的
                            # 排队轮,current 原地继续等自己的 result
                            self._wake_absorbed(got, echoed)
                        else:
                            # 现行规则:结算 current(回显含它/回显为空/陌生 uuid)
                            await self._settle(cur, got)
                    elif self._match_pending(echoed):
                        # 无 current:被 CC 排成独立轮的直写消息到了
                        # (闸门/时序窗口里等着的)——按回显唤醒
                        self._wake_absorbed(got, echoed)
                        await self._advance()
                    else:
                        self._orphan_result(got, cur)
        finally:
            self.closed = True  # 进程已死:会话报废,池须清除
            detail = self._err_tail()
            self._fail_all(
                f"池会话 {self.sid[:8]} 进程退出:{detail or 'stdout 断流'}")

    # ---- 空壳结果防御 ----------------------------------------------------
    # 2026-11-30 实案:上一轮留有后台子 Agent 时,下一条消息喂进去后 CC 先吐一个
    # 0 轮次的空 result(237 毫秒),真正的工作接着在跑。把它当终态结算的后果:
    # 调用方 2 秒拿到空回复,其后的事件没人记账,直到再下一条消息才被算到那一
    # 条头上(账本里 17 次这种结果)。所以:这一轮还没出过任何内容就来了 result,
    # 先扣住不结算——后续有输出就当没发生,宽限期内确实没有输出才按空结果结算。
    # 只对记账的普通轮生效:/compact 走同一个池,本来就没有内容行。

    def _hold_empty_result(self, turn: _PendingTurn, raw: str) -> None:
        self.touch()
        turn.held_raw = raw
        if turn.held_timer is not None:
            turn.held_timer.cancel()
        turn.held_timer = asyncio.get_running_loop().call_later(
            _EMPTY_RESULT_GRACE_SEC, self._release_held, turn)
        logger.warning(
            "池会话 %s 这一轮还没出过内容就来了 result,先扣住等后续输出", self.sid[:8])

    def _note_output(self, turn: _PendingTurn, raw: str) -> None:
        # 空文本的内容行不算「出过内容」:CC 冷启动后会先吐一行空 assistant
        # (961 轮实案),只看行数会把 0 轮次空结果放过去
        if _has_content(raw):
            turn.saw_output = True
            self._drop_held(turn)

    def _drop_held(self, turn: _PendingTurn) -> None:
        if turn.held_timer is not None:
            turn.held_timer.cancel()
            turn.held_timer = None
        turn.held_raw = None

    def _release_held(self, turn: _PendingTurn) -> None:
        """宽限期到(定时器回调):确实没有后续输出,按空结果结算。"""
        turn.held_timer = None
        if (self.closed or self._current is not turn or turn.future.done()
                or turn.held_raw is None):
            return
        task = asyncio.create_task(self._settle_held(turn))
        self._settle_tasks.add(task)
        task.add_done_callback(self._settle_tasks.discard)

    async def _settle_held(self, turn: _PendingTurn) -> None:
        raw = turn.held_raw
        if raw is None:
            return
        turn.held_raw = None
        got = ClaudeCliRunner._consume(raw, turn.recorder)
        if isinstance(got, dict):
            await self._settle(turn, got)

    async def _settle_steered(self, got: dict) -> None:
        """转向收口结算:重起后的首个 result 把偷渡轮(含转向消息轮)
        一并唤醒——同一条回答覆盖上下文里所有未回消息(#56669 交接语义)。

        result 事件只往一个 recorder 落一次(偷渡轮共用会话 recorder;
        无 recorder 的脚本轮跳过)。之后 _advance 正常推进残余队列
        (闸门场景等 resume,这里没有闸门:转向不是 error)。
        """
        rec = next((p.recorder for p in self._pending
                    if p.recorder is not None), None)
        if rec is not None:
            _record_result(rec, got)
        victims = [p for p in self._pending if not p.future.done()]
        self._pending.clear()
        for p in victims:
            p.future.set_result(got)
        self._current = None
        await self._advance()

    async def _settle(self, turn: _PendingTurn, got: dict) -> None:
        self._drop_held(turn)
        self._current = None  # 先清位(锁内由 _advance 重新占)
        if turn.recorder is not None:
            self._last_recorder = turn.recorder  # S3 自唤醒收口的落账口
        echoed = self._echoed_uuids(got)
        if echoed:
            # 并入轮:回显里其余 uuid 对应的排队轮一并被这条 result 结算
            self._wake_absorbed(got, echoed)
        self._gate_on_error(turn, got)
        turn.future.set_result(got)
        await self._advance()

    def _gate_on_error(self, turn: _PendingTurn, got: dict) -> None:
        """S2 失败闸门(Orca 式):error 终态(is_error 且非「⏹ 人为停止」
        类文案)后置位 _paused——该会话后续排队的消息不再自动喂入
        (_advance 封口、submit 不直写),等 resume 端点;暂停事实落一笔
        queue_paused(账本即状态,不加表)。人为停止(急停/⏹)不触发。"""
        if self._paused or not got.get("is_error"):
            return
        if str(got.get("result") or "").lstrip().startswith("⏹"):
            return
        self._paused = True
        if turn.recorder is not None:
            try:
                turn.recorder.append(
                    kind="queue_paused",
                    text=str(got.get("result") or "")[:200])
            except Exception:
                logger.warning("queue_paused 落账失败(不影响执行)", exc_info=True)
        logger.warning(
            "池会话 %s error 终态,排队消息暂停喂入(等 resume): %s",
            self.sid[:8], str(got.get("result") or "")[:120])

    async def resume_queue(self) -> bool:
        """S2 恢复:清暂停标记并推进队列(暂停期间积累的排队消息按序喂入)。
        未暂停/已闭返回 False(端点据此回 409)。"""
        async with self._lock:
            if self.closed or not self._paused:
                return False
            self._paused = False
        await self._advance()
        return True

    def _echoed_uuids(self, got: dict) -> list[str]:
        """result 顶层 user_message_uuids(按吸收顺序);脏值/缺失给空表。"""
        echoed = got.get("user_message_uuids")
        if isinstance(echoed, list) and echoed:
            return [str(u) for u in echoed if u]
        return []

    def _match_pending(self, echoed: list[str]) -> bool:
        """排队轮里有没有回显命中的(msg_uuid 匹配)。"""
        return any(p.msg_uuid and p.msg_uuid in echoed for p in self._pending)

    def _wake_absorbed(self, got: dict, echoed: list[str]) -> None:
        """回显唤醒:result 的 user_message_uuids 里每个 uuid 对应的排队轮
        都拿这一条 result(并入轮:一个 result 结算多个 future)。

        无 await 点:与持锁 submit 对 _pending 的访问天然互斥(单线程事件
        循环,协程不跨界)。已结算/取消的轮跳过;匹配的轮从队列移除。
        """
        self._absorbed.update(echoed)
        for p in list(self._pending):
            if p.msg_uuid and p.msg_uuid in echoed and not p.future.done():
                self._pending.remove(p)
                p.future.set_result(got)

    def _orphan_result(self, got: dict, cur: _PendingTurn | None) -> None:
        """S3 自唤醒收口:无等待方的 result(CC 自开的新轮,后台任务完成)
        记到该会话最近一轮的账上——回复不再随 reader 忽略而丢失。没有可
        落账的轮(该会话还没结算过带 recorder 的轮)照旧丢弃记日志。"""
        rec = cur.recorder if cur is not None else self._last_recorder
        if rec is None:
            logger.warning(
                "池会话 %s 收到无等待轮的 result,已丢弃: %s",
                self.sid[:8], str(got.get("result") or "")[:80])
            return
        _record_result(rec, got)

    async def _advance(self) -> None:
        """一轮结算后推进:取下一个排队轮,喂给 CC 开自己的新一轮。

        P1 真插队后两类队头:直写过的(stdin_sent)只置 current 不重写——
        CC 已收到它的行,会自己为它开轮;没写过的(无 uuid 老式/闸门期间
        积累的)此刻喂入。已被某次回显吸收的(uuid 命中 _absorbed)跳过
        取下一个(result 处理未及移除的兜底)。闸门内(_paused)不推进。
        锁内原子(与 submit 竞争占位,恰一个赢家)。
        """
        async with self._lock:
            if self.closed or self._current is not None:
                return  # 会话已死 / 并发 submit 已占位
            if self._paused:
                return  # S2 失败闸门:排队消息等 resume 端点
            while self._pending:
                nxt = self._pending.popleft()
                if nxt.msg_uuid and nxt.msg_uuid in self._absorbed:
                    continue  # 已被并入轮吸收(future 已醒):不喂不占位
                if nxt.steered and not nxt.future.done():
                    # 偷渡轮只由转向收口结算(首 result 的
                    # _settle_steered);置 current 会干等到超时——塞回原位
                    self._pending.appendleft(nxt)
                    break
                self._current = nxt
                if not nxt.stdin_sent:
                    # 断管:close 已把在途/排队轮全部报错,reader 不外抛
                    with contextlib.suppress(ClaudeExecutionError):
                        await self._write_turn(nxt)
                break

    async def _drain_err(self) -> None:
        while True:
            chunk = await self._proc.stderr.read(65536)
            if not chunk:
                return
            if len(self._err_buf) < ERR_BUF_CAP:
                self._err_buf.extend(chunk[: ERR_BUF_CAP - len(self._err_buf)])

    def _err_tail(self) -> str:
        return self._err_buf.decode(errors="replace").strip()[:300]

    def _fail_all(self, msg: str, *, fatal: type = ClaudeExecutionError) -> None:
        """current + pending 全部唤醒为失败(幂等:done 的跳过)。"""
        turns = ([self._current] if self._current else []) + list(self._pending)
        self._current, self._pending = None, deque()
        for t in turns:
            self._drop_held(t)
            if not t.future.done():
                t.future.set_exception(fatal(msg))


# CC 拒绝以 root 跑 bypassPermissions,除非进程声明身处有意隔离的环境(2.1.322 源码
# isRootOutsideDeliberateSandbox:非 Windows、uid==0、IS_SANDBOX!="1")。以 root 部署
# (WSL/容器/单用户机)是部署方的选择,由平台在 spawn 处替 CC 声明;非 root 部署不注入。
_ROOT_SANDBOX_ENV = {"IS_SANDBOX": "1"}


def _root_sandbox_env() -> dict[str, str]:
    """服务以 root 运行时 CC 子进程需要的放行声明;非 root 或无 euid 的平台为空。"""
    geteuid = getattr(os, "geteuid", None)
    return dict(_ROOT_SANDBOX_ENV) if geteuid is not None and geteuid() == 0 else {}


def _project_env(cwd: str) -> dict[str, str]:
    """项目 .claude/settings.json 的 env 段 → 进程 env(项目自描述透传)。

    缺文件/坏 JSON/无 env 段一律空 dict;标量转 str,嵌套结构剔除。
    """
    try:
        data = json.loads(
            (Path(cwd) / ".claude" / "settings.json").read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    for k, v in (data.get("env") or {}).items():
        if isinstance(v, (str, int, float, bool)):
            out[k] = str(v)
    return out


_OBS_ENV_KEYS = (
    # V2(ADR-010):CC 原生 OTLP 每项目直打——鉴权头进程级,归属天然按项目
    "CLAUDE_CODE_ENABLE_TELEMETRY", "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA",
    "OTEL_TRACES_EXPORTER", "OTEL_METRICS_EXPORTER", "OTEL_LOGS_EXPORTER",
    "OTEL_EXPORTER_OTLP_PROTOCOL", "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_HEADERS",
    # 已退役路线的键:不写入,仅纳入撤除清理(老项目残留自动清)
    "LOONGSUITE_PILOT_SPAN_ATTRIBUTES", "LOONGSUITE_PILOT_ENABLED",
    "TRACE_TO_LANGFUSE", "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL",
)


def write_observability_env(cwd: str, values: dict[str, str] | None) -> None:
    """项目 settings.json 的观测 env 段:values=None 撤全部观测键;其余原样。

    原子替换落盘;观测开关(项目级 Langfuse)的唯一写口。
    """
    p = Path(cwd) / ".claude" / "settings.json"
    try:
        data = json.loads(p.read_text("utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    env = data.get("env") or {}
    for k in _OBS_ENV_KEYS:
        env.pop(k, None)
    if values:
        env.update({k: str(v) for k, v in values.items()
                    if k in _OBS_ENV_KEYS})
    if env:
        data["env"] = env
    else:
        data.pop("env", None)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(p)


MODEL_SOURCE_GATEWAY = "gateway"
# 审批三件套里唯一带控制面本机路径的参数:远端由节点换成本地审批桥配置
_LOCAL_PATH_FLAGS = frozenset({"--mcp-config", "--settings", "--plugin-dir"})


def _drop_local_path_args(argv: list[str]) -> list[str]:
    """剥掉「旗标 + 本机路径」成对参数,其余原序保留。"""
    out: list[str] = []
    skip = False
    for arg in argv:
        if skip:
            skip = False
            continue
        if arg in _LOCAL_PATH_FLAGS:
            skip = True
            continue
        out.append(arg)
    return out


class ClaudeCliRunner:
    """ports.ClaudeRunner 的 subprocess 实现:每次调用起一个 claude -p 进程。

    无常驻、无连接池——CC CLI 本身就是一次一进程的模型;这里只负责
    参数组装、env 注入与失败分级,状态(会话 id)由调用方持久化。
    """

    supports_approval = True  # 热审批桥已接(见 _approval_args)
    supports_session_id = True  # 平台派 id(--session-id 出生证,ADR-007)

    def __init__(
        self, settings: Settings, *, gateway: ModelGateway | None = None,
        remote: RemoteSessionLauncher | None = None,
    ) -> None:
        self._s = settings
        self._gateway = gateway
        # 远端项目的进程启动口(open-workd 节点);None = 只有服务器本机执行
        self._remote = remote
        # 一次性 run() 进程:proc 身份证 → (进程, 归属 sid|None);会话级急停按归属杀
        self._active: dict[int, tuple[asyncio.subprocess.Process, str | None]] = {}
        # 长驻池(ADR-004):sid → _PooledSession;单写者,防 session 文件竞争
        self._pool: dict[str, _PooledSession] = {}
        self._pool_lock = asyncio.Lock()  # 查池/起进程/submit 的原子段
        self._bg_closes: set[asyncio.Task] = set()  # P1-4 旧会话后台收口任务(持引用)
        self._sweeper_task: asyncio.Task | None = None
        # 最近一次 CC 调度快照(argv/env 脱敏/prompt/cwd):「复制调度全貌」用
        self._last_dispatch: dict | None = None
        if _root_sandbox_env():  # 绕过 CC 自带的 root 检查属安全相关行为:启动留痕
            logger.info("服务以 root 运行:claude 子进程注入 %s,否则 CC 拒绝 bypassPermissions",
                        _ROOT_SANDBOX_ENV)

    def busy_session_ids(self) -> list[str]:
        """池里此刻在途/排队的 CC 会话 id(升序,稳定):侧栏「运行中」状态点的数据源。
        纯内存读;已关闭的进程不算。"""
        return sorted(sid for sid, s in self._pool.items() if not s.closed and s.busy)

    def pool_link(self, sid: str) -> dict | None:
        """当前会话与 CC 的长链接状态(ADR-004 池的观察口):

        None = 无长链接(从未起过/已被 TTL 或急停回收,下条消息冷启动);
        dict = 进程活着:busy(在途轮)、idle_sec(距上次活动秒数)。
        纯内存读,给前端 5s 轮询的轻查询。
        """
        s = self._pool.get(sid)
        if s is None or s.closed:
            return None
        return {
            "alive": True,
            "busy": s.busy,
            "idle_sec": int(time.monotonic() - s.last_active),
        }

    async def abort_active(self) -> int:
        """强杀全部进行中的 claude 子进程,返回杀掉数(控制台急停按钮)。

        池进程走 SIGTERM 优雅回收(ADR-004 D7):急停后池为空,
        下次消息按 --resume 无损重起——急停与空闲回收殊途同归。
        """
        n = 0
        for proc, _sid in list(self._active.values()):
            try:
                proc.kill()
                n += 1
            except Exception:
                pass
        self._active.clear()
        for sid in list(self._pool):
            session = self._pool.pop(sid)
            if not session.closed:
                n += 1
            with contextlib.suppress(Exception):
                # fatal:在途轮报 FatalError——顶层分级不降级重跑,急停即停
                await session.close(fatal=True)
        return n

    async def abort_session(self, cc_session_id: str) -> int:
        """会话级急停:只杀该 sid 的池进程与一次性子进程,别的会话线不受牵连。

        同项目多会话并跑时,一条对话的停止按钮不再连坐(修误杀);
        语义与 abort_active 对齐——fatal 收口,在途轮报 FatalError 不重跑,
        下次消息按 --resume 无损重起。不在池/无在途 = no-op 返回 0。
        """
        n = 0
        for key, (proc, sid) in list(self._active.items()):
            if sid != cc_session_id:
                continue
            try:
                proc.kill()
                n += 1
            except Exception:
                pass
            self._active.pop(key, None)
        async with self._pool_lock:
            session = self._pool.pop(cc_session_id, None)
        if session is not None and not session.closed:
            n += 1
            with contextlib.suppress(Exception):
                await session.close(fatal=True)
        return n

    def session_pid(self, cc_session_id: str) -> int | None:
        """会话 → 活动池进程 pid(资源监测用);不在池/已闭 = None(空闲)。"""
        s = self._pool.get(cc_session_id)
        if s is None or s.closed or getattr(s._proc, "is_remote", False):
            return None  # 远端进程的 pid 属于节点:本机 /proc 采样会采到无关进程
        return s._proc.pid

    def queue_paused(self, cc_session_id: str) -> bool:
        """S2 闸门状态:该 CC 会话是否因 error 终态暂停了排队喂入
        (/turns 透出给前端画黄条;不在池 = 没有排队的,恒 False)。"""
        s = self._pool.get(cc_session_id)
        return s is not None and not s.closed and s._paused

    async def resume_queue(self, cc_session_id: str) -> bool:
        """S2 恢复闸门:清暂停标记并按序喂入积累的排队消息。
        会话不在池/未暂停返回 False(端点据此回 409)。"""
        s = self._pool.get(cc_session_id)
        if s is None or s.closed:
            return False
        return await s.resume_queue()

    async def close_pool(self, *, fatal: bool = False) -> None:
        """优雅停机:全池 SIGTERM 收口(lifespan finally 调;开关关时池恒空)。

        fatal=True 为关停语义(P1-5):在途轮报致命错误(run 顶层不降级
        重跑、文案温和报停),杜绝「重启时降级再起 one-shot → 孤儿进程」。
        """
        for sid in list(self._pool):
            session = self._pool.pop(sid)
            with contextlib.suppress(Exception):
                await session.close(fatal=fatal)
        if self._sweeper_task is not None:
            self._sweeper_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._sweeper_task
            self._sweeper_task = None

    async def _sweep_once(self) -> int:
        """池清扫(ADR-004 D4):空闲超 TTL 回收 + 超上限挤掉最久空闲。

        忙进程(在途/排队)绝不回收——TTL 语义是"闲置多少分钟暂停双向
        通道",不是任务限时。closed 残留条目顺手清除。
        """
        now = time.monotonic()
        victims: list[str] = [sid for sid, s in self._pool.items() if s.closed]
        idle: list[tuple[float, str]] = []
        for sid, s in self._pool.items():
            if s.closed:
                continue
            if s.idle and now - s.last_active > self._s.cc_idle_ttl_sec:
                victims.append(sid)
            elif s.idle:
                idle.append((s.last_active, sid))
        overflow = len(self._pool) - len(set(victims)) - self._s.cc_pool_max
        if overflow > 0:
            idle.sort()  # 最久未动在前:LRU 挤出
            victims.extend(sid for _, sid in idle[:overflow])
        n = 0
        for sid in dict.fromkeys(victims):  # 去重保序
            session = self._pool.pop(sid, None)
            if session is None:
                continue
            if not session.closed and not session.idle:
                # P1-6:收集后、前一个 close 的 await 窗口内变忙——放回
                # 留给下一轮,绝不打断在途轮(打断=整轮降级重跑副作用)
                self._pool[sid] = session
                continue
            with contextlib.suppress(Exception):
                await session.close()
            n += 1
        return n

    def start_sweeper(self, interval: float = 60.0) -> None:
        """起后台清扫循环(main lifespan 调);已起或开关关时 no-op。"""
        if self._sweeper_task is not None or not self._s.cc_persistent:
            return

        async def _loop() -> None:
            while True:
                await asyncio.sleep(interval)
                with contextlib.suppress(Exception):
                    await self._sweep_once()

        self._sweeper_task = asyncio.create_task(_loop())

    async def run(
        self,
        prompt: str,
        session_id: str | None = None,
        *,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
        recorder=None,
        approval: bool = False,
        new_session_id: str | None = None,
        msg_uuid: str | None = None,
        interrupt: bool = False,
        node_id: int | None = None,
    ) -> ClaudeResult:
        """执行入口,唯一带重试语义的一层(参数契约见 ports.ClaudeRunner)。

        失败分级:
        - 超时:直接抛——同样的负载重跑只会再等一次 4h,不解决任何问题;
        - 带会话失败:会话可能过期/被清理,与本次负载无关 → 降级新会话重跑
          一次(丢失的是上下文连续性,保住的是这轮任务);
        - 新会话失败:负载本身的问题,重试无意义,抛给上游走用户可见报错;
        - 网关不可用:GatewayUnavailableError 属确定性失败,直抛不重跑
          (ADR-014 D2:修复入口在网关侧,重跑必然再撞)。

        interrupt(Interrupt & send):忙会话打断转向(见 _pooled_exec);
        只影响首 dispatch——降级重跑轮不携带(转向语义已消费完)。
        """
        kw = dict(packs=packs, cwd=cwd, model=model,
                  permission_mode=permission_mode,
                  recorder=recorder,
                  approval=approval, new_session_id=new_session_id,
                  msg_uuid=msg_uuid, interrupt=interrupt, node_id=node_id)
        try:
            return await self._dispatch(prompt, session_id, **kw)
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
            # 由这里补(记录的是实际重发的完整 prompt);对账锚的是
            # 「这条消息」不是「第几次尝试」,msg_uuid 一并带上。
            if recorder is not None:
                recorder.begin()
                recorder.append(kind="prompt", text=prompt[:4000], payload=prompt,
                                msg_uuid=msg_uuid)
            kw.pop("interrupt", None)  # 降级 one-shot:转向语义已消费完
            return await self._exec(prompt, None, **kw)

    async def _dispatch(self, prompt: str, session_id: str | None, *,
                        new_session_id: str | None = None, **kw):
        """执行分派(ADR-004 D1/D8):带 sid 且开关开 → 长驻池;否则 one-shot。

        降级重跑(顶层 except 分支)显式走 _exec(None):新会话 one-shot,
        永不回池——降级链的终点必须是行为完全已知的路径。
        interrupt 只对池路径生效(one-shot 无「忙」概念,无处转向)。
        """
        sid = session_id or new_session_id  # 首建:平台派的 id 也是池键
        if self._s.cc_persistent and sid:
            return await self._pooled_exec(
                prompt, sid, resuming=session_id is not None, **kw)
        kw.pop("interrupt", None)  # one-shot 无忙会话可打断:剥掉防脏参数
        return await self._exec(prompt, session_id,
                                new_session_id=new_session_id, **kw)

    def _approval_args(self) -> tuple[list[str], dict[str, str]]:
        """热审批接线(MCP 域 wiring 用例;2026-11-22 域收敛,行为零变化)。"""
        from modules.mcp.domain.wiring import approval_args

        return approval_args(self._s.approval_mcp_config)

    def _assemble(
        self, *, packs: Sequence[str], model: str | None,
        approval: bool = False, node_id: int | None = None,
    ) -> tuple[list[str], dict[str, str], list[str]]:
        """公共参数组装:模型路由 argv/env + 技能包目录(one-shot 与池共用)。

        网关不可用时 _model_args 抛 GatewayUnavailableError——发生在 spawn
        之前,快速失败不起进程。远端项目走 _assemble_remote(见其注释)。
        """
        from modules.mcp.domain.wiring import passthrough_env

        if node_id is not None:
            return self._assemble_remote(node_id, model=model, approval=approval)

        model_argv, env = self._model_args(model)
        # 连接器凭证随行(机制在 MCP 域 wiring):厂商 key 名单是装配数据
        # (settings),注入机制不认识具体厂商
        credentials = (
            {"ZHIPU_API_KEY": self._s.zhipu_api_key}
            if self._s.zhipu_api_key else {})
        passthrough = passthrough_env(credentials)
        if passthrough:
            env = {**(env or {}), **passthrough}
        if approval:
            a_argv, a_env = self._approval_args()
            model_argv = model_argv + a_argv
            env = {**(env or {}), **a_env}
        return model_argv, env, self._pack_dirs(packs)

    def _remote_launcher(self) -> RemoteSessionLauncher:
        if self._remote is None:
            raise ClaudeFatalError("远端执行未装配:该项目归属 open-workd 节点,控制面无法启动")
        return self._remote

    def _assemble_remote(
        self, node_id: int, *, model: str | None, approval: bool,
    ) -> tuple[list[str], dict[str, str], list[str]]:
        """远端项目的参数组装:只给与机器无关的部分,控制面本机路径一律不出现。

        --settings(网关钉死文件)、--mcp-config(审批桥配置)、--plugin-dir(技能包目录)
        都是控制面绝对路径,节点上不存在:由节点按本机路径追加(Task 3);网关 env
        (ANTHROPIC_*)同理由节点按模型来源生成,真实密钥不出控制面(D15/D16)。
        模型来源 gateway:网关须在跑(节点经隧道回打它),--model 用网关别名;
        subscription:用该机已登录的 CC 账号,网关别名对它无意义;仅 CC 自带别名
        (opus/sonnet/haiku)会带 --model,其余不带。
        连接器凭证(ZHIPU_API_KEY 等)不随行:密钥不下发到节点。
        """
        launcher = self._remote_launcher()
        argv: list[str] = []
        env: dict[str, str] = {}
        if launcher.model_source(node_id) == MODEL_SOURCE_GATEWAY:
            if self._gateway is None or not self._gateway.is_running():
                state = self._gateway.state() if self._gateway is not None else "absent"
                raise GatewayUnavailableError(
                    f"模型网关不可用(state={state}):远端机器经隧道使用平台网关,"
                    "请启动网关或把该机器的模型来源切到订阅")
            final_model = model or self._s.claude_model or None
            if final_model:
                argv += ["--model", final_model]
        elif sub_model := subscription_model(model):
            # 订阅:只放行 CC 自带别名(opus/sonnet/haiku),网关别名一律丢弃
            argv += ["--model", sub_model]
        if approval:
            a_argv, a_env = self._approval_args()
            argv += _drop_local_path_args(a_argv)
            env.update(a_env)
        return argv, env, []

    async def _launch(
        self, args: list[str], cwd: str, env: dict[str, str] | None, node_id: int | None,
    ):
        """ProcessLauncher 接缝:服务器项目走本机 _spawn(原测试注入点不变),
        远端项目经节点 session.start,拿回 Process 同形对象,池/读循环/急停逻辑原样复用。"""
        if node_id is None:
            return await self._spawn(args, cwd, env)
        try:
            # args[0] 是程序名:节点按自己的 claude_command 启动
            return await self._remote_launcher().start_session(
                node_id, list(args[1:]), cwd, dict(env or {}))
        except OSError as e:
            raise ClaudeFatalError(str(e) or "归属机器无法启动 claude") from e

    def _remember_dispatch(self, args, cwd, env, prompt: str) -> None:
        """记最近一次 CC 调度快照(argv/env 脱敏/prompt/cwd)。

        在调用处记而非 _spawn 内:测试替换 _spawn 时不丢快照。"""
        self._last_dispatch = {
            "at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "command": " ".join(shlex.quote(a) for a in args),  # 原生命令行,顺序原样
            "argv": list(args),
            "env": self._redact_env(env or {}),
            "cwd": cwd,
            "prompt": prompt[:20000],
            "via": "spawn",
        }

    def _note_fed(self, prompt: str) -> None:
        """池化会话 stdin 喂轮时同步快照的 prompt(2026-12-09 用户实报盲区):
        快照原本只在起进程那一刻记 argv+首条 prompt,长链接会话后续每轮
        走 stdin、不起进程——「复制最近 CC 调度全貌」看不到最近轮的
        prompt,排障时误以为内容没发出去。via 字段区分两种来源。"""
        d = self._last_dispatch
        if d is None:
            return  # 没起过进程就没有快照可挂(理论不可达:submit 前必有进程)
        d["at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        d["prompt"] = prompt[:20000]
        d["via"] = "stdin"

    async def _spawn(
        self, args: list[str], cwd: str, env: dict[str, str] | None
    ) -> asyncio.subprocess.Process:
        """起 claude 子进程(one-shot 与池共用;测试注入点)。

        项目 .claude/settings.json 的 env 段自动合并(CC 启动期变量如 OTEL
        exporter 读的是进程 env,settings 块自身注入时机太晚——2026-10-19 实案)。
        root 部署的沙箱声明垫底(见 _root_sandbox_env):三条 spawn 路径一处收口。
        """
        merged = {**_root_sandbox_env(), **_project_env(cwd)}
        if env:
            merged.update(env)  # 调用方显式 env 优先(网关切换等)
        try:
            return await asyncio.create_subprocess_exec(
                *args,
                cwd=cwd,
                stdin=asyncio.subprocess.PIPE,  # 池进程的喂食通道;one-shot 起进程后即关(见 _exec)
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env={**os.environ, **merged} if merged else None,  # 合并 os.environ:PATH 等不丢
                # 行缓冲上限 16MB:stream-json 的单行事件可能很大(整份工具输出
                # 一行 JSON),默认 64KB 会抛 "Separator is not found"
                limit=16 * 1024 * 1024,
            )
        except FileNotFoundError as e:
            raise ClaudeFatalError("找不到 claude 命令,请确认已安装并位于 PATH") from e
        except OSError as e:
            # fork 失败/EMFILE 等同为确定性失败:不能裸穿端口契约的异常族
            raise ClaudeFatalError(f"起 claude 子进程失败: {e}") from e

    async def _pooled_exec(
        self,
        prompt: str,
        session_id: str,
        *,
        resuming: bool = True,
        packs: Sequence[str] = (),
        cwd: str | None = None,
        model: str | None = None,
        permission_mode: str | None = None,
        recorder=None,
        approval: bool = False,
        msg_uuid: str | None = None,
        interrupt: bool = False,
        node_id: int | None = None,
    ) -> ClaudeResult:
        """池路径(ADR-004):复用长驻进程,写 stdin + FIFO 等 result。

        首建(resuming=False,ADR-007)用 --session-id 出生证,续跑用
        --resume 回程票,二者互斥;指纹(model/权限/包/cwd/挂桥/形态)
        不同即换进程:空闲回收重起;忙时打断
        当前轮——被打断的调用方走顶层"带会话失败 → one-shot 降级"自愈。
        首喂失败(进程立即退)同样上抛交顶层降级(D1)。

        interrupt=True(Interrupt & send,2026-12-06):会话忙则打断转向
        ——SIGTERM 杀进程(等退,防新旧进程同写一份 transcript)、偷渡
        排队轮、--resume 重起、新消息忙时直写(stdin 到达即跑)。不忙/
        不在池 = 普通发送(interrupt 无处发力,自然降级)。
        """
        if not (prompt or "").strip():
            raise ClaudeFatalError("prompt 为空:拒绝起 claude(空指令 CLI 必报错)")
        model_argv, env, pack_dirs = self._assemble(
            packs=packs, model=model, approval=approval, node_id=node_id)
        workdir = cwd or str(self._s.claude_cwd)
        fingerprint: tuple = (workdir, tuple(model_argv), permission_mode or "",
                              tuple(pack_dirs), approval, resuming)
        if node_id is not None:
            # 池化指纹纳入机器:同 sid 换了归属机器必须换进程;远端包目录由节点决定,
            # 包名也进指纹,授权变化同样触发重起
            fingerprint = (*fingerprint, ("node", node_id), tuple(packs))
        # ---- interrupt 第一段(锁内):偷轮封门发 SIGTERM,出锁等退 ----
        old: _PooledSession | None = None
        stolen: list[_PendingTurn] = []
        if interrupt:
            async with self._pool_lock:
                session = self._pool.get(session_id)
                if session is not None and not session.closed and session.busy:
                    stolen = await session.steal_and_seal()
                    self._pool.pop(session_id, None)
                    old = session
            if old is not None:
                await old.graceful_exit()  # 锁外等退(≤15s):transcript 落盘
        # P1-4:锁只护「查池+占位+起进程」(毫秒级);旧会话收口(最坏
        # 15-30s)与 submit(管道拥塞可长挂)一律出锁——单会话的收尾
        # 不得串行化其他 sender 的消息分派
        stale: _PooledSession | None = None
        adopted = False
        async with self._pool_lock:
            session = self._pool.get(session_id)
            if session is not None and (session.closed or session.fingerprint != fingerprint):
                self._pool.pop(session_id, None)
                stale = session  # 忙=打断(D3 简化:谁切换谁打断,自愈兜底)
                session = None
            if session is None:
                args = [
                    "claude", "-p",
                    "--input-format", "stream-json",
                    "--output-format", "stream-json",
                    "--verbose",
                    # 出生证与回程票互斥(ADR-007:组合语义未文档化,规避)
                    *(["--resume", session_id] if resuming
                      else ["--session-id", session_id]),
                ]
                if permission_mode:
                    args += ["--permission-mode", permission_mode]
                args += model_argv
                for d in pack_dirs:
                    args += ["--plugin-dir", d]
                self._remember_dispatch(args, workdir, env, prompt)
                # ADR-016 D2:审批桥靠 env 认会话(桥 post 带回,审批表归属)
                env = {**(env or {}), "OGW_CC_SID": session_id}
                proc = await self._launch(args, workdir, env, node_id)
                session = _PooledSession(
                    session_id, fingerprint, proc, on_feed=self._note_fed)
                await session.start()
                self._pool[session_id] = session
            if stolen and not session.closed:
                # 偷渡轮挂进(重起的或窗口期别的 sender 起的)现役会话
                session.adopt_stolen(stolen)
                adopted = True
        if not adopted and stolen:
            # 极端:窗口期会话又被摘了(指纹切换)——偷渡轮如实报转向,
            # 不许挂着 4 小时等一个不会来的回显
            for p in stolen:
                if not p.future.done():
                    p.future.set_exception(ClaudeFatalError(
                        "⏹ 排队消息已随打断转向失效,请重发(对话历史已保存)"))
        if stale is not None:
            # 旧会话后台收口(不挡新轮):持引用防 GC,done 自摘(RUF006)
            _t = asyncio.create_task(stale.close())
            self._bg_closes.add(_t)
            _t.add_done_callback(self._bg_closes.discard)
        try:
            fut = await session.submit(prompt, recorder, msg_uuid)  # 出锁:管道拥塞不串行化他人
        except ClaudeExecutionError:
            # 首喂即败(CC 升级改输入协议的最可能表现):出池交顶层降级
            async with self._pool_lock:
                if self._pool.get(session_id) is session:
                    self._pool.pop(session_id)
            raise
        return await self._settle_pooled(session, session_id, fut)

    async def _settle_pooled(
        self, session: _PooledSession, session_id: str, fut: asyncio.Future
    ) -> ClaudeResult:
        """池路径结算公共段:等 result;超时/崩溃出池回收;终态转 ClaudeResult。"""
        try:
            ev = await asyncio.wait_for(fut, timeout=self._s.claude_timeout)
        except TimeoutError as e:
            # 超时回收整个进程(ADR-004 D6):长驻让位确定性;下次 run 重起
            async with self._pool_lock:
                if self._pool.get(session_id) is session:
                    self._pool.pop(session_id)
            await session.close()
            raise ClaudeTimeoutError(
                f"claude 执行超时(>{self._s.claude_timeout}s),进程已回收") from e
        except ClaudeExecutionError:
            # 进程崩溃:出池,顶层按"带会话失败"分级降级
            async with self._pool_lock:
                if self._pool.get(session_id) is session:
                    self._pool.pop(session_id)
            raise
        if ev.get("is_error"):
            # 终态自报错误:错误文本不能当正常回复发给用户
            raise ClaudeExecutionError(
                "claude 终态报错: " + str(ev.get("result") or "")[:300])
        return ClaudeResult(
            text=str(ev.get("result") or "").strip(),
            session_id=ev.get("session_id") or session_id,
        )

    # ---- 会话运维:忙线查询 / 单线回收 / 手动压缩 ------------------------
    def is_busy(self, cc_session_id: str) -> bool:
        """该 CC 会话的池进程是否在途/排队(删除防忙线、压缩防插队)。"""
        s = self._pool.get(cc_session_id)
        return s is not None and not s.closed and s.busy

    async def close_session(self, cc_session_id: str) -> None:
        """回收该 sid 的池进程(删除线后防 --resume 复活);不在池 no-op。"""
        async with self._pool_lock:
            session = self._pool.pop(cc_session_id, None)
        if session is not None and not session.closed:
            with contextlib.suppress(Exception):
                await session.close()

    async def compact(
        self, session_id: str, *, cwd: str | None = None, model: str | None = None,
        node_id: int | None = None,
    ) -> ClaudeResult:
        """对既有会话触发 CC /compact:转录浓缩为摘要,上下文窗口回血。

        model 由调用方按该会话普通轮同款解析传入(漏传时退全局默认,
        安全网保证仍绑网关)。实测 2.1.289:stream-json stdin 喂
        "/compact" 即真压缩(compact_boundary 事件 + isCompactSummary
        摘要行落转录),session_id 不变。复用池中该 sid 的进程(指纹宽松:
        compact 不改 model/权限/包,借现有进程提交即可;进程本身已带网关
        配置);池空则按裸指纹重起(--resume 保连续,argv 经 _model_args
        绑网关),下次正常轮按指纹切换
        自然换回。不走 run():降级重试会在新会话里发 "/compact" 文本,毫无
        意义;忙线直接拒绝——排在长任务后面的压缩,用户等到的只是超时。
        """
        if self.is_busy(session_id):
            raise ClaudeExecutionError("该会话有任务在跑,等它完成再压缩")
        if not self._s.cc_persistent:
            return await self._exec(
                "/compact", session_id, cwd=cwd, model=model, node_id=node_id)
        workdir = cwd or str(self._s.claude_cwd)
        # 两个分支同款模型语义:调用方解析的别名优先,漏传退全局默认;
        # 安全网恒绑网关(env + --settings 覆盖 user settings 直连 env,
        # ADR-014 D1 无第二条路);网关不可用在 spawn 之前抛错,不起裸进程
        if node_id is None:
            model_argv, gw_env = self._model_args(model)
        else:
            model_argv, gw_env, _ = self._assemble_remote(node_id, model=model, approval=False)
        async with self._pool_lock:
            session = self._pool.get(session_id)
            if session is not None and session.closed:
                session = None
            if session is None:
                args = [
                    "claude", "-p",
                    "--input-format", "stream-json",
                    "--output-format", "stream-json",
                    "--verbose",
                    "--resume", session_id,
                    *model_argv,
                ]
                self._remember_dispatch(args, workdir, gw_env, "/compact")
                proc = await self._launch(args, workdir, gw_env, node_id)
                session = _PooledSession(
                    session_id, ("compact",), proc, on_feed=self._note_fed)
                await session.start()
                self._pool[session_id] = session
            try:
                fut = await session.submit("/compact", None)
            except ClaudeExecutionError:
                if self._pool.get(session_id) is session:
                    self._pool.pop(session_id)
                raise
        return await self._settle_pooled(session, session_id, fut)

    def last_dispatch(self) -> dict | None:
        """最近一次 CC 调度快照(前端复制全貌用);尚未调度过为 None。"""
        return self._last_dispatch

    @staticmethod
    def _redact_env(env: dict[str, str]) -> dict[str, str]:
        """env 逐项脱敏:键名含 KEY/TOKEN/SECRET/PASSWORD(不区分大小写)
        整值打码——自定义网关 master key 格式任意,不一定带 sk- 前缀,
        按值格式打码有洞(线上实测 ZHIPU_API_KEY 49 字明文漏出);其余
        键的值再走 _redact 的格式模式兜底(sk- 前缀、KEY=value 内嵌等)。"""
        out: dict[str, str] = {}
        for k, v in env.items():
            if any(t in k.upper() for t in _SENSITIVE_KEY_MARKS):
                out[k] = "***REDACTED***"
            else:
                out[k] = _redact(v)
        return out

    def _model_args(
        self, model: str | None
    ) -> tuple[list[str], dict[str, str]]:
        """模型路由(ADR-014 D1 安全网):只要起 CC 进程就必须绑网关,
        与是否解析出模型无关——final_model 空只影响 --model 传不传,
        env 注入与 --settings 覆盖文件恒在(防 user settings 直连回落;
        生产实查:claude_model 配错前缀读空,model=None 调用静默直连)。

        模型优先级 model(单次路由)> claude_model(全局默认);别名只有
        网关认识,env 指向网关让 CC 经它访问任意 provider。网关不可用
        抛 GatewayUnavailableError,不降级直连。网关 env 在 _spawn 里
        显式覆盖项目 settings.json 与 os.environ 的同名变量;CC 启动
        还会用 user settings(~/.claude/settings.json)的 env 块反向覆盖
        继承变量(一期发版实查),故同时追加 --settings 文件把变量钉死
        在 CLI 内(优先级高于 user settings;D6 人工 CLI 不受影响)。
        """
        final_model = model or self._s.claude_model or None  # 单次路由优先于全局默认
        if self._gateway is None or not self._gateway.is_running():
            state = (self._gateway.state() if self._gateway is not None
                     else "absent")
            raise GatewayUnavailableError(
                f"模型网关不可用(state={state},mode={self._s.gateway_mode}):"
                "CC 会话必须经 LiteLLM 网关,无第二条路(ADR-014 D1);"
                "请启动网关或检查 OGW_GATEWAY_* 配置")
        env = {
            "ANTHROPIC_BASE_URL": self._gateway.base_url(),
            "ANTHROPIC_API_KEY": self._gateway.api_key(),
        }
        argv = self._gateway_settings_args(env)
        if final_model:
            argv = ["--model", final_model, *argv]
        return argv, env

    def _gateway_settings_args(self, env: dict[str, str]) -> list[str]:
        """网关通道的 --settings 覆盖文件:只含 env.ANTHROPIC_* 两键。

        key 走 0600 文件绝不进 argv(ps 可见=泄露面);落服务数据目录
        (db 同级,同 litellm.yaml 落位),不进任何项目 workspace;路径必须
        绝对化——CC spawn 的 cwd 是各项目目录,相对路径会在项目下解析而
        失焦(Settings file not found);内容随网关 url/key 变化按差异重写
        (原子替换),幂等。
        """
        content = json.dumps(
            {"env": {
                "ANTHROPIC_BASE_URL": env["ANTHROPIC_BASE_URL"],
                "ANTHROPIC_API_KEY": env["ANTHROPIC_API_KEY"],
            }},
            ensure_ascii=False, indent=2)
        path = Path(self._s.db_path).resolve().parent / "cc-gateway-settings.json"
        if not path.exists() or path.read_text("utf-8") != content:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(content, encoding="utf-8")
            tmp.chmod(0o600)
            tmp.replace(path)
        path.chmod(0o600)  # 幂等兜底:历史文件/异常中断后权限漂移归位
        return ["--settings", str(path)]

    def _pack_dirs(self, packs: Sequence[str]) -> list[str]:
        """白名单校验:包名必须在 pack_root 下且带 plugin 元数据,防路径穿越。

        授权包在前、平台内置包(platform 单包多技能)常驻追加在后(不经项目
        授权;目录缺失静默跳过,不因平台包让会话起不来)。
        """
        root = self._s.pack_root.resolve()
        dirs: list[str] = []
        for name in packs:
            d = (self._s.pack_root / name).resolve()
            if not d.is_relative_to(root):
                raise ClaudeFatalError(f"非法技能包: {name}")  # 路径穿越:确定性失败,重跑必然复现
            if not (d / ".claude-plugin").is_dir():
                # 授权了但目录不在(运行时数据漂移:包被删、迁移漏拷、pull 删掉了改为不入库的包):
                # 跳过并告警,不让该项目的全部消息失败(2026-12-07 copywriting 移出仓库时的教训)
                logger.warning("技能包目录缺失,本次跳过: %s(期望 %s)", name, d)
                continue
            dirs.append(str(d))
        for name in PLATFORM_PACKS:
            d = (BUILTIN_PACK_ROOT / name).resolve()
            if (d / ".claude-plugin").is_dir() and str(d) not in dirs:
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
        recorder=None,
        approval: bool = False,
        new_session_id: str | None = None,
        msg_uuid: str | None = None,
        node_id: int | None = None,
    ) -> ClaudeResult:
        """单次 subprocess 执行(无重试),干三件事:拼 argv、备 env、收结果。

        msg_uuid 在此路径无法随行(prompt 走命令行参数,stream-json 的
        stdin 通道不用)——收下但忽略,对账退回旧行为;参数仍在是为了
        run() 的重试 kw 透传不挑路径。
        argv:基础 -p+json,按需追加 --resume/--permission-mode/--model/--plugin-dir;
        模型最终只有一个 --model,优先级 model(网关别名)> 全局默认
        (claude_model),一律绑网关;网关不可用抛 GatewayUnavailableError;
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
        elif new_session_id:
            args += ["--session-id", new_session_id]
        if permission_mode:
            args += ["--permission-mode", permission_mode]
        model_argv, env, pack_dirs = self._assemble(
            packs=packs, model=model, approval=approval, node_id=node_id)
        args += model_argv
        for d in pack_dirs:
            args += ["--plugin-dir", d]
        self._remember_dispatch(args, cwd or str(self._s.claude_cwd), env, prompt)
        # ADR-016 D2:one-shot 同款带会话标识(首建用平台派 id,续跑用 resume id)
        env = {**(env or {}),
               "OGW_CC_SID": session_id or new_session_id or ""}
        proc = await self._launch(args, cwd or str(self._s.claude_cwd), env, node_id)
        # prompt 已走命令行:stdin 管道不关,CC 会干等 3 秒再开跑并告警(实测 2.1.322
        # "no stdin data received in 3s");立即关闭 = 声明没有管道输入
        if proc.stdin is not None:
            proc.stdin.close()
        self._active[id(proc)] = (proc, session_id or new_session_id)
        _mark_started(recorder)  # 进程已起=已交给 CC(此路径 prompt 走命令行,无 stdin)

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
                if len(err_buf) < ERR_BUF_CAP:  # 超限丢弃:失败时只取头部 300 字
                    err_buf.extend(chunk[: ERR_BUF_CAP - len(err_buf)])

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
            # stderr 排干有上限:claude 被 kill 后,其 MCP 插件的 stdio server
            # (孙进程)若持写端不退出,stderr 永不 EOF——没有超时就会把
            # "超时即惩罚"拖成"超时即挂死"
            with contextlib.suppress(Exception):
                await asyncio.wait_for(err_task, timeout=ERR_DRAIN_TIMEOUT)

        rc = proc.returncode
        if rc is not None and rc < 0:
            # 被信号终止 = 急停/OOM 等外部强杀(超时路径在 TimeoutError 分支
            # 先抛,走不到这里):与负载和会话都无关的确定终局,绝不降级重跑
            # 用户视角这是动作结果不是故障:急停按钮/服务重启,历史都在
            raise ClaudeFatalError(
                "⏹ 本轮已停止(停止按钮或服务重启)——对话历史已保存,"
                "重发任务即可继续")
        if proc.returncode != 0:
            detail = err_buf.decode(errors="replace").strip()[:300]
            raise ClaudeExecutionError(f"claude 退出码 {proc.returncode}: {detail or '无输出'}")
        if result_ev is None:
            raise ClaudeExecutionError("stream-json 流中无 result 终态行")
        if result_ev.get("is_error"):
            # 退出码 0 但终态自报错误:错误文本不能当正常回复发给用户
            raise ClaudeExecutionError(
                "claude 终态报错: "
                + str(result_ev.get("result") or "")[:300]
            )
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
            # 宁缺毋假,但不零日志:线上丢事件时要有定位线索(账本 H3)
            logger.warning("stream-json 坏行已跳过: %r", raw[:120])
            return None
        etype = ev.get("type")
        if etype == "result":
            # 终态也落账(text 摘要/payload 全量/吸收清单,见 _record_result)
            if recorder is not None:
                _record_result(recorder, ev)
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
                # 摘要只认字符串入参(路径/命令等):Edit 的 edits 是
                # list,str() 会产 "[{...}]" Python repr 污染列表 UI
                head = next((v for v in inp.values() if isinstance(v, str) and v), "")
                recorder.append(kind="tool_use", tool=str(b.get("name") or "")[:64],
                                text=_redact(head)[:60],
                                payload=_cap_payload(_redact(json.dumps(b, ensure_ascii=False))))
            elif btype == "tool_result":
                c = b.get("content")
                body = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                recorder.append(kind="tool_result", text=_redact(body)[:4000],
                                payload=_cap_payload(_redact(json.dumps(b, ensure_ascii=False))))
            elif btype in ("text", "thinking"):
                recorder.append(kind=btype, text=_redact(str(b.get("text") or ""))[:4000],
                                payload=_cap_payload(_redact(json.dumps(b, ensure_ascii=False))))
        patch = _edit_patch(ev) if etype == "user" else None
        if patch is not None:  # 每轮更改的数据源:记在该次工具结果之后,按 ref 配对
            recorder.append(kind="edit_patch", text=_redact(patch["file_path"])[:4000],
                            payload=_cap_payload(_redact(json.dumps(patch, ensure_ascii=False))))
        return None
