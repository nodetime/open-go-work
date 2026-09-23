"""流水落库:project_id/session_id 维度写入与过滤。"""
from sqlalchemy import create_engine

from domain.message import InboundMessage
from infrastructure.repositories import Base, SqliteMessageLedger


def make_ledger():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return SqliteMessageLedger(engine)


def test_入站补维度_出站直接带():
    led = make_ledger()
    msg = InboundMessage(sender="u1", text="hi", context_token="t")
    rid = led.record_inbound(msg)
    led.annotate_inbound(rid, project_id=1, session_id=9)
    led.record_outbound(in_reply_to=rid, sender="u1", text="ok", status="replied",
                        project_id=1, session_id=9)
    rows = led.list_recent(limit=10, project_id=1, session_id=9)
    assert len(rows) == 2 and all(r.text in {"hi", "ok"} for r in rows)
    assert led.list_recent(limit=10, project_id=2) == []
    assert led.list_recent(limit=10, project_id=1, session_id=8) == []


def test_旧调用不传新参_不炸():
    led = make_ledger()
    rid = led.record_inbound(InboundMessage(sender="u1", text="hi", context_token="t"))
    led.record_outbound(in_reply_to=rid, sender="u1", text="ok", status="replied")
    assert len(led.list_recent(limit=10)) == 2
