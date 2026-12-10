"""open-workd 节点领域对象与错误族(纯 Python,无框架依赖)。"""
from __future__ import annotations

import base64
import binascii
import json
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from modules.open_workd.domain.protocol import DOCTOR_FAKE_ITEM_ID
from modules.open_workd.domain.protocol_gen import Item, Item1, Level, NodeState, Verdict

ED25519_PUBLIC_KEY_BYTES = 32

# 节点心跳可自报的状态;stale/disabled/pending 等由控制面推导,节点不得自报
NODE_REPORTABLE_STATES = frozenset(
    {NodeState.running.value, NodeState.waiting.value, NodeState.degraded.value}
)


@dataclass(frozen=True)
class SshTargetInfo:
    """一键接入时用过的 SSH 连接信息。不含密码与私钥内容:私钥只记路径,方便下次重试。"""

    host: str
    port: int
    user: str
    auth: str  # "password" | "key"
    key_path: str | None = None


@dataclass(frozen=True)
class NodeRecord:
    id: int
    name: str
    public_key: str
    state: str
    open_workd_version: str | None
    os: str | None
    arch: str | None
    node_runtime: str | None
    last_heartbeat_at: datetime | None
    created_at: datetime
    revoked_at: datetime | None
    label: str = "remote"
    model_source: str = "gateway"
    # 节点最近一次 node.hello 上报的工作目录白名单;None = 从未上报(旧节点)
    work_dirs: tuple[str, ...] | None = None
    # 经一键接入创建的节点才有;手动接入为 None
    ssh_target: SshTargetInfo | None = None


@dataclass(frozen=True)
class NodeSummary:
    """节点列表行:持久化事实 + 最近一次评估结论。"""

    node: NodeRecord
    latest_verdict: str | None


@dataclass(frozen=True)
class AssessmentRecord:
    """一次已落库的接管评估(items_json 是 assessment_items_json 的产物)。"""

    checked_at: datetime
    verdict: str
    items_json: str


class OpenWorkdError(Exception):
    """open-workd 域业务错误基类。"""


class TokenInvalid(OpenWorkdError):
    """启动令牌不存在、已使用或已过期(对外不区分,避免探测令牌状态)。"""


class NodeNameTaken(OpenWorkdError):
    """名称已被未吊销节点占用。"""


class AssessmentBlocked(OpenWorkdError):
    """接管评估未通过(存在失败的 hard 项)。"""


class DoctorFakeRejected(AssessmentBlocked):
    """带仅测试用 doctor_fake 标记的评估,在未开启 open_workd_allow_doctor_fake 时被拒。"""


class InvalidPublicKey(OpenWorkdError):
    """公钥不是 32 字节 ed25519 原始公钥的 base64。"""


class NodeNotFound(OpenWorkdError):
    pass


class NodeRevoked(OpenWorkdError):
    """节点已吊销,不可再修改或绑定项目。"""


class WorkDirsUnavailable(OpenWorkdError):
    """节点从未上报工作目录白名单,无法校验项目 cwd。"""


class CwdNotAllowed(OpenWorkdError):
    """项目 cwd 不在节点工作目录白名单内。"""


class NodeOffline(OpenWorkdError):
    """节点当前无活动连接。"""


class RpcTimeout(OpenWorkdError):
    """向节点发出的请求在期限内没有收到响应。"""


class RemoteLaunchError(OSError):
    """远端起进程失败(节点离线/超时/拒绝):OSError 族,与本地 spawn 失败同一处理路径。"""


class RpcRemoteError(OpenWorkdError):
    """节点以 JSON-RPC error 响应了请求。"""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(f"node returned error {code}: {message}")
        self.code = code
        self.message = message


def compute_verdict(items: Iterable[Item | Item1]) -> Verdict:
    """控制面不信任节点自报的 verdict,统一按 items 重算:
    hard 失败 => blocked;仅 soft 失败 => conditional;否则 ready。"""
    failed = [item.level for item in items if not item.ok]
    if Level.hard in failed:
        return Verdict.blocked
    if failed:
        return Verdict.conditional
    return Verdict.ready


def state_after_assessment(current: str, verdict: Verdict) -> str:
    """评估结论决定能否接活:blocked => waiting;通过的评估把 waiting 放回 running,
    其余节点自报状态(如 degraded)保留,由下一次心跳继续更新。"""
    if verdict is Verdict.blocked:
        return NodeState.waiting.value
    if current == NodeState.waiting.value:
        return NodeState.running.value
    return current


def cap_reported_state(reported: str, latest_verdict: str | None) -> str:
    """心跳自报状态不得越过最近评估允许的上限:最近评估 blocked 时一律保持 waiting。"""
    if latest_verdict == Verdict.blocked.value:
        return NodeState.waiting.value
    return reported


def has_doctor_fake_item(items: Iterable[Item | Item1]) -> bool:
    return any(item.id == DOCTOR_FAKE_ITEM_ID for item in items)


def decode_public_key(encoded: str) -> bytes:
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidPublicKey("public_key is not valid base64") from exc
    if len(raw) != ED25519_PUBLIC_KEY_BYTES:
        raise InvalidPublicKey(f"public_key must decode to {ED25519_PUBLIC_KEY_BYTES} bytes")
    return raw


def assessment_items_json(items: Iterable[Item | Item1]) -> str:
    """评估明细落库形态:items 数组的 JSON(verdict/时间有独立列)。"""
    return json.dumps(
        [item.model_dump(mode="json", exclude_none=True) for item in items], ensure_ascii=False
    )
