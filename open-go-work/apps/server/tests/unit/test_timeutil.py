"""展示时区口径:步骤时刻要到毫秒且带时区,前端才能算出「思考了 7s」这类秒级时长。"""
from __future__ import annotations

from datetime import datetime

from domain.timeutil import to_display_iso


def test_should_format_iso_millis_in_display_tz_when_naive_utc() -> None:
    # 库里存 naive UTC(微秒);展示口径 +08:00,毫秒截断不进位
    stored = datetime(2026, 12, 8, 16, 57, 55, 389538)
    assert to_display_iso(stored) == "2026-12-09T00:57:55.389+08:00"


def test_should_pass_none_through_when_no_time() -> None:
    assert to_display_iso(None) is None
