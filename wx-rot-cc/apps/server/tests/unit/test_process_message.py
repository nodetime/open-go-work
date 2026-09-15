"""应用层单测:ProcessMessage 用例,全部端口用 fake,零 IO。

重点验证:双向流水 + 会话接续(同 sender 复用 session_id,跨 sender 隔离)。
"""

import asyncio

from application.ports import ClaudeExecutionError, ClaudeResult
from application.process_message import ProcessMessage
from domain.message import InboundMessage
from domain.reply_policy import ReplyPolicy
from domain.skill_router import SkillPack


def make_msg(text: str = "帮我调研 X") -> InboundMessage:
    return InboundMessage(sender="wxid_test", text=text, context_token="ctx-1")


class FakeClaude:
    def __init__(self, answer: str = "答案") -> None:
        self.answer = answer
        self.prompts: list[str] = []
        self.session_ids: list[str | None] = []
        self.packs: list[tuple[str, ...]] = []

    async def run(
        self, prompt: str, session_id: str | None = None, *, packs: tuple[str, ...] = ()
    ) -> ClaudeResult:
        self.prompts.append(prompt)
        self.session_ids.append(session_id)
        self.packs.append(packs)
        return ClaudeResult(text=self.answer, session_id=f"sess-{len(self.prompts)}")


class FailingClaude:
    async def run(
        self, prompt: str, session_id: str | None = None, *, packs: tuple[str, ...] = ()
    ) -> ClaudeResult:
        raise ClaudeExecutionError("claude 退出码 1: 超时")


class FakeConversations:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.cleared: list[str | None] = []

    def get_session(self, sender: str) -> str | None:
        return self.store.get(sender)

    def save_session(self, sender: str, session_id: str) -> None:
        self.store[sender] = session_id

    def clear(self, sender: str | None = None) -> None:
        self.cleared.append(sender)
        if sender is None:
            self.store.clear()
        else:
            self.store.pop(sender, None)


class FakeReplier:
    def __init__(self) -> None:
        self.typing_count = 0
        self.replies: list[str] = []

    async def typing(self, msg: InboundMessage) -> None:
        self.typing_count += 1

    async def reply(self, msg: InboundMessage, text: str) -> None:
        self.replies.append(text)


class FakeSharer:
    def __init__(self, url: str | None = "https://oss/x") -> None:
        self.url = url
        self.shared: list[str] = []

    async def share(self, text: str) -> str | None:
        self.shared.append(text)
        return self.url


class FakeLedger:
    """流水端口 fake:in 递增发号,out 挂到最近一条 in 上。"""

    def __init__(self) -> None:
        self.inbound: list[InboundMessage] = []
        self.outbound: list[dict] = []

    def record_inbound(self, msg: InboundMessage) -> int:
        self.inbound.append(msg)
        return len(self.inbound)

    def record_outbound(self, **kwargs: object) -> None:
        self.outbound.append(kwargs)

    def list_recent(self, limit: int = 20, direction: str | None = None) -> list[dict]:
        return []


def make_use_case(
    policy: ReplyPolicy | None = None,
    claude=None,
    sharer=None,
) -> tuple[ProcessMessage, FakeReplier, FakeClaude | FailingClaude, FakeSharer, FakeLedger]:
    claude = claude or FakeClaude()
    replier, ledger = FakeReplier(), FakeLedger()
    sharer = sharer or FakeSharer()
    uc = ProcessMessage(
        policy=policy or ReplyPolicy(max_chars=100, head_chars=20),
        claude=claude,
        replier=replier,
        sharer=sharer,
        ledger=ledger,
        conversations=FakeConversations(),
    )
    return uc, replier, claude, sharer, ledger


async def test_空白消息直接忽略_不触达任何端口():
    uc, replier, claude, sharer, ledger = make_use_case()
    assert await uc.execute(make_msg("   \n ")) == "skipped"
    assert replier.replies == []
    assert getattr(claude, "prompts", []) == []
    assert sharer.shared == []
    assert ledger.inbound == [] and ledger.outbound == []


async def test_正常短答案_先回思考中再回正文_并记双向流水():
    uc, replier, _claude, _, ledger = make_use_case()
    assert await uc.execute(make_msg()) == "replied"
    assert replier.typing_count == 1
    assert replier.replies == ["🤔 思考中…", "答案"]  # 第一条立即回执,第二条正文
    # 入站 1 条,出站 1 条 replied 且关联到入站 id=1
    assert len(ledger.inbound) == 1 and ledger.inbound[0].sender == "wxid_test"
    assert len(ledger.outbound) == 1
    out = ledger.outbound[0]
    assert out["in_reply_to"] == 1 and out["status"] == "replied"
    assert out["text"] == "答案"


async def test_长答案_走分享链接_回复含head与URL():
    long_answer = "第一行结论\n" + "x" * 500
    uc, replier, _, sharer, _ = make_use_case(claude=FakeClaude(long_answer))
    await uc.execute(make_msg())
    assert len(replier.replies) == 2  # 回执 + 正文
    assert "第一行结论" in replier.replies[1]
    assert "https://oss/x" in replier.replies[1]
    assert len(sharer.shared) == 1 and sharer.shared[0] == long_answer


async def test_分享失败_截断兜底():
    long_answer = "y" * 300
    uc, replier, _, _sharer, _ = make_use_case(
        claude=FakeClaude(long_answer), sharer=FakeSharer(url=None)
    )
    await uc.execute(make_msg())
    assert "y" * 100 in replier.replies[1]  # 截断到 max_chars
    assert "已截断" in replier.replies[1]


async def test_claude失败_回复错误提示_出站记failed():
    uc, replier, _, _, ledger = make_use_case(claude=FailingClaude())
    assert await uc.execute(make_msg()) == "failed"
    assert replier.replies[0] == "🤔 思考中…"  # 回执已发
    assert replier.replies[1].startswith("❌")
    out = ledger.outbound[0]
    assert out["status"] == "failed" and "超时" in str(out["detail"])


async def test_会话接续_同sender第二次携带上次session_id():
    conv = FakeConversations()
    _uc, _, claude, _, _ = make_use_case()
    # 直接用带 conversations 的构造(上面的 make_use_case 内部造了新的;此处显式注入)
    uc2 = ProcessMessage(
        policy=ReplyPolicy(max_chars=100),
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        conversations=conv,
    )
    await uc2.execute(make_msg("第一问"))
    assert claude.session_ids[0] is None  # 首次无会话
    assert conv.store["wxid_test"] == "sess-1"  # 会话已保存
    await uc2.execute(make_msg("第二问"))
    assert claude.session_ids[1] == "sess-1"  # 第二次接续
    assert conv.store["wxid_test"] == "sess-2"  # 滚动更新


async def test_不同sender会话隔离():
    conv = FakeConversations()
    claude = FakeClaude()
    replier = FakeReplier()
    uc = ProcessMessage(
        policy=ReplyPolicy(max_chars=100),
        claude=claude,
        replier=replier,
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        conversations=conv,
    )
    await uc.execute(make_msg("甲的问题"))
    await uc.execute(InboundMessage(sender="wxid_b", text="乙的问题", context_token="c"))
    assert claude.session_ids == [None, None]  # 乙首次,不接甲的会话
    assert conv.store == {"wxid_test": "sess-1", "wxid_b": "sess-2"}


async def test_思考中回执先于claude执行_立即发出():
    """回执必须在 claude.run 之前发出——"立马回一条"是硬要求。"""
    events: list[str] = []
    replier = FakeReplier()
    replier.events = events  # type: ignore[attr-defined]

    class OrderedClaude:
        async def run(
            self, prompt: str, session_id: str | None = None, *, packs: tuple[str, ...] = ()
        ) -> ClaudeResult:
            events.append("claude")
            return ClaudeResult(text="答", session_id="s1")

    orig_reply = replier.reply

    async def reply_recording(msg, text):  # type: ignore[no-untyped-def]
        events.append(f"reply:{text}")
        await orig_reply(msg, text)

    replier.reply = reply_recording  # type: ignore[method-assign]
    uc = ProcessMessage(
        policy=ReplyPolicy(max_chars=100),
        claude=OrderedClaude(),
        replier=replier,
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        conversations=FakeConversations(),
    )
    await uc.execute(make_msg())
    assert events[0] == "reply:🤔 思考中…"  # 先回执
    assert events[1] == "claude"  # 后执行


async def test_回执发送失败不阻断处理():
    """微信侧回执发不出去(网络抖动等),流程照常完成。"""
    replier = FakeReplier()

    async def ack_fails(msg, text):  # type: ignore[no-untyped-def]
        if text == "🤔 思考中…":
            raise RuntimeError("回执通道故障")
        await FakeReplier.reply(replier, msg, text)

    replier.reply = ack_fails  # type: ignore[method-assign]
    uc = ProcessMessage(
        policy=ReplyPolicy(max_chars=100),
        claude=FakeClaude(),
        replier=replier,
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        conversations=FakeConversations(),
    )
    assert await uc.execute(make_msg()) == "replied"
    assert replier.replies == ["答案"]  # 回执失败被吞,正文照发


class SlowClaude:
    """耗时跨多个心跳间隔的 fake。"""

    def __init__(self, delay: float) -> None:
        self.delay = delay

    async def run(
        self, prompt: str, session_id: str | None = None, *, packs: tuple[str, ...] = ()
    ) -> ClaudeResult:
        await asyncio.sleep(self.delay)
        return ClaudeResult(text="慢工出细活", session_id="s1")


class FakePacks:
    """技能包端口 fake:固定返回某用户开通的包。"""

    def __init__(self, packs_of_sender: dict[str, list[SkillPack]]) -> None:
        self._by_sender = packs_of_sender

    def packs_of(self, sender: str) -> list[SkillPack]:
        return self._by_sender.get(sender, [])


async def test_井号点名技能包_透传给runner并剥离正文():
    from domain.skill_router import SkillRouter

    packs = FakePacks(
        {"wxid_test": [SkillPack(name="copywriting", title="文案", alias="文案")]}
    )
    uc, _replier, claude, _, _ledger = make_use_case()
    ledger = FakeLedger()
    uc2 = ProcessMessage(
        policy=uc._policy,
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=ledger,
        conversations=FakeConversations(),
        packs=packs,
        router=SkillRouter(),
    )
    await uc2.execute(make_msg("#文案 帮我写保温杯标题"))
    assert claude.packs[-1] == ("copywriting",)
    assert claude.prompts[-1] == "帮我写保温杯标题"  # 井号指令不进 prompt
    assert ledger.inbound[-1].text == "#文案 帮我写保温杯标题"  # 流水记原文


async def test_常驻包无需指令自动挂载():
    from domain.skill_router import SkillRouter

    packs = FakePacks(
        {"wxid_test": [SkillPack(name="worker", title="打工人", always_on=True)]}
    )
    uc, _r, claude, _s, _l = make_use_case()
    uc2 = ProcessMessage(
        policy=uc._policy,
        claude=claude,
        replier=FakeReplier(),
        sharer=FakeSharer(),
        ledger=FakeLedger(),
        conversations=FakeConversations(),
        packs=packs,
        router=SkillRouter(),
    )
    await uc2.execute(make_msg("随便聊点什么"))
    assert claude.packs[-1] == ("worker",)
    assert claude.prompts[-1] == "随便聊点什么"


async def test_长任务跨心跳间隔_每间隔推一次还在干活():
    """任务超过心跳间隔:每个间隔到点就给微信推"还在干活",正文最后送达。"""
    uc, replier, _, _, ledger = make_use_case(
        policy=ReplyPolicy(max_chars=100, heartbeat_interval_sec=0.05),
        claude=SlowClaude(delay=0.13),  # 跨 2 个间隔,第 3 个间隔内完成
    )
    assert await uc.execute(make_msg()) == "replied"
    beats = [r for r in replier.replies if "还在干活" in r]
    assert len(beats) == 2  # 0.05s 与 0.10s 两个到点各推一次
    assert replier.replies[-1] == "慢工出细活"  # 心跳不打断,正文最后送达
    assert len(ledger.outbound) == 1  # 心跳不记流水,只有最终出站


async def test_快任务不产生心跳():
    uc, replier, _, _, _ = make_use_case(
        policy=ReplyPolicy(max_chars=100, heartbeat_interval_sec=0.05),
        claude=FakeClaude(),  # 立即返回,远小于间隔
    )
    assert await uc.execute(make_msg()) == "replied"
    assert replier.replies == ["🤔 思考中…", "答案"]  # 无心跳插入
