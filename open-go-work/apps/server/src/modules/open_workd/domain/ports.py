"""open-workd 域端口:传输连接与仓储的抽象(infrastructure/api 实现)。"""
from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import datetime
from typing import Protocol

from modules.open_workd.domain.node import (
    AssessmentRecord,
    NodeRecord,
    NodeSummary,
    SshTargetInfo,
)


class ConnectionClosed(Exception):
    """对端已断开(传输层异常在适配器内归一为此)。"""


class NodeConnection(Protocol):
    async def send_text(self, text: str) -> None: ...

    async def receive_text(self) -> str: ...

    async def close(self, code: int) -> None: ...


class OpenWorkdStore(Protocol):
    def add_enroll_token(
        self, token_hash: str, name: str, expires_at: datetime, created_at: datetime
    ) -> None: ...

    def enroll_token_usable(self, token_hash: str, now: datetime) -> bool: ...

    def enroll_node(
        self,
        token_hash: str,
        name: str,
        public_key: str,
        verdict: str,
        items_json: str,
        checked_at: datetime,
        now: datetime,
        label: str = "remote",
    ) -> int:
        """同一事务:作废令牌 + 建节点(pending)+ 存评估;返回 node_id。
        令牌失效抛 TokenInvalid,名称被占抛 NodeNameTaken。"""
        ...

    def get_node(self, node_id: int) -> NodeRecord | None: ...

    def list_nodes(self) -> list[NodeSummary]: ...

    def mark_hello(
        self,
        node_id: int,
        *,
        open_workd_version: str,
        os: str,
        arch: str,
        node_runtime: str,
        state: str,
        now: datetime,
        work_dirs: list[str] | None = None,
    ) -> None: ...

    def mark_heartbeat(self, node_id: int, *, state: str, now: datetime) -> None: ...

    def set_state(self, node_id: int, state: str) -> None: ...

    def latest_verdict(self, node_id: int) -> str | None: ...

    def save_assessment(
        self, node_id: int, checked_at: datetime, verdict: str, items_json: str
    ) -> None: ...

    def latest_assessment(self, node_id: int) -> AssessmentRecord | None: ...

    def update_node_settings(
        self,
        node_id: int,
        *,
        name: str | None = None,
        label: str | None = None,
        model_source: str | None = None,
    ) -> None:
        """更新名称/标签/模型来源;名称被占抛 NodeNameTaken。"""
        ...

    def mark_revoked(self, node_id: int, now: datetime) -> None: ...

    def save_ssh_target(self, node_id: int, target: SshTargetInfo) -> None: ...

    def machine_tags(self, machine_id: str) -> tuple[str, ...]: ...

    def all_machine_tags(self) -> dict[str, tuple[str, ...]]: ...

    def replace_machine_tags(self, machine_id: str, tags: tuple[str, ...]) -> None: ...

    def move_machine_tags(self, old_machine_id: str, new_machine_id: str) -> None: ...


class TunnelUpstreamError(Exception):
    """上游(网关/审批接口)不可达或流中断;消息不得带请求体与凭据。"""


class UpstreamResponse(Protocol):
    status: int
    headers: Mapping[str, str]

    def chunks(self) -> AsyncIterator[bytes]:
        """按到达顺序逐块产出;中途失败抛 TunnelUpstreamError。"""
        ...

    async def aclose(self) -> None: ...


class TunnelUpstream(Protocol):
    async def send(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes
    ) -> UpstreamResponse:
        """发出请求并在收到响应头后返回(响应体仍未读);连不上抛 TunnelUpstreamError。"""
        ...
