"""群内授权策略(纯函数),语义同飞书域:默认所有人可指挥,可配置为仅白名单。

钉钉扫码结果里没有扫码者 ID,所以这里没有「所有者」:白名单模式下只有名单里的 staffId 有权限。
无论哪种,群里只响应 @机器人 的消息(钉钉本身也只把 @机器人 的群消息推给应用)。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from modules.dingtalk.domain.message import Parsed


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
    allowlist: tuple[str, ...] = ()

    def is_authorized(self, staff_id: str) -> bool:
        return staff_id in self.allowlist


def decide(msg: Parsed, policy: Policy) -> Decision:
    if msg.is_group and not msg.in_at_list:
        return Decision.ignore
    if policy.group_scope is GroupScope.everyone:
        return Decision.allow
    return Decision.allow if policy.is_authorized(msg.sender_id) else Decision.deny
