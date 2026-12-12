"""扫码创建机器人的结果值对象。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    client_id: str
    client_secret: str = field(repr=False)
    open_id: str  # 扫码者 = 机器人所有者
    brand: str = "feishu"
