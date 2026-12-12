"""飞书绑定值对象:一个已扫码创建的机器人及其群内响应策略。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from modules.feishu.domain.policy import GroupScope, Policy


@dataclass(frozen=True, slots=True)
class FeishuBinding:
    id: int
    app_id: str
    app_secret: str = field(repr=False)  # repr 里隐去:异常/日志误打印也不泄露
    brand: str  # feishu | lark
    owner_open_id: str
    bot_open_id: str | None
    tenant_id: int | None
    owner_user_id: int | None
    group_scope: GroupScope
    allowlist: tuple[str, ...]
    created_at: datetime

    def policy(self) -> Policy:
        return Policy(self.group_scope, self.owner_open_id, self.allowlist)
