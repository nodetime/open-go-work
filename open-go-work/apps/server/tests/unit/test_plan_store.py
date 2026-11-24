"""SqlitePlanStore 单测:pending 顶替 / 惰性过期(24h) / 完成消费。"""
from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from infrastructure.db import make_engine
from infrastructure.repositories import PlanRequestRow, SqlitePlanStore


def make_store() -> tuple[SqlitePlanStore, object]:
    engine = make_engine("sqlite:///:memory:")
    return SqlitePlanStore(engine), engine


def test_创建并取回待审():
    store, _ = make_store()
    pid = store.create_pending("u1", "方案A", "s-1", "/w/1")
    p = store.active_of("u1")
    assert p is not None and p.id == pid and p.plan_text == "方案A"
    assert p.session_id == "s-1" and p.cwd == "/w/1"


def test_新方案顶掉旧方案():
    store, _ = make_store()
    store.create_pending("u1", "旧", "s1", None)
    store.create_pending("u1", "新", "s2", None)
    p = store.active_of("u1")
    assert p is not None and p.plan_text == "新"


def test_过期方案惰性置expired():
    store, engine = make_store()
    pid = store.create_pending("u1", "方案", "s1", None)
    with Session(engine) as s:  # 人为把创建时间拨回 25 小时前
        row = s.get(PlanRequestRow, pid)
        assert row is not None
        row.created_at = (datetime.now(UTC) - timedelta(hours=25)).replace(tzinfo=None)
        s.commit()
    assert store.active_of("u1") is None
    with Session(engine) as s:
        row = s.get(PlanRequestRow, pid)
        assert row is not None and row.status == "expired"


def test_完成后不再激活():
    store, _ = make_store()
    pid = store.create_pending("u1", "方案", "s1", None)
    store.complete(pid, "approved")
    assert store.active_of("u1") is None


def test_不同发送者互不干扰():
    store, _ = make_store()
    store.create_pending("u1", "A", "s1", None)
    assert store.active_of("u2") is None
