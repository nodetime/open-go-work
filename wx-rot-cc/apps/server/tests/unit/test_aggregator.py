"""application 单测:MessageAggregator(附件开窗/文本收口/静默超时聚合)。"""
import asyncio

from application.aggregator import MessageAggregator
from domain.message import InboundMessage

PLACEHOLDER = "[图片] 请用 Read 工具查看我发来的附件后处理"


def msg(
    text: str, sender: str = "u1", atts: tuple[str, ...] = (), voice: bool = False
) -> InboundMessage:
    return InboundMessage(
        sender=sender, text=text, context_token="t", attachments=atts, is_voice=voice
    )


class Sink:
    def __init__(self) -> None:
        self.out: list[InboundMessage] = []

    async def __call__(self, m: InboundMessage) -> None:
        self.out.append(m)


class Ack:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def __call__(self, m: InboundMessage, text: str) -> None:
        self.sent.append(text)


def make(window=0.06, hard=0.2, more="✓收到{summary}还有吗({window}s)"):
    sink, ack = Sink(), Ack()
    agg = MessageAggregator(
        emit=sink,
        ack=ack,
        window_sec=window,
        max_window_sec=hard,
        ack_text="收到{kind},等你补充({window}s)",
        more_text=more,
        auto_text="自动处理→",
    )
    return agg, sink, ack


async def test_纯文本零延迟直通():
    agg, sink, ack = make()
    await agg.feed(msg("你好"))
    assert len(sink.out) == 1  # 立即下发,不等待
    assert sink.out[0].acked is False
    assert ack.sent == []


async def test_附件开窗回执含等待补充与窗口预告():
    agg, sink, ack = make()
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.01)
    assert sink.out == []  # 窗口期内不下发
    assert ack.sent == ["收到图片,等你补充(0.06s)"]  # {window} 已替换秒数


async def test_窗内文本到达立即收口合并():
    agg, sink, ack = make()
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await agg.feed(msg("这个报错怎么回事"))
    await asyncio.sleep(0.01)
    assert len(sink.out) == 1  # 文本收口:立即执行,不等窗口
    m = sink.out[0]
    assert m.attachments == ("/a.png",)
    assert "这个报错怎么回事" in m.text
    assert "Read" not in m.text or PLACEHOLDER not in m.text  # 占位文案被剔除
    assert ack.sent == ["收到图片,等你补充(0.06s)"]  # 收口不发"自动处理"告知


async def test_静默超时先告知自动处理再下发():
    agg, sink, ack = make()
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.12)  # 超过 window
    assert len(sink.out) == 1
    assert sink.out[0].attachments == ("/a.png",)
    assert sink.out[0].acked is True
    assert ack.sent == ["收到图片,等你补充(0.06s)", "自动处理→"]  # 先告知再执行


async def test_多附件与多语音合并():
    agg, sink, _ack = make()
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.02)
    await agg.feed(msg(PLACEHOLDER, atts=("/b.jpg",)))
    await asyncio.sleep(0.02)
    await asyncio.sleep(0.2)  # 超硬上限兜底(滑动窗口也应被硬上限截断)
    assert len(sink.out) == 1
    assert sink.out[0].attachments == ("/a.png", "/b.jpg")


async def test_硬上限强制收口():
    agg, sink, _ack = make(window=0.06, hard=0.1)
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    for _ in range(4):  # 持续滑动续窗,逼近硬上限
        await asyncio.sleep(0.04)
        await agg.feed(msg(PLACEHOLDER, atts=(f"/x{_}.png",)))
    await asyncio.sleep(0.12)
    # 硬上限保证必下发;超限后新消息可开新窗,但附件一个不丢
    assert 1 <= len(sink.out) <= 2
    assert sum(len(m.attachments) for m in sink.out) == 5  # 首条+4 续窗全量到达


async def test_不同发送者互不干扰():
    agg, sink, _ack = make()
    await agg.feed(msg(PLACEHOLDER, sender="u1", atts=("/a.png",)))
    await agg.feed(msg("纯文本", sender="u2"))  # u2 的文本立即走
    assert len(sink.out) == 1
    assert sink.out[0].sender == "u2"
    await asyncio.sleep(0.12)
    assert sink.out[1].sender == "u1"


async def test_语音单独发也开窗等补充():
    agg, sink, ack = make()
    await agg.feed(msg("帮我看看等下发的图", voice=True))
    await asyncio.sleep(0.01)
    assert sink.out == []  # 不直通:语音开窗,等图/后续补充
    assert ack.sent == ["收到语音,等你补充(0.06s)"]  # {kind} 已替换


async def test_语音先到图后到合并执行():
    agg, sink, _ack = make()
    await agg.feed(msg("图片里面是什么内容", voice=True))
    await asyncio.sleep(0.02)
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.2)  # 超硬上限收口
    assert len(sink.out) == 1
    assert sink.out[0].attachments == ("/a.png",)
    assert "图片里面是什么内容" in sink.out[0].text


async def test_窗内语音不触发收口():
    agg, sink, _ack = make()
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.02)
    await agg.feed(msg("第一条语音转写", voice=True))
    await asyncio.sleep(0.02)
    assert sink.out == []  # 语音并入续窗,不下发(连发语音是常态)
    await agg.feed(msg("打字收口"))  # 打字文本才触发收口
    await asyncio.sleep(0.01)
    assert len(sink.out) == 1
    assert "第一条语音转写" in sink.out[0].text


async def test_连续语音静默超时自动执行():
    agg, sink, ack = make()
    await agg.feed(msg("语音A", voice=True))
    await asyncio.sleep(0.02)
    await agg.feed(msg("语音B", voice=True))
    await asyncio.sleep(0.2)
    assert len(sink.out) == 1
    assert "语音A" in sink.out[0].text and "语音B" in sink.out[0].text
    assert ack.sent[-1] == "自动处理→"


async def test_窗内补充逐条点收带计数():
    agg, sink, ack = make()
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.02)
    await agg.feed(msg("这是门头照", voice=True))
    await asyncio.sleep(0.01)
    await agg.feed(msg(PLACEHOLDER, atts=("/report.pdf",)))
    await asyncio.sleep(0.01)
    # 开窗回执 + 两条点收(计数递增,含当前条)
    assert ack.sent[0] == "收到图片,等你补充(0.06s)"
    assert ack.sent[1] == "✓收到1 张图 + 1 条语音还有吗(0.06s)"
    assert ack.sent[2] == "✓收到1 张图 + 1 个文件 + 1 条语音还有吗(0.06s)"
    assert sink.out == []  # 仍在窗口内,不下发


async def test_连发语音点收计数():
    agg, _sink, ack = make()
    await agg.feed(msg("语音A", voice=True))
    await asyncio.sleep(0.02)
    await agg.feed(msg("语音B", voice=True))
    await asyncio.sleep(0.01)
    assert ack.sent == [
        "收到语音,等你补充(0.06s)",
        "✓收到2 条语音还有吗(0.06s)",
    ]


async def test_点收关闭more为空():
    agg, sink, ack = make(more="")
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.02)
    await agg.feed(msg("语音补充", voice=True))
    await asyncio.sleep(0.01)
    assert ack.sent == ["收到图片,等你补充(0.06s)"]  # 只留开窗回执
    await asyncio.sleep(0.2)
    assert len(sink.out) == 1  # 聚合不受影响,语音文本与图合并
    assert "语音补充" in sink.out[0].text
