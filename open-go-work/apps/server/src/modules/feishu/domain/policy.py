"""群内授权策略(纯函数)。

产品决策(2026-12-11 与用户对齐):默认群内所有人可指挥,可配置为仅授权人。
无论哪种,群里只响应 @机器人 的消息;未 @ 的群消息一律忽略(也不提示无权限,避免打扰)。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from modules.feishu.domain.message import Parsed

CHAT_P2P = "p2p"


class GroupScope(StrEnum):
    everyone = "everyone"
    allowlist = "allowlist"


class Decision(StrEnum):
    allow = "allow"
    deny = "deny"  # 无权限:调用方回一句提示(有节流)
    ignore = "ignore"  # 静默丢弃


@dataclass(frozen=True, slots=True)
class Policy:
    group_scope: GroupScope
    owner_open_id: str
    allowlist: tuple[str, ...] = ()

    def is_authorized(self, open_id: str) -> bool:
        return open_id == self.owner_open_id or open_id in self.allowlist


def decide(msg: Parsed, policy: Policy) -> Decision:
    if msg.chat_type != CHAT_P2P and not msg.mentioned_bot:
        return Decision.ignore
    if policy.group_scope is GroupScope.everyone:
        return Decision.allow
    return Decision.allow if policy.is_authorized(msg.sender_open_id) else Decision.deny
