"""应用层单测:SubscriptionFlow(口令绑定),全部端口用 fake,零 IO。"""
from application.ports import Subscription
from application.subscribe_flow import SubscriptionFlow
from domain.message import InboundMessage


def make_msg(text: str, sender: str = "wxid_new") -> InboundMessage:
    return InboundMessage(sender=sender, text=text, context_token="ctx-1")


class FakeSubscriptions:
    def __init__(self, codes: list[str]) -> None:
        self.rows = {c: Subscription(code=c, sender=None, display_name="", state="pending")
                     for c in codes}
        self.bound: list[tuple[str, str, str]] = []

    def create(self) -> Subscription:
        raise AssertionError("flow 不应创建邀请")

    def get(self, code: str) -> Subscription | None:
        return self.rows.get(code)

    def bind(self, code: str, *, sender: str, display_name: str) -> bool:
        sub = self.rows.get(code)
        if sub is None or sub.state != "pending":
            return False
        self.rows[code] = Subscription(
            code=code, sender=sender, display_name=display_name, state="active",
            created_at=sub.created_at, bound_at="2026-09-14T00:00:00",
        )
        self.bound.append((code, sender, display_name))
        return True

    def find_pending(self, code: str) -> Subscription | None:
        sub = self.rows.get(code)
        return sub if sub and sub.state == "pending" else None

    def list_all(self) -> list[Subscription]:
        return list(self.rows.values())


class FakeReplier:
    def __init__(self) -> None:
        self.replies: list[str] = []

    async def typing(self, msg: InboundMessage) -> None: ...

    async def reply(self, msg: InboundMessage, text: str) -> None:
        self.replies.append(text)


class FakeLedger:
    def __init__(self) -> None:
        self.inbound: list[InboundMessage] = []
        self.outbound: list[dict] = []
        self._next_id = 0

    def record_inbound(self, msg: InboundMessage) -> int:
        self.inbound.append(msg)
        self._next_id += 1
        return self._next_id

    def record_outbound(self, **kw) -> None:
        self.outbound.append(kw)

    def list_recent(self, limit: int = 50, direction: str | None = None):
        return []


async def test_口令命中则绑定并回执():
    subs, replier, ledger = FakeSubscriptions(["ABCD"]), FakeReplier(), FakeLedger()
    flow = SubscriptionFlow(store=subs, replier=replier, ledger=ledger)
    handled = await flow.execute(make_msg(" abcd "))  # 大小写与空白都要容忍
    assert handled is True
    assert subs.bound == [("ABCD", "wxid_new", "")]
    assert len(replier.replies) == 1 and "开通" in replier.replies[0]
    assert len(ledger.inbound) == 1 and len(ledger.outbound) == 1
    assert ledger.outbound[0]["status"] == "replied"


async def test_口令不命中交给主流程():
    subs, replier, ledger = FakeSubscriptions(["ABCD"]), FakeReplier(), FakeLedger()
    flow = SubscriptionFlow(store=subs, replier=replier, ledger=ledger)
    assert await flow.execute(make_msg("帮我调研 X")) is False
    assert subs.bound == []
    assert replier.replies == []
    assert ledger.inbound == []


async def test_已用过的口令不再命中():
    subs, replier, ledger = FakeSubscriptions(["ABCD"]), FakeReplier(), FakeLedger()
    subs.bind("ABCD", sender="wxid_other", display_name="甲")
    flow = SubscriptionFlow(store=subs, replier=replier, ledger=ledger)
    assert await flow.execute(make_msg("ABCD")) is False
