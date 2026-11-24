"""流水落库:project_id/session_id 维度写入与过滤。"""
from sqlalchemy import create_engine

from domain.ledger import MessageRecord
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


def test_启动清扫悬挂sending_终态化留痕():
    """H5:进程崩溃/被杀留下的 sending 占位行,重启后必须终态化。"""
    led = make_ledger()
    led.record_outbound(in_reply_to=None, sender="u1", text="甲", status="sending")
    b = led.record_outbound(in_reply_to=None, sender="u2", text="乙", status="sending")
    led.finish_outbound(b, status="replied")  # 正常终态的不受影响
    n = led.fail_stale_sending("服务重启,发送中断")
    assert n == 1  # 只清扫仍处于 sending 的
    rows = led.list_recent(limit=10)
    by_text = {r.text: r for r in rows}
    assert by_text["甲"].status == "failed"
    assert by_text["乙"].status == "replied"


def test_启动补告筛选_被重启打断的pending入站():
    """ADR 复盘:重启杀轮诱发重发——只告停摆在窗口内的 pending 入站。"""
    from datetime import UTC, datetime, timedelta

    from domain.ledger import interrupted_prompts

    now = datetime.now(UTC)
    def mk(d, status, direction="in"):
        return MessageRecord(
            direction=direction, sender="u", text="x", status=status,
            created_at=now - timedelta(seconds=d))

    rows = [
        mk(300, "pending"),        # 5 分钟前 pending:被打断 ✓
        mk(10, "pending"),         # 刚到:不告(防误伤)
        mk(7200, "pending"),       # 2 小时前:不告(防狂轰旧账)
        mk(300, "replied"),        # 已回复:不告
        mk(300, "pending", "out"),  # 出站:不告
    ]
    hits = interrupted_prompts(rows, now)
    assert len(hits) == 1 and hits[0].status == "pending"
