"""交付回执装饰器:发送出口自动落 delivery,异常语义不变。"""
import pytest

from application.ledgered_replier import LedgeredReplier, current_outbound_id
from domain.message import InboundMessage


class _FakeInner:
    channel = "ilink"

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls: list[str] = []

    async def typing(self, msg) -> None:
        self.calls.append("typing")

    async def reply(self, msg, text: str) -> None:
        self.calls.append(f"reply:{text}")
        if self.fail:
            raise RuntimeError("网关超时")


class _FakeLedger:
    def __init__(self) -> None:
        self.rows: list[dict] = []

    def add_delivery(self, record_id, *, channel, status, detail="", source="reply"):
        self.rows.append(dict(record_id=record_id, channel=channel, status=status,
                              detail=detail, source=source))


def msg() -> InboundMessage:
    return InboundMessage(sender="wxid_a", text="q", context_token="c")


async def test_发送成功_落sent回执_携带ctx里的id():
    inner, led = _FakeInner(), _FakeLedger()
    r = LedgeredReplier(inner, led)
    token = current_outbound_id.set(42)
    try:
        await r.reply(msg(), "答案")
    finally:
        current_outbound_id.reset(token)
    assert led.rows == [dict(record_id=42, channel="ilink", status="sent",
                             detail="", source="reply")]


async def test_发送失败_落failed回执_异常照样上抛():
    inner, led = _FakeInner(fail=True), _FakeLedger()
    r = LedgeredReplier(inner, led)
    token = current_outbound_id.set(7)
    try:
        with pytest.raises(RuntimeError, match="网关超时"):
            await r.reply(msg(), "答案")
    finally:
        current_outbound_id.reset(token)
    assert led.rows[0]["record_id"] == 7 and led.rows[0]["status"] == "failed"
    assert "网关超时" in led.rows[0]["detail"]


async def test_无ctx的出站_记孤儿回执不炸():
    """心跳/回执类轻量出站没有占位 id:record_id=None,source=ack。"""
    _, led = _FakeInner(), _FakeLedger()
    r = LedgeredReplier(_, led)
    await r.reply(msg(), "还在处理中")
    assert led.rows == [dict(record_id=None, channel="ilink", status="sent",
                             detail="", source="ack")]


async def test_渠道身份从inner自报():
    class _Feishu(_FakeInner):
        channel = "feishu"

    led = _FakeLedger()
    r = LedgeredReplier(_Feishu(), led)
    await r.reply(msg(), "答案")
    assert led.rows[0]["channel"] == "feishu"


async def test_typing不落回执():
    inner, led = _FakeInner(), _FakeLedger()
    r = LedgeredReplier(inner, led)
    await r.typing(msg())
    assert led.rows == [] and inner.calls == ["typing"]
