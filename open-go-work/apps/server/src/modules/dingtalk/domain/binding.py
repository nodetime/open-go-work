"""钉钉绑定值对象:一个已授权的机器人应用及其群内响应策略。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from modules.dingtalk.domain.policy import GroupScope, Policy


@dataclass(frozen=True, slots=True)
class DingtalkBinding:
    id: int
    client_id: str  # 即 AppKey,同时是 robotCode
    client_secret: str = field(repr=False)  # repr 隐去:异常/日志误打印也不泄露
    tenant_id: int | None
    owner_user_id: int | None
    group_scope: GroupScope
    allowlist: tuple[str, ...]
    created_at: datetime

    def policy(self) -> Policy:
        return Policy(self.group_scope, self.allowlist)
