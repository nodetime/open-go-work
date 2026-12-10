"""open-workd 域端口:传输连接与仓储的抽象(infrastructure/api 实现)。"""
from __future__ import annotations

from datetime import datetime
from typing import Protocol

from modules.open_workd.domain.node import AssessmentRecord, NodeRecord, NodeSummary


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
