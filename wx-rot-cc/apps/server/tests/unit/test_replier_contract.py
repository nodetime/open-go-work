"""Replier 端口契约套件(L3 锁行为):任何回复通道实现,过同一套才算可替换。

三层架构锁的第三层:AST 锁 import 方向,mypy 锁参数形状,本套件锁行为契约。
新增渠道(飞书/企微)时:在 infrastructure 实现后往 IMPLEMENTATIONS 加一行
工厂——契约绿灯 = 满足 ADR-010 的「整层可替换」判据。
"""
import pytest

from domain.message import InboundMessage


class _RecordingBot:
    """替身网关:记录 markdown/typing 调用,可注入失败。"""

    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple] = []
        self.fail = fail

    def send_markdown(self, to: str, text: str, context_token=None) -> None:
        self.calls.append(("md", to, text, context_token))
        if self.fail:
            raise RuntimeError("网关超时")

    def send_typing(self, to: str, context_token=None) -> None:
        self.calls.append(("typing", to, context_token))


class _FakeBridge:
    def __init__(self, bot) -> None:
        self._bot = bot

    def require_bot(self):
        return self._bot


def _ilink(fail: bool = False):
    from infrastructure.ilink_bridge import IlinkReplier
    bot = _RecordingBot(fail=fail)
    return IlinkReplier(_FakeBridge(bot)), bot


# 在此注册契约受测实现:(名字, 工厂(fail)->(replier, 替身网关))。新渠道加一行。
IMPLEMENTATIONS = [("ilink", _ilink)]
NAMES = [n for n, _ in IMPLEMENTATIONS]


def msg() -> InboundMessage:
    return InboundMessage(sender="wxid_a", text="q", context_token="ctx-9")


@pytest.mark.parametrize("name", NAMES)
async def test_回复透传原文与目标_不篡改(name):
    r, bot = dict(IMPLEMENTATIONS)[name]()
    await r.reply(msg(), "答案原文")
    assert ("md", "wxid_a", "答案原文", "ctx-9") in bot.calls


@pytest.mark.parametrize("name", NAMES)
async def test_打字通知可达且不炸(name):
    r, bot = dict(IMPLEMENTATIONS)[name]()
    await r.typing(msg())
    assert any(c[0] == "typing" for c in bot.calls)


@pytest.mark.parametrize("name", NAMES)
async def test_渠道身份自报_非空(name):
    r, _ = dict(IMPLEMENTATIONS)[name]()
    assert r.channel


@pytest.mark.parametrize("name", NAMES)
async def test_发送失败异常上抛_由调用方归failed(name):
    r, _ = dict(IMPLEMENTATIONS)[name](fail=True)
    with pytest.raises(RuntimeError, match="网关超时"):
        await r.reply(msg(), "答案")
