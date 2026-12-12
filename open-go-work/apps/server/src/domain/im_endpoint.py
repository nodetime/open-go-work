"""IM 端点:一个会话(单聊或群)及其所有者与资料。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

KIND_P2P = "p2p"
KIND_GROUP = "group"


@dataclass(frozen=True, slots=True)
class ImEndpoint:
    sender: str
    channel: str
    kind: str  # p2p | group | "" 未知
    display_name: str
    tenant_id: int | None
    owner_user_id: int | None
    last_seen_at: datetime
