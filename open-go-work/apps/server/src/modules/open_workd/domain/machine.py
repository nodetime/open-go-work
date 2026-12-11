"""机器模型与项目可用性规则(纯 Python)。

「机器」是用户视角的概念:服务器(控制面内置,恒可用)+ 已纳管的节点(本机 / 远端)。
规则出处:设计文档 17.3「机器状态对项目的影响」。
"""
from __future__ import annotations

import ntpath
import posixpath
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final

from modules.open_workd.domain.protocol_gen import Label, NodeState, Verdict

# 服务器条目在机器列表里的固定 id(节点 id 是整数,不会冲突)
SERVER_MACHINE_ID: Final = "server"

_WINDOWS_DRIVE_PATH: Final = re.compile(r"^[A-Za-z]:[\\/]")


# 内存压力阈值(已用占比):与其让用户盯数字,不如直接分级。
# 85% 起 CC 并发会明显变慢,95% 起有被 OOM killer 带走的风险。
MEMORY_WARN_RATIO: Final = 0.85
MEMORY_CRITICAL_RATIO: Final = 0.95


class MemoryLevel(StrEnum):
    ok = "ok"
    warn = "warn"
    critical = "critical"


@dataclass(frozen=True)
class NodeMemory:
    """节点最近一次心跳上报的内存快照(字节);只存活于连接期,不落库。"""

    total_bytes: int
    available_bytes: int
    process_rss_bytes: int


def _used_ratio(memory: NodeMemory) -> float:
    if memory.total_bytes <= 0:
        return 0.0
    return 1 - min(memory.available_bytes, memory.total_bytes) / memory.total_bytes


def used_percent(memory: NodeMemory) -> int:
    return round(_used_ratio(memory) * 100)


def memory_level(memory: NodeMemory) -> MemoryLevel:
    ratio = _used_ratio(memory)
    if ratio >= MEMORY_CRITICAL_RATIO:
        return MemoryLevel.critical
    if ratio >= MEMORY_WARN_RATIO:
        return MemoryLevel.warn
    return MemoryLevel.ok


class MachineKind(StrEnum):
    server = "server"
    local = "local"
    remote = "remote"


class AvailabilityStatus(StrEnum):
    available = "available"
    readonly = "readonly"
    unassigned = "unassigned"


@dataclass(frozen=True)
class Availability:
    """reason 为空表示无需提示;available 带 reason 时是黄色提示(degraded)。"""

    status: AvailabilityStatus
    reason: str = ""


@dataclass(frozen=True)
class MachineRef:
    """项目归属机器的展示快照:项目列表/详情附带,前端据 availability 禁用操作。"""

    id: str
    kind: str
    name: str
    online: bool
    availability: str
    reason: str
    # 节点的模型来源(gateway/subscription);服务器为 None。前端据此决定会话模型菜单的选项空间
    model_source: str | None = None


AVAILABLE: Final = Availability(AvailabilityStatus.available)

REASON_REVOKED: Final = "机器已吊销,请为项目重新指定机器"
REASON_OFFLINE: Final = "机器离线,项目只读"
REASON_PENDING: Final = "机器尚未完成接入,项目只读"
REASON_ASSESSMENT_BLOCKED: Final = "机器接管评估未通过,项目只读;请按评估项修复后复检"
REASON_CLAUDE_MISSING: Final = (
    "机器未安装 Claude Code,项目只读;npm install -g @anthropic-ai/claude-code 后复检"
)
REASON_DEGRADED: Final = "机器状态降级,项目可用但请留意"

_OFFLINE_STATES = frozenset({NodeState.stale.value, NodeState.disabled.value})


def kind_of_label(label: str) -> MachineKind:
    return MachineKind.local if label == Label.local.value else MachineKind.remote


def machine_availability(
    state: str, verdict: str | None, revoked: bool, *, claude_ok: bool | None = None
) -> Availability:
    """state 取展示态(离线节点已是 stale)。判定顺序即严重度:
    吊销 > 离线 > 评估未过 > 缺 claude > 降级。

    claude_ok 取最近一次体检的 claude 项(2026-12-11:节点没装 Claude Code
    时对话必炸 spawn ENOENT,把人话报错前置到选机器/发消息那一刻)。
    None = 无体检或老节点体检里没这项,不拦——体检项本身是 soft,
    接入不断,只挡用。
    """
    if revoked:
        return Availability(AvailabilityStatus.unassigned, REASON_REVOKED)
    if state in _OFFLINE_STATES:
        return Availability(AvailabilityStatus.readonly, REASON_OFFLINE)
    if state == NodeState.pending.value:
        return Availability(AvailabilityStatus.readonly, REASON_PENDING)
    if state == NodeState.waiting.value or verdict == Verdict.blocked.value:
        return Availability(AvailabilityStatus.readonly, REASON_ASSESSMENT_BLOCKED)
    if claude_ok is False:
        return Availability(AvailabilityStatus.readonly, REASON_CLAUDE_MISSING)
    if state == NodeState.degraded.value:
        return Availability(AvailabilityStatus.available, REASON_DEGRADED)
    return AVAILABLE


def server_availability() -> Availability:
    return AVAILABLE


def cwd_within_work_dirs(cwd: str, work_dirs: Sequence[str]) -> bool:
    """cwd 须是节点上的绝对路径,且落在某个白名单目录内(含白名单目录本身)。

    按路径形态选 Windows / POSIX 语义;先 normpath 消去 `..`,防止用 `/ok/../etc` 越界。
    """
    return any(_is_within(cwd, root) for root in work_dirs)


def normalize_node_path(path: str) -> str:
    """节点路径规范化(消去 `..` 与重复分隔符,不解析符号链接:那只有节点能做)。

    落库前统一形态,后续前缀比较与下发节点的都是同一个值;非绝对路径原样返回。
    """
    if _WINDOWS_DRIVE_PATH.match(path):
        return ntpath.normpath(path)
    if path.startswith("/"):
        return posixpath.normpath(path)
    return path


def _is_within(cwd: str, root: str) -> bool:
    path_mod: Any
    if _WINDOWS_DRIVE_PATH.match(cwd) and _WINDOWS_DRIVE_PATH.match(root):
        path_mod = ntpath
    elif cwd.startswith("/") and root.startswith("/"):
        path_mod = posixpath
    else:
        return False
    normalized_cwd: str = path_mod.normcase(path_mod.normpath(cwd))
    normalized_root: str = path_mod.normcase(path_mod.normpath(root))
    if normalized_cwd == normalized_root:
        return True
    separator: str = path_mod.sep
    prefix = normalized_root if normalized_root.endswith(separator) else normalized_root + separator
    return normalized_cwd.startswith(prefix)
