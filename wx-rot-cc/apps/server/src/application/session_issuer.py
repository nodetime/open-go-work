"""平台派生 CC 会话 id(ADR-007):uuid4 + 转录预检防撞,败退 None。

id 的生产权上移到平台:锚点 spawn 前先行、转录路径可预知。
transcript_exists 为鸭子类型((cwd, sid) -> bool,组装根注入
infrastructure.transcript 的路径存在判定),application 不碰 infra。
"""
from __future__ import annotations

import uuid

_ATTEMPTS = 3


def issue_session_id(cwd: str, transcript_exists) -> str | None:
    """派一个不与现存转录相撞的 uuid4;≤3 次仍撞返回 None(落回 CC 自产)。

    撞的概率天文级低(2^61 才 50%),预检是零成本的保险丝,不是常规路径。
    """
    for _ in range(_ATTEMPTS):
        sid = str(uuid.uuid4())
        if not transcript_exists(cwd, sid):
            return sid
    return None
