"""平台派生 CC 会话 id(ADR-007):uuid4 + 转录预检防撞,败退 None。

防撞是硬纪律:两进程写同一 jsonl = 数据事故;预检存在即重派,
≤3 次仍撞(概率天文级低)返回 None 落回 CC 自产(功能不因新能力退化)。
"""
from __future__ import annotations

import re

from application.session_issuer import issue_session_id

UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")


def test_不撞直出_合法uuid4():
    sid = issue_session_id("/proj", lambda cwd, s: False)
    assert sid and UUID4.match(sid)


def test_撞了重派_直到不撞():
    seen: list[str] = []

    def exists(cwd, s):
        seen.append(s)
        return len(seen) < 3  # 前两次"撞",第三次放行

    sid = issue_session_id("/proj", exists)
    assert sid == seen[-1] and len(seen) == 3


def test_三连撞返回None_落回CC自产():
    assert issue_session_id("/proj", lambda cwd, s: True) is None
