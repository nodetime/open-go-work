"""统一时间口径:库存 naive UTC,出界面一律转展示时区(默认 UTC+8)。

已被两次线上事故验证的纪律(10-05:回执 08:32 实为 16:32、
last_run 17:03 实为 09:03)——任何新时间展示字段必须走这里,
不许在调用点手写 replace/astimezone 链。

扩展口子(未来需要时):DISPLAY_TZ 是模块级唯一基准,SaaS 多租户
时区到来时改为按请求/租户注入(如 timeutil.for_tz(tz) 工厂),
调用点签名不变。
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

DISPLAY_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")  # 展示时区:默认北京


def now_utc() -> datetime:
    """库写入标准时刻(aware UTC)。"""
    return datetime.now(UTC)


def to_display(
    dt: datetime | None, fmt: str = "%Y-%m-%d %H:%M:%S"
) -> str | None:
    """出界面统一口:naive 视为 UTC,aware 原样转展示时区;None 透传。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(DISPLAY_TZ).strftime(fmt)


def to_display_iso(dt: datetime | None) -> str | None:
    """展示时区 ISO(毫秒 + 时区偏移):前端要算秒级时长,且 new Date 在各浏览器都能可靠解析。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(DISPLAY_TZ).isoformat(timespec="milliseconds")
