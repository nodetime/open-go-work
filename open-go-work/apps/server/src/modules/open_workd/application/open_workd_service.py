"""open-workd 用例:启动令牌、注册、节点列表、按需评估;长连接会话委托 NodeSessionHandler。"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import ntpath
import platform
import posixpath
import re
import secrets
import socket
from collections.abc import Callable, Iterable, Mapping
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from domain.execution import MachineUnavailable
from domain.timeutil import now_utc
from infrastructure.project_layout import LAYOUT_DIRS, render_agents_md
from modules.open_workd.application.connection_registry import ConnectionRegistry
from modules.open_workd.application.exec_hub import ExecHub
from modules.open_workd.application.node_session import NodeSessionHandler, SessionConfig
from modules.open_workd.application.pack_sync import PackSyncService
from modules.open_workd.application.remote_exec import RemoteExec
from modules.open_workd.application.stream_ack import StreamCursorBook
from modules.open_workd.application.tunnel_service import TunnelService
from modules.open_workd.domain.machine import (
    REASON_OFFLINE,
    REASON_REVOKED,
    SERVER_MACHINE_ID,
    AvailabilityStatus,
    MachineKind,
    MachineRef,
    cwd_within_work_dirs,
    kind_of_label,
    machine_availability,
    normalize_node_path,
    server_availability,
)
from modules.open_workd.domain.machine_tags import (
    InvalidTags,
    normalize_user_tags,
    server_system_tags,
    system_tags,
)
from modules.open_workd.domain.node import (
    AssessmentBlocked,
    AssessmentRecord,
    CwdNotAllowed,
    DoctorFakeRejected,
    NodeNotFound,
    NodeOffline,
    NodeRecord,
    NodeRevoked,
    NodeSummary,
    OpenWorkdError,
    RpcRemoteError,
    RpcTimeout,
    SshTargetInfo,
    TokenInvalid,
    WorkDirsUnavailable,
    assessment_items_json,
    compute_verdict,
    decode_public_key,
    has_doctor_fake_item,
    state_after_assessment,
)
from modules.open_workd.domain.ports import ConnectionClosed, NodeConnection, OpenWorkdStore
from modules.open_workd.domain.protocol import (
    ENROLL_TOKEN_TTL_SECONDS,
    STALE_AFTER_SECONDS,
    EnrollRequest,
    EnrollResponse,
    EnrollTokenResponse,
    NodeAssessResult,
)
from modules.open_workd.domain.protocol_gen import Label, NodeState, Verdict

logger = logging.getLogger(__name__)

TOKEN_BYTES: Final = 32
# 固定前缀:token_urlsafe 可能以 "-" 开头,节点 CLI 会把它当成未知选项
TOKEN_PREFIX: Final = "owt_"
ASSESS_TIMEOUT_SECONDS: Final = 30.0
METHOD_NODE_ASSESS: Final = "node.assess"
METHOD_FS_MKDIR: Final = "fs.mkdir"
METHOD_FS_REMOVE: Final = "fs.remove"
METHOD_FS_WRITE: Final = "fs.write"
FS_WRITE_CREATE: Final = "create"  # O_EXCL:已存在即拒,播种不覆盖用户文件
FS_WRITE_OVERWRITE: Final = "overwrite"  # 刷新模板:强制对齐当前模板
AGENTS_FILE: Final = "AGENTS.md"
_WINDOWS_DRIVE_PATH: Final = re.compile(r"^[A-Za-z]:[\\/]")
METHOD_GOV_CONFIGURE: Final = "gov.configure"
METHOD_GOV_REVOKE: Final = "gov.revoke"
CONFIGURE_TIMEOUT_SECONDS: Final = 10.0
MKDIR_TIMEOUT_SECONDS: Final = 3.0
# 远端 CC 升级(2026-12-12):经 PTY npm install,慢网给足 10 分钟
CC_UPGRADE_TIMEOUT_SECONDS: Final = 600.0
_CLAUDE_VERSION_RE: Final = re.compile(r"\b(\d+\.\d+\.\d+)\b")


class UpgradeInProgress(OpenWorkdError):
    """该节点的 Claude Code 升级已在进行中(防重入)。"""


class ClaudeUpgradeFailed(OpenWorkdError):
    """远端升级未在期限内完成或节点侧报错。"""


_ANSI_RE: Final = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*(?:\x07|\x1b\\\\)")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _clean_pty_lines(chunk: str, sent_cmd: str) -> list[str]:
    """PTY 帧清洗成可读行:剥 ANSI/OSC,压 \r,去命令回显与 marker 行。"""
    text = _strip_ansi(chunk).replace("\r", "")
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line == sent_cmd or line.startswith(sent_cmd.split(";")[0]):
            continue  # 回显与空行
        if "__CC_UPGRADE_DONE__" in line:
            continue
        out.append(line[:200])
    return out


def term_is_success(text: str) -> bool:
    """marker 帧带退出码(echo __CC_UPGRADE_DONE__$?):0 才算成。"""
    import re as _re

    m = _re.search(r"__CC_UPGRADE_DONE__(\d+)", text)
    return m is not None and m.group(1) == "0"  # 本地 FS 操作秒级;目录是增强,超时即放弃
_service_log = logging.getLogger(__name__)
REVOKE_TIMEOUT_SECONDS: Final = 10.0
CLOSE_REVOKED: Final = 1008


class AssessFailed(OpenWorkdError):
    """节点返回了无法解析的评估结果。"""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class OpenWorkdService:
    def __init__(
        self,
        store: OpenWorkdStore,
        registry: ConnectionRegistry | None = None,
        *,
        stale_after_sec: int = STALE_AFTER_SECONDS,
        session_config: SessionConfig | None = None,
        clock: Callable[[], datetime] = now_utc,
        assess_timeout: float = ASSESS_TIMEOUT_SECONDS,
        allow_doctor_fake: bool = False,
        server_name: str | None = None,
        tunnel: TunnelService | None = None,
        pack_dirs: Callable[[], Mapping[str, Path]] | None = None,
    ) -> None:
        self._store = store
        # 内置「服务器」机器的展示名:取主机名;测试可注入
        self.server_name = server_name or socket.gethostname()
        self.registry = registry or ConnectionRegistry()
        self._stale_after = timedelta(seconds=stale_after_sec)
        self._clock = clock
        self._assess_timeout = assess_timeout
        self._allow_doctor_fake = allow_doctor_fake
        # 服务级而非连接级:重连后的新连接要从这里续上连续前缀与重放起点
        self.stream_cursors = StreamCursorBook()
        # 远端执行的入站分发:会话层收帧,RemoteExec 的进程/终端对象在这里登记等待
        self.exec_hub = ExecHub()
        self._sessions = NodeSessionHandler(
            store,
            self.registry,
            session_config,
            clock,
            allow_doctor_fake=allow_doctor_fake,
            cursors=self.stream_cursors,
            tunnel=tunnel,
            packs=(
                PackSyncService(pack_dirs, self.registry.request)
                if pack_dirs is not None
                else None
            ),
            hub=self.exec_hub,
        )
        self.remote = RemoteExec(self.registry, self.exec_hub, store)
        # CC 升级防重入(节点 id 集合,纯内存)
        self._claude_upgrading: set[int] = set()

    def issue_enroll_token(self, name: str) -> EnrollTokenResponse:
        """明文只在返回值里出现一次,库内只存 sha256。"""
        token = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
        now = self._clock()
        expires_at = now + timedelta(seconds=ENROLL_TOKEN_TTL_SECONDS)
        self._store.add_enroll_token(hash_token(token), name, expires_at, now)
        logger.info("open-workd enroll token issued: name=%s", name)
        return EnrollTokenResponse(token=token, expires_at=expires_at)

    def enroll(self, request: EnrollRequest) -> EnrollResponse:
        now = self._clock()
        token_hash = hash_token(request.token)
        # 先验令牌:无有效令牌的调用方拿不到评估/名称冲突等任何内部信息
        if not self._store.enroll_token_usable(token_hash, now):
            raise TokenInvalid("enroll token missing, used or expired")
        if not self._allow_doctor_fake and has_doctor_fake_item(request.assessment.items):
            raise DoctorFakeRejected("test-only doctor_fake assessment not allowed")
        verdict = compute_verdict(request.assessment.items)
        if verdict is Verdict.blocked:
            raise AssessmentBlocked("takeover assessment blocked")
        decode_public_key(request.public_key)
        node_id = self._store.enroll_node(
            token_hash,
            request.name,
            request.public_key,
            verdict.value,
            assessment_items_json(request.assessment.items),
            request.assessment.checked_at,
            now,
            (request.label or Label.remote).value,
        )
        logger.info("open-workd node enrolled: node_id=%s name=%s", node_id, request.name)
        return EnrollResponse(node_id=node_id, ws_path="/api/open-workd/ws")

    def list_nodes(self) -> list[tuple[NodeSummary, str, bool]]:
        """(摘要, 展示 state, online)。

        在线 = 有活动连接且距上次心跳不超过阈值;否则未吊销节点展示为 stale,
        吊销节点展示为 disabled。
        """
        now = self._clock()
        return [self._view(summary, now) for summary in self._store.list_nodes()]

    def get_node_view(self, node_id: int) -> tuple[NodeSummary, str, bool]:
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        return self._view(NodeSummary(node, self._store.latest_verdict(node_id)), self._clock())

    def _view(self, summary: NodeSummary, now: datetime) -> tuple[NodeSummary, str, bool]:
        node = summary.node
        beat = node.last_heartbeat_at
        online = (
            node.revoked_at is None
            and self.registry.is_online(node.id)
            and beat is not None
            and now - beat <= self._stale_after
        )
        if node.revoked_at is not None:
            state = NodeState.disabled.value
        else:
            state = node.state if online else NodeState.stale.value
        return summary, state, online

    def machine_terminal_cwd(self, node_id: int) -> str:
        """机器级终端的起始目录:该机器第一个工作目录。

        节点只允许在 work_dirs 之内开 PTY,所以起点必须落在白名单里。
        不存在 -> NodeNotFound;不在线(含吊销)-> MachineUnavailable;
        还没上报白名单 -> WorkDirsUnavailable。"""
        summary, state, online = self.get_node_view(node_id)
        if not online:
            raise MachineUnavailable(summary.node.name, state, "机器当前不在线,无法打开终端")
        work_dirs = summary.node.work_dirs
        if not work_dirs:
            raise WorkDirsUnavailable(f"node {node_id} has not reported work_dirs")
        return work_dirs[0]

    def latest_assessment(self, node_id: int) -> AssessmentRecord | None:
        return self._store.latest_assessment(node_id)

    # --- 机器标签 ---

    def _machine_node(self, machine_id: str) -> NodeRecord | None:
        """"server" -> None(虚拟机器);节点编号 -> 记录;其余一律 NodeNotFound。"""
        if machine_id == SERVER_MACHINE_ID:
            return None
        if not machine_id.isdigit():
            raise NodeNotFound(f"machine {machine_id} not found")
        node = self._store.get_node(int(machine_id))
        if node is None:
            raise NodeNotFound(f"machine {machine_id} not found")
        return node

    def node_system_tags(self, node: NodeRecord) -> tuple[str, ...]:
        record = self._store.latest_assessment(node.id)
        items = json.loads(record.items_json) if record is not None else None
        return system_tags(node.os, node.arch, items)

    def system_tags_of(self, machine_id: str) -> tuple[str, ...]:
        node = self._machine_node(machine_id)
        if node is None:
            return server_system_tags(platform.system(), platform.machine())
        return self.node_system_tags(node)

    def user_tags_of(self, machine_id: str) -> tuple[str, ...]:
        return self._store.machine_tags(machine_id)

    def all_user_tags(self) -> dict[str, tuple[str, ...]]:
        return self._store.all_machine_tags()

    def set_machine_tags(self, machine_id: str, tags: Iterable[str]) -> tuple[str, ...]:
        """整体替换用户标签。吊销的机器只读;与系统标签重名拒绝(同名两份没有意义)。"""
        node = self._machine_node(machine_id)
        if node is not None and node.revoked_at is not None:
            raise NodeRevoked(f"machine {machine_id} is revoked")
        normalized = normalize_user_tags(tags)
        clash = sorted(set(normalized) & set(self.system_tags_of(machine_id)))
        if clash:
            raise InvalidTags(f"tag(s) already provided by the system: {', '.join(clash)}")
        self._store.replace_machine_tags(machine_id, normalized)
        return normalized

    def transfer_tags(self, old_node_id: int, new_node_id: int) -> None:
        """吊销并重装会换节点编号;标签按编号存,不迁就会丢。"""
        self._store.move_machine_tags(str(old_node_id), str(new_node_id))

    def has_node_named(self, name: str) -> bool:
        """名称是否被「未吊销」的节点占用。

        吊销节点的名称要等同名新节点注册时才会被改写(含 #revoked-),在那之前它仍叫原名,
        所以必须显式排除已吊销的,否则吊销之后同名重新接入会被误判成重名。"""
        return any(
            summary.node.name == name and summary.node.revoked_at is None
            for summary in self._store.list_nodes()
        )

    def can_resume(self, name: str, host: str, port: int, user: str) -> bool:
        """同名节点能否「续装」:它离线,且正是这个 SSH 目标一键接入时注册的。

        注册成功但托管/上线失败的机器,用户点「重新检查并接入」时同名节点已经存在;
        不放行就会 409 把人堵死。手动接入的节点没有 ssh_target,不在此列。"""
        for summary in self._store.list_nodes():
            node = summary.node
            if node.name != name or node.revoked_at is not None:
                continue
            target = node.ssh_target
            matches = target is not None and (target.host, target.port, target.user) == (
                host, port, user,
            )
            return matches and not self.node_online(node.id)
        return False

    def can_replace(self, name: str, host: str, port: int, user: str) -> bool:
        """「吊销并重装」能否替换这个同名节点:它必须是这个 SSH 目标一键接入时注册的。

        不看在线与否(在线的正在跑旧身份,正是要被替换的)。持有这台机器的 SSH 凭据,
        才有资格吊销它上面的节点,不能借重装去吊销别的机器的同名节点。"""
        for summary in self._store.list_nodes():
            node = summary.node
            if node.name == name and node.revoked_at is None:
                target = node.ssh_target
                return target is not None and (target.host, target.port, target.user) == (
                    host, port, user,
                )
        return False

    async def revoke_for_reinstall(self, name: str) -> None:
        """按名称吊销未吊销的节点;不存在或已吊销都视为成功(幂等,便于失败后重试)。"""
        for summary in self._store.list_nodes():
            if summary.node.name == name and summary.node.revoked_at is None:
                await self.revoke_node(summary.node.id)
                return

    def revoked_node_ids_at(self, host: str, port: int, user: str) -> list[int]:
        """同一 SSH 目标上已吊销的旧节点 id:重装成功后据此把项目迁到新节点。

        按 SSH 目标而不是任务内存里的 id 找:吊销之后安装失败、用户再点一次时
        任务已不是同一个,旧 id 只能从库里按目标反查。"""
        return [
            summary.node.id
            for summary in self._store.list_nodes()
            if summary.node.revoked_at is not None
            and summary.node.ssh_target is not None
            and (summary.node.ssh_target.host, summary.node.ssh_target.port,
                 summary.node.ssh_target.user) == (host, port, user)
        ]

    def record_ssh_target(self, node_id: int, target: SshTargetInfo) -> None:
        self._store.save_ssh_target(node_id, target)

    def node_online(self, node_id: int) -> bool:
        try:
            return self.get_node_view(node_id)[2]
        except NodeNotFound:
            return False

    def machine_refs(self, node_ids: Iterable[int | None]) -> dict[int | None, MachineRef]:
        """批量版 machine_ref:项目列表一次读全部节点,避免每个项目各查一次库。"""
        wanted = set(node_ids)
        now = self._clock()
        views = {
            summary.node.id: self._view(summary, now)
            for summary in self._store.list_nodes()
            if summary.node.id in wanted
        }
        return {
            node_id: (
                self._server_ref()
                if node_id is None
                else self._ref_of(node_id, views.get(node_id))
            )
            for node_id in wanted
        }

    def machine_ref(self, node_id: int | None) -> MachineRef:
        """项目归属机器的展示快照;node_id 为空 = 服务器。"""
        if node_id is None:
            return self._server_ref()
        try:
            view = self.get_node_view(node_id)
        except NodeNotFound:
            view = None
        return self._ref_of(node_id, view)

    def machine_state(self, node_id: int) -> tuple[MachineRef, str]:
        """(展示快照, 展示态):执行入口的可用性闸门用,409 详情要带机器名与状态。"""
        try:
            view = self.get_node_view(node_id)
        except NodeNotFound:
            return self._ref_of(node_id, None), NodeState.disabled.value
        return self._ref_of(node_id, view, self.claude_ready(node_id)), view[1]

    def claude_ready(self, node_id: int) -> bool | None:
        """最近一次体检的 claude 项:False = 节点没装 Claude Code(对话必炸
        spawn ENOENT)。无体检或老节点体检里没该项返回 None,不参与判定。"""
        item = self._claude_assessment_item(node_id)
        return None if item is None else bool(item.get("ok"))

    def claude_version(self, node_id: int) -> str | None:
        """节点 Claude Code 版本(体检 claude 项 detail 形如 "claude 2.1.341")。"""
        item = self._claude_assessment_item(node_id)
        if item is None:
            return None
        m = _CLAUDE_VERSION_RE.search(str(item.get("detail", "")))
        return m.group(1) if m else None

    def _claude_assessment_item(self, node_id: int) -> dict | None:
        record = self._store.latest_assessment(node_id)
        if record is None:
            return None
        items = json.loads(record.items_json)
        return next((i for i in items if i.get("id") == "claude"), None)

    async def upgrade_claude_stream(self, node_id: int):
        """远端升级节点的 Claude Code,进度流式 yield(2026-12-12 体验优化:
        用户实报黑盒等待无进度)。

        事件形态(ndjson,一行一事件):
          {"type":"start","before":...}          开始(升级前版本)
          {"type":"log","line":"..."}            节点实时输出(已剥 ANSI/回显)
          {"type":"done","before":..,"after":..} 完成(回读新版本)
          {"type":"error","message":"..."}       失败(含日志尾部)
        """
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        if node.revoked_at is not None:
            raise NodeRevoked(f"node {node_id} is revoked")
        if not self.registry.is_online(node_id):
            raise NodeOffline(f"node {node_id} is offline")
        if node_id in self._claude_upgrading:
            raise UpgradeInProgress(f"node {node_id} upgrade already running")
        before = self.claude_version(node_id)
        self._claude_upgrading.add(node_id)
        marker = "__CC_UPGRADE_DONE__"
        cmd = (
            "npm install -g @anthropic-ai/claude-code@latest --no-fund --no-audit "
            "--loglevel=error 2>&1 | tail -2; "
            f"claude --version 2>&1 | head -1; echo {marker}$?"
        )
        q = None
        term = None
        log: list[str] = []
        try:
            yield {"type": "start", "before": before}
            term = self.remote.terminal(node_id, node.work_dirs[0] if node.work_dirs else "/")
            await term.start()
            q = term.subscribe()
            term.write(cmd + "\n")
            deadline = asyncio.get_running_loop().time() + CC_UPGRADE_TIMEOUT_SECONDS
            done_at = None
            while asyncio.get_running_loop().time() < deadline:
                try:
                    chunk = await asyncio.wait_for(q.get(), timeout=1.0)
                except TimeoutError:
                    if not term.is_alive():
                        break
                    continue
                if not chunk:  # PTY 流终止
                    break
                log.append(chunk)
                for line in _clean_pty_lines(chunk, cmd):
                    yield {"type": "log", "line": line}
                if marker in chunk:
                    done_at = chunk
                    break
            await asyncio.sleep(0.5)  # 收尾帧(版本行常与 marker 同帧或紧随)
            while not q.empty():
                chunk = q.get_nowait()
                if chunk:
                    log.append(chunk)
                    for line in _clean_pty_lines(chunk, cmd):
                        yield {"type": "log", "line": line}
                    if done_at is None and marker in chunk:
                        done_at = chunk
        except Exception as exc:
            yield {"type": "error", "message": f"升级失败:{exc}"}
            return
        finally:
            if term is not None:
                if q is not None:
                    term.unsubscribe(q)
                with contextlib.suppress(Exception):
                    await term.terminate()
            self._claude_upgrading.discard(node_id)
        text = "".join(log)
        if done_at is None and not term_is_success(text):
            yield {"type": "error", "message": (
                f"升级未在 {int(CC_UPGRADE_TIMEOUT_SECONDS)}s 内完成;"
                f"节点日志尾部:{_strip_ansi(text[-300:])!r}")}
            return
        tail = text.split(marker)[0][-200:] if marker in text else text[-200:]
        m = _CLAUDE_VERSION_RE.search(tail)
        after = m.group(1) if m else None
        yield {"type": "done", "before": before, "after": after}

    async def upgrade_claude(self, node_id: int) -> dict:
        """非流式版(兼容入口):收集流式事件,返回终态摘要。"""
        result: dict = {"ok": False}
        async for event in self.upgrade_claude_stream(node_id):
            if event["type"] in ("done", "error"):
                result = {**event, "ok": event["type"] == "done",
                          "log_tail": event.get("message", "")[-400:]}
        return result

    def ensure_usable(self, node_id: int, *, write: bool) -> None:
        """远端执行入口的可用性闸门(17.3):可用放行;只读机器仅放行在线时的读操作。

        不可用抛 MachineUnavailable(机器名 + 展示态 + 原因),接口层转 409。
        """
        ref, state = self.machine_state(node_id)
        if ref.availability == AvailabilityStatus.available.value and ref.online:
            return
        readable = ref.availability == AvailabilityStatus.readonly.value and ref.online
        if readable and not write:
            return
        message = ref.reason or REASON_OFFLINE
        if ref.availability == AvailabilityStatus.available.value:
            message = REASON_OFFLINE  # 状态可用但连接不在:按离线说明
        raise MachineUnavailable(ref.name, state, message)

    def _server_ref(self) -> MachineRef:
        availability = server_availability()
        return MachineRef(
            id=SERVER_MACHINE_ID,
            kind=MachineKind.server.value,
            name=self.server_name,
            online=True,
            availability=availability.status.value,
            reason=availability.reason,
        )

    @staticmethod
    def _ref_of(
        node_id: int,
        view: tuple[NodeSummary, str, bool] | None,
        claude_ok: bool | None = None,
    ) -> MachineRef:
        if view is None:
            # 悬空引用:按"无归属"处理,让前端引导重新指定机器
            return MachineRef(
                id=str(node_id),
                kind=MachineKind.remote.value,
                name=f"node-{node_id}",
                online=False,
                availability=AvailabilityStatus.unassigned.value,
                reason=REASON_REVOKED,
            )
        summary, state, online = view
        node = summary.node
        availability = machine_availability(
            state, summary.latest_verdict, node.revoked_at is not None, claude_ok=claude_ok
        )
        return MachineRef(
            id=str(node.id),
            kind=kind_of_label(node.label).value,
            name=node.name,
            online=online,
            availability=availability.status.value,
            reason=availability.reason,
            model_source=node.model_source,
        )

    def resolve_project_cwd(self, node_id: int, cwd: str | None, slug: str) -> str:
        """路径自动拼(2026-12-11 用户点单:让用户少填一个字段)。

        - cwd 为空 → <第一个 work_dir>/<slug>,英文 slug 直接做目录名
        - cwd 是相对路径(不以 / 开头,如 "my-shop")→ <第一个 work_dir>/<所填>
        - cwd 是绝对路径 → 原样返回(仍走 validate 的白名单校验)

        拼出来的路径天然落在白名单内,围栏对用户「隐身」而非拆除:
        节点侧 path-guard 是 fs.remove 连根拔的安全边界,保留不动。
        """
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        if node.revoked_at is not None:
            raise NodeRevoked(f"node {node_id} is revoked")
        if not node.work_dirs:
            raise WorkDirsUnavailable(
                f"node {node.name} has not reported any work_dirs; configure them on the node first"
            )
        raw = (cwd or "").strip()
        if not raw:
            raw = slug
        if not raw.startswith("/"):
            raw = f"{node.work_dirs[0].rstrip('/')}/{raw}"
        return raw

    def validate_project_placement(self, node_id: int, cwd: str) -> str:
        """远端项目建立前的闸门:节点存在且未吊销,cwd 在节点上报的工作目录白名单内。

        白名单取 hello 时落库的值,节点离线也能校验;从未上报则拒绝并提示先在节点配置。
        返回规范化后的 cwd:调用方落库这个值,而不是用户输入的原文。
        """
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        if node.revoked_at is not None:
            raise NodeRevoked(f"node {node_id} is revoked")
        if not node.work_dirs:
            raise WorkDirsUnavailable(
                f"node {node.name} has not reported any work_dirs; configure them on the node first"
            )
        if not cwd_within_work_dirs(cwd, node.work_dirs):
            raise CwdNotAllowed(f"cwd is outside the work_dirs of node {node.name}")
        return normalize_node_path(cwd)

    async def ensure_project_dir(self, node_id: int, cwd: str, name: str = "") -> str:
        """远端项目落位:白名单校验(硬闸)+ 在线时自动建目录并播种模板(尽力而为)。

        2026-12-11 用户实报:创建时不建目录,首次启动 CC 才炸
        「-32602 cwd is not a directory」。创建即通过 fs.mkdir 递归建
        目录(节点侧幂等)。随后播种与本地项目同款的三流目录和 AGENTS.md
        (模板单源 project_layout;hooks 符号链接是控制面本机路径,不播)。
        目录与模板是增强不是前提:机器离线跳过(既有「离线也能创建」语义保留),
        RPC 超时/失败只告警不拦——白名单校验才是硬闸。返回规范化 cwd 供落库。
        """
        normalized = self.validate_project_placement(node_id, cwd)
        if not self.registry.is_online(node_id):
            return normalized
        try:
            await self.registry.request(
                node_id, METHOD_FS_MKDIR, {"path": normalized}, MKDIR_TIMEOUT_SECONDS
            )
        except Exception:
            _service_log.warning(
                "ensure_project_dir: fs.mkdir failed on node %s for %s; "
                "project creation continues, dir must exist before first use",
                node_id, normalized, exc_info=True)
            return normalized
        await self._seed_remote_layout(node_id, normalized, name)
        return normalized

    async def _seed_remote_layout(
        self, node_id: int, root: str, name: str, *,
        overwrite: bool = False, template_id: str = "default",
    ) -> None:
        """三流目录 + AGENTS.md;逐项尽力而为,AGENTS.md 已存在(EEXIST)属正常幂等。

        overwrite=True 是刷新语义(2026-12-11 模板文件化配套):AGENTS.md
        强制对齐当前模板——调用方须先取得用户确认,CC/用户改过的正文会丢。
        """
        path_mod: Any = ntpath if _WINDOWS_DRIVE_PATH.match(root) else posixpath
        for sub in LAYOUT_DIRS:
            target = path_mod.join(root, sub)
            try:
                await self.registry.request(
                    node_id, METHOD_FS_MKDIR, {"path": target}, MKDIR_TIMEOUT_SECONDS)
            except Exception:
                _service_log.warning(
                    "seed layout: mkdir %s failed on node %s", target, node_id, exc_info=True)
        body = render_agents_md(name, path_mod.basename(root), template_id).encode("utf-8")
        mode = FS_WRITE_OVERWRITE if overwrite else FS_WRITE_CREATE
        try:
            await self.registry.request(
                node_id, METHOD_FS_WRITE,
                {"path": path_mod.join(root, AGENTS_FILE),
                 "data_base64": base64.b64encode(body).decode("ascii"),
                 "mode": mode},
                MKDIR_TIMEOUT_SECONDS)
        except Exception:
            if overwrite:
                raise  # 刷新是用户显式动作:失败要报,不能静默
            _service_log.info(
                "seed layout: AGENTS.md not written on node %s (exists or failed)",
                node_id, exc_info=True)

    async def reseed_project_layout(
        self, node_id: int, cwd: str, name: str, template_id: str = "default"
    ) -> str:
        """刷新远端项目的模板:三流目录补齐 + AGENTS.md 覆盖重推当前模板。

        与创建时播种的差异——失败必须报(用户显式动作),机器离线抛
        NodeOffline;路径仍走白名单硬闸。返回规范化 cwd。"""
        normalized = self.validate_project_placement(node_id, cwd)
        if not self.registry.is_online(node_id):
            raise NodeOffline(f"node {node_id} is offline")
        await self._seed_remote_layout(
            node_id, normalized, name, overwrite=True, template_id=template_id)
        return normalized

    async def update_node(
        self,
        node_id: int,
        *,
        name: str | None = None,
        label: str | None = None,
        model_source: str | None = None,
    ) -> None:
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        if node.revoked_at is not None:
            raise NodeRevoked(f"node {node_id} is revoked")
        # 先下发再落库:节点拒绝或超时则库内保持旧值,不出现"库已改、节点没改"
        if (
            model_source is not None
            and model_source != node.model_source
            and self.registry.is_online(node_id)
        ):
            await self.registry.request(
                node_id,
                METHOD_GOV_CONFIGURE,
                {"model_source": model_source},
                CONFIGURE_TIMEOUT_SECONDS,
            )
        self._store.update_node_settings(
            node_id, name=name, label=label, model_source=model_source
        )
        logger.info("open-workd node updated: node_id=%s", node_id)

    async def revoke_node(self, node_id: int) -> None:
        """在线先通知节点自毁凭据;无论回执如何都落库吊销(控制面的决定不依赖节点配合)。"""
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        if node.revoked_at is not None:
            return
        if self.registry.is_online(node_id):
            try:
                await self.registry.request(
                    node_id, METHOD_GOV_REVOKE, {}, REVOKE_TIMEOUT_SECONDS
                )
            except (NodeOffline, RpcTimeout, RpcRemoteError) as exc:
                logger.warning(
                    "open-workd revoke not acknowledged: node_id=%s reason=%s",
                    node_id,
                    type(exc).__name__,
                )
        self._store.mark_revoked(node_id, self._clock())
        self.exec_hub.fail_node(node_id)  # 吊销:在等的远端会话/终端立即收尾
        link = self.registry.get(node_id)
        if link is not None:
            # 已吊销的节点不应继续占着连接;重连会在握手被拒
            try:
                await link.close(CLOSE_REVOKED)
            except ConnectionClosed:
                logger.debug("open-workd node %s connection already closed", node_id)
        logger.info("open-workd node revoked: node_id=%s", node_id)

    async def assess_node(self, node_id: int) -> NodeAssessResult:
        if self._store.get_node(node_id) is None:
            raise NodeNotFound(f"node {node_id} not found")
        if not self.registry.is_online(node_id):
            raise NodeOffline(f"node {node_id} is offline")
        raw: Any = await self.registry.request(
            node_id, METHOD_NODE_ASSESS, {}, self._assess_timeout
        )
        try:
            result = NodeAssessResult.model_validate(raw)
        except ValidationError as exc:
            raise AssessFailed(
                f"node {node_id} returned invalid assessment: {exc.error_count()} error(s)"
            ) from exc
        verdict = compute_verdict(result.items)
        self._store.save_assessment(
            node_id, result.checked_at, verdict.value, assessment_items_json(result.items)
        )
        # 重新读取:评估期间心跳可能已改过状态,以落库时的当前值为推导起点
        node = self._store.get_node(node_id)
        if node is not None:
            self._store.set_state(node_id, state_after_assessment(node.state, verdict))
        return result.model_copy(update={"verdict": verdict})

    async def remove_project_dir(self, node_id: int, cwd: str) -> None:
        """删除远端项目时连根清理节点上的工作目录(霸道设计,2026-12-11)。

        硬要求:节点在线;fs.remove recursive 删除(节点侧护栏仍在——
        白名单内、拒绝删白名单根本身)。失败抛出,调用方整体拒绝删除。
        """
        if not cwd:
            return
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        if not self.registry.is_online(node_id):
            raise NodeOffline(
                f"机器 {node.name} 当前离线")
        await self.registry.request(
            node_id, METHOD_FS_REMOVE, {"path": cwd, "recursive": True},
            MKDIR_TIMEOUT_SECONDS * 4,
        )

    async def serve_connection(self, conn: NodeConnection) -> None:
        await self._sessions.serve(conn)


__all__ = ["AssessFailed", "OpenWorkdService", "RpcRemoteError", "hash_token"]
