"""单测:Bridge._on_message 把 SDK 消息适配为领域值对象(文本/语音)。

语音走微信自带转写文本(SDK 的 .text 对 VOICE 返回 ASR 文本),
无转写的语音与图片/文件等非文本消息一律忽略。
"""
import asyncio
from types import SimpleNamespace

from config import Settings
from infrastructure.ilink_bridge import Bridge


def make_bridge() -> Bridge:
    return Bridge(Settings(), asyncio.get_running_loop())


def sdk_msg(**kw) -> SimpleNamespace:
    base = dict(
        is_text=True,
        is_voice=False,
        text="你好",
        from_user="wxid_a",
        context_token="tok-1",
        raw_message={},
    )
    base.update(kw)
    return SimpleNamespace(**base)


async def test_文本消息正常放行():
    b = make_bridge()
    b._on_message(sdk_msg(text="帮我调研 X"))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 1
    msg = b.queue.get_nowait()
    assert msg.text == "帮我调研 X"
    assert msg.is_voice is False


async def test_语音消息用微信转写文本进入队列():
    b = make_bridge()
    b._on_message(sdk_msg(is_text=False, is_voice=True, text="明天天气怎么样"))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 1
    msg = b.queue.get_nowait()
    assert msg.text == "明天天气怎么样"
    assert msg.is_voice is True


async def test_无转写语音被忽略():
    b = make_bridge()
    b._on_message(sdk_msg(is_text=False, is_voice=True, text=None))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 0


async def test_图片等非文本消息被忽略():
    b = make_bridge()
    b._on_message(sdk_msg(is_text=False, is_voice=False, text=None))
    await asyncio.sleep(0)
    assert b.queue.qsize() == 0
