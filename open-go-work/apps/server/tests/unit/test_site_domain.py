"""站点领域值对象与错误族(ADR-013 §0 共享契约:B 代理按此消费,签名勿动)。"""
from __future__ import annotations

import dataclasses

import pytest

from domain.site import (
    PROBE_FAIL_LIMIT,
    SITE_PORT_MAX,
    SITE_PORT_MIN,
    SITE_QUOTA_PER_PROJECT,
    Site,
    SiteError,
    SiteNotFound,
    SitePortConflict,
    SiteQuotaExceeded,
    SiteStartError,
)


def _site(**over) -> Site:
    base = dict(
        id=1, project_id=7, name="web", dir="repos/demo", cmd="node index.js",
        port=4701, status="running",
        created_at="2026-11-21T10:00:00+08:00", updated_at="2026-11-21T10:01:00+08:00",
        last_probe_at="", probe_ok=None,
    )
    base.update(over)
    return Site(**base)


def test_站点值对象构造与字段():
    s = _site()
    assert s.name == "web" and s.dir == "repos/demo" and s.cmd == "node index.js"
    assert s.port == 4701 and s.status == "running"
    assert s.probe_ok is None  # 从未探活
    assert s.last_probe_at == ""


def test_站点值对象不可变():
    s = _site()
    with pytest.raises(dataclasses.FrozenInstanceError):
        s.port = 4702  # type: ignore[misc]


def test_端口段与配额常量():
    assert SITE_PORT_MIN == 4700 and SITE_PORT_MAX == 4799
    assert SITE_QUOTA_PER_PROJECT == 3
    assert PROBE_FAIL_LIMIT == 3


def test_错误族继承关系():
    assert issubclass(SiteError, Exception)
    for exc_cls in (SiteQuotaExceeded, SitePortConflict, SiteNotFound, SiteStartError):
        assert issubclass(exc_cls, SiteError)


def test_端口冲突带占用者描述():
    e = SitePortConflict("项目 2 · 站点 api(端口 4701)")
    assert e.occupied_by == "项目 2 · 站点 api(端口 4701)"
    assert "4701" in str(e)  # 消息本身可读,发布回执直接透传
