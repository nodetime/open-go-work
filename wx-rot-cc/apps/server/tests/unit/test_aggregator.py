"""application 单测:MessageAggregator(ADR-008 全消息合并窗口:固定 20s/上限 3 封轮/控制流直通)。"""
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


def control(m: InboundMessage) -> bool:
    """测试用控制流谓词:斜杠/纯数字/审批词(与 main 装配同款规则)。"""
    t = m.text.strip()
    return t.startswith("/") or t.isdigit() or t.lower() in {"批准", "取消", "approve"}


def make(window=0.06, max_msgs=3, is_control=None):
    sink, ack = Sink(), Ack()
    agg = MessageAggregator(
        emit=sink,
        ack=ack,
        window_sec=window,
        max_messages=max_msgs,
        is_control=is_control,
        ack_text="收到{kind},等你说完({window}s)",
    )
    return agg, sink, ack


async def test_纯文本也开窗_窗口期内不下发():
    agg, sink, ack = make()
    await agg.feed(msg("你好"))
    await asyncio.sleep(0.01)
    assert sink.out == []  # ADR-008:文本不再零延迟直通,入窗等补充
    assert ack.sent == ["收到消息,等你说完(0.06s)"]  # 首条轻回执一次
    assert sink.out == [] and not sink.out


async def test_窗内连发文本超时合并成一条():
    agg, sink, _ack = make()
    await agg.feed(msg("帮我看看这个"))
    await asyncio.sleep(0.02)
    await agg.feed(msg("报错是 ECONNREFUSED"))
    await asyncio.sleep(0.08)  # 超固定窗口
    assert len(sink.out) == 1
    assert "帮我看看这个" in sink.out[0].text
    assert "报错是 ECONNREFUSED" in sink.out[0].text
    assert sink.out[0].merged_count == 2  # 执行层开工回执按条数报"收齐"


async def test_满三条立即封轮_不等超时():
    agg, sink, _ack = make()
    await agg.feed(msg("第一条"))
    await asyncio.sleep(0.01)
    await agg.feed(msg("第二条"))
    await asyncio.sleep(0.01)
    await agg.feed(msg("第三条"))
    await asyncio.sleep(0.01)
    assert len(sink.out) == 1  # 第 3 条到达即收口
    assert all(s in sink.out[0].text for s in ("第一条", "第二条", "第三条"))
    assert sink.out[0].merged_count == 3


async def test_第四条起新一轮_自己再开窗():
    agg, sink, ack = make()
    for i in range(4):
        await agg.feed(msg(f"第{i + 1}条"))
        await asyncio.sleep(0.01)
    assert len(sink.out) == 1  # 前 3 合一已发
    assert "第4条" not in sink.out[0].text
    await asyncio.sleep(0.08)  # 第 4 条的新窗超时
    assert len(sink.out) == 2
    assert sink.out[1].text == "第4条"
    assert sink.out[1].merged_count == 1
    # 新轮也有自己的开窗回执(收口提示已退役,全程只有开窗一条)
    assert ack.sent == ["收到消息,等你说完(0.06s)"] * 2


async def test_控制词先冲刷窗口再直通_不被合并埋掉():
    agg, sink, _ack = make(is_control=control)
    await agg.feed(msg("这个方案看着行"))
    await asyncio.sleep(0.01)
    await agg.feed(msg("先别急着发"))
    await asyncio.sleep(0.01)
    await agg.feed(msg("批准"))  # 控制词:冲刷 + 直通
    await asyncio.sleep(0.01)
    assert len(sink.out) == 2
    assert "这个方案看着行" in sink.out[0].text and "先别急着发" in sink.out[0].text
    assert sink.out[1].text == "批准"  # 独立下发,没被合并埋进拼接文本
    assert sink.out[1].merged_count == 1  # 直通:执行层照常回执


async def test_斜杠指令与纯数字同样直通():
    agg, sink, _ack = make(is_control=control)
    await agg.feed(msg("/切换"))
    await asyncio.sleep(0.01)
    await agg.feed(msg("2"))
    await asyncio.sleep(0.01)
    assert [m.text for m in sink.out] == ["/切换", "2"]  # 零延迟直通


async def test_窗口无控制谓词时_控制词当普通消息():
    """is_control 未注入(默认):一切消息入窗——谓词是装配期决策,不内建业务词表。"""
    agg, sink, _ack = make()
    await agg.feed(msg("批准"))
    await asyncio.sleep(0.01)
    assert sink.out == []


async def test_固定窗口不因后续消息滑动续期():
    agg, sink, _ack = make(window=0.08)
    await asyncio.sleep(0.0)
    await agg.feed(msg("首条"))
    await asyncio.sleep(0.05)  # 窗口过半
    await agg.feed(msg("半路补充"))  # 旧实现会续窗;固定窗口应仍按首条+0.08 收口
    await asyncio.sleep(0.05)  # 首条后 0.10s > 0.08s:应已收口
    assert len(sink.out) == 1
    assert "半路补充" in sink.out[0].text


async def test_单条消息超时自动下发():
    agg, sink, ack = make()
    await agg.feed(msg("就一句"))
    await asyncio.sleep(0.09)
    assert len(sink.out) == 1
    assert sink.out[0].text == "就一句"
    assert sink.out[0].merged_count == 1
    # 收口提示退役:全程只有开窗一条回执,开工确认归执行层
    assert ack.sent == ["收到消息,等你说完(0.06s)"]


async def test_附件与文本混合窗内合并():
    agg, sink, _ack = make()
    await agg.feed(msg(PLACEHOLDER, atts=("/a.png",)))
    await asyncio.sleep(0.02)
    await agg.feed(msg("这是门头照"))
    await asyncio.sleep(0.08)
    assert len(sink.out) == 1
    assert sink.out[0].attachments == ("/a.png",)
    assert "这是门头照" in sink.out[0].text
    assert PLACEHOLDER not in sink.out[0].text  # 占位文案被剔除


async def test_语音与附件连续发_封轮或超时合并():
    agg, sink, _ack = make()
    await agg.feed(msg("语音A", voice=True))
    await asyncio.sleep(0.01)
    await agg.feed(msg(PLACEHOLDER, atts=("/b.jpg",)))
    await asyncio.sleep(0.01)
    await agg.feed(msg("语音C", voice=True))  # 第 3 条:封轮
    await asyncio.sleep(0.01)
    assert len(sink.out) == 1
    assert sink.out[0].attachments == ("/b.jpg",)
    assert "语音A" in sink.out[0].text and "语音C" in sink.out[0].text


async def test_不同发送者互不干扰():
    agg, sink, _ack = make()
    await agg.feed(msg("u1的话", sender="u1"))
    await asyncio.sleep(0.01)
    await agg.feed(msg("u2的话", sender="u2"))
    await asyncio.sleep(0.09)  # 两窗独立超时
    assert len(sink.out) == 2
    assert {m.sender for m in sink.out} == {"u1", "u2"}


async def test_窗口置零禁用_全部直通():
    agg, sink, ack = make(window=0)
    await agg.feed(msg("第一条"))
    await asyncio.sleep(0.01)
    await agg.feed(msg("第二条"))
    assert [m.text for m in sink.out] == ["第一条", "第二条"]  # 直通不合并
    assert ack.sent == []
