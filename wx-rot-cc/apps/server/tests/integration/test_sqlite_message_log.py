"""流水仓储集成测试:内存 SQLite,验证入站发号、出站关联与双向查询。"""
from sqlalchemy.orm import Session

from domain.message import InboundMessage
from infrastructure.db import make_engine
from infrastructure.repositories import MessageRecordRow, SqliteMessageLedger


def make_ledger() -> SqliteMessageLedger:
    return SqliteMessageLedger(make_engine("sqlite:///:memory:"))


def msg(sender: str = "wxid_a", text: str = "问题") -> InboundMessage:
    return InboundMessage(sender=sender, text=text, context_token="ctx")


def test_入站发号_出站关联():
    led = make_ledger()
    in_id = led.record_inbound(msg())
    led.record_outbound(in_reply_to=in_id, sender="wxid_a", text="答案", status="replied")

    records = led.list_recent()
    assert [r.direction for r in records] == ["out", "in"]  # 最新在前
    out = records[0]
    assert out.in_reply_to == in_id and out.status == "replied"
    assert out.text == "答案"


def test_方向过滤():
    led = make_ledger()
    led.record_inbound(msg())
    led.record_outbound(in_reply_to=1, sender="a", text="r1", status="replied")
    led.record_inbound(msg(text="第二问"))

    only_in = led.list_recent(direction="in")
    assert len(only_in) == 2 and all(r.direction == "in" for r in only_in)
    only_out = led.list_recent(direction="out")
    assert len(only_out) == 1


def test_全文与失败明细落库():
    led = make_ledger()
    led.record_inbound(msg(text="超长问题" * 100))
    led.record_outbound(
        in_reply_to=1, sender="a", text="❌ 失败", status="failed",
        duration_sec=3.21, detail="claude 退出码 1",
    )
    out = led.list_recent(direction="out")[0]
    assert out.status == "failed" and out.duration_sec == 3.21
    assert out.detail == "claude 退出码 1"
    assert led.list_recent(direction="in")[0].text == "超长问题" * 100


def test_表结构字段完整():
    make_ledger()  # create_all 已执行
    cols = {c.name for c in MessageRecordRow.__table__.columns}
    assert cols == {
        "id", "direction", "sender", "text", "status", "sender_name",
        "duration_sec", "detail", "in_reply_to", "project_id", "session_id",
        "created_at",
    }


def test_备注名随消息落库():
    led = make_ledger()
    msg = InboundMessage(sender="wxid_a", text="问题", context_token="c", sender_name="张三")
    led.record_inbound(msg)
    led.record_outbound(
        in_reply_to=1, sender="wxid_a", text="答", status="replied", sender_name="张三"
    )
    for r in led.list_recent():
        assert r.sender_name == "张三"


def test_出站占位返回id_终态可补():
    led = make_ledger()
    in_id = led.record_inbound(msg())
    out_id = led.record_outbound(
        in_reply_to=in_id, sender="wxid_a", text="答案", status="sending"
    )
    assert out_id > 0
    led.finish_outbound(out_id, status="replied", duration_sec=1.5)
    out = led.list_recent()[0]
    assert out.status == "replied" and out.duration_sec == 1.5


def test_交付回执_落行与批量聚合():
    led = make_ledger()
    in_id = led.record_inbound(msg())
    out_id = led.record_outbound(
        in_reply_to=in_id, sender="wxid_a", text="答案", status="sending"
    )
    led.add_delivery(out_id, channel="ilink", status="sent")
    led.add_delivery(None, channel="ilink", status="failed",
                     detail="to=x: 网关超时", source="api_push")

    by_id = led.deliveries_of([out_id])
    ds = by_id[out_id]
    assert len(ds) == 1 and ds[0].channel == "ilink" and ds[0].status == "sent"
    assert ds[0].source == "reply"
    # 孤儿交付(record_id=None)不进按 id 聚合——查全表核实它落了行
    from sqlalchemy import select

    from infrastructure.repositories import MessageDeliveryRow
    with Session(led._engine) as s:
        orphans = s.scalars(
            select(MessageDeliveryRow).where(MessageDeliveryRow.record_id.is_(None))
        ).all()
    assert len(orphans) == 1 and orphans[0].source == "api_push"
    assert orphans[0].status == "failed" and "网关超时" in orphans[0].detail

