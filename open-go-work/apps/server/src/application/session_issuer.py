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


def issue_for_turn(claude, sessions, session, cwd: str,
                   transcript_exists) -> str | None:
    """首轮平台派 id + 锚点先行(ADR-007);不满足条件零动作。

    条件:该线无 cc 锚 + 预检已注入 + runner 支持出生证;派败(三连撞)
    返回 None 落回 CC 自产。微信链(process_message)与 web 链(routes)
    共用,语义单点。
    """
    if (session.cc_session_id is None and transcript_exists is not None
            and getattr(claude, "supports_session_id", False)):
        sid = issue_session_id(cwd, transcript_exists)
        if sid:
            sessions.save_cc_session(session.id, sid, origin="platform")
            return sid
    return None
