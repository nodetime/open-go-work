"""扫码创建机器人应用(设备授权)的值对象。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class RegistrationTicket:
    device_code: str
    verification_uri_complete: str  # 二维码内容
    expires_in: int
    interval: int


@dataclass(frozen=True, slots=True)
class PollResult:
    #: WAITING | SUCCESS | FAIL | EXPIRED | UNKNOWN
    status: str
    client_id: str = ""
    client_secret: str = field(default="", repr=False)
    fail_reason: str = ""
