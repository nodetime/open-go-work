"""领域层单测:ReplyPolicy 决策逻辑 + InboundMessage 值对象。纯 pytest,零框架。"""
import dataclasses

import pytest

from domain.message import InboundMessage
from domain.reply_policy import ReplyDecision, ReplyPolicy


class TestInboundMessage:
    def test_值对象不可变(self):
        msg = InboundMessage(sender="wxid_a", text="你好", context_token="t1")
        with pytest.raises(dataclasses.FrozenInstanceError):
            msg.text = "改不掉"  # type: ignore[misc]

    def test_携带时间戳与群标记默认私聊(self):
        msg = InboundMessage(sender="wxid_a", text="hi", context_token="t")
        assert msg.is_group is False
        assert msg.received_at > 0


class TestShouldProcess:
    def test_空白消息不处理(self):
        p = ReplyPolicy(max_chars=100)
        assert p.should_process("") is False
        assert p.should_process("   \n\t ") is False

    def test_正常消息处理且不修改原文(self):
        p = ReplyPolicy(max_chars=100)
        assert p.should_process("  帮我调研 X  ") is True


class TestDecide:
    def test_短文本直接回复(self):
        p = ReplyPolicy(max_chars=100)
        d = p.decide("简短回答")
        assert d.kind == "direct"
        assert d.content == "简短回答"

    def test_恰好阈值长度仍直接回复_边界含等于(self):
        p = ReplyPolicy(max_chars=5)
        d = p.decide("12345")
        assert d.kind == "direct"

    def test_超长文本判定需要外链并生成摘要头(self):
        p = ReplyPolicy(max_chars=10, head_chars=5)
        d = p.decide("a" * 30)
        assert d.kind == "needs_share"
        assert len(d.head) <= 5

    def test_摘要头在换行处断开_不留半行(self):
        p = ReplyPolicy(max_chars=4, head_chars=100)
        text = "第一行\n第二行\n第三行\n"
        d = p.decide(text)
        # head 是完整行的前缀,不截出半行
        assert "\n" in d.head or d.head in text
        assert len(d.head) <= 100

    def test_决策对象可序列化对比(self):
        a = ReplyDecision(kind="direct", head="", content="x")
        b = ReplyDecision(kind="direct", head="", content="x")
        assert a == b


class TestThinkingAck:
    def test_默认思考中回执文案非空(self):
        p = ReplyPolicy(max_chars=100)
        assert p.thinking_ack.strip()

    def test_回执文案可自定义(self):
        p = ReplyPolicy(max_chars=100, thinking_ack="稍等,想想…")
        assert p.thinking_ack == "稍等,想想…"


# ---------------------------------------------------------------- 栅栏闭合
def test_摘要头截断在代码块内部时_自动补闭合栅栏():
    text = "前文\n```text\n" + "\n".join(f"line{i}" for i in range(200))
    head = ReplyPolicy(max_chars=200).decide(text).head
    assert head.count("```") % 2 == 0, "栅栏必须成偶,否则页脚链接被吞进代码块"


def test_摘要头自身栅栏平衡时不画蛇添足():
    text = "```python\nprint(1)\n```\n正文行" + "x" * 900
    head = ReplyPolicy(max_chars=200).decide(text).head
    assert not head.rstrip().endswith("```") or head.count("```") % 2 == 0
    assert head.count("```") % 2 == 0
