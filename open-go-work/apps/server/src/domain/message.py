"""领域值对象:入站微信消息。纯 Python,不认识任何框架与 SDK。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

FEISHU_SENDER_PREFIX = "feishu:"
DINGTALK_SENDER_PREFIX = "dingtalk:"
#: 非微信渠道的会话键前缀;微信 sender 是 iLink 给的裸 ID,没有前缀
CHANNEL_PREFIXES = {"feishu": FEISHU_SENDER_PREFIX, "dingtalk": DINGTALK_SENDER_PREFIX}


def channel_of_sender(sender: str) -> str:
    """会话号所属渠道:飞书 feishu:<chat_id>、钉钉 dingtalk:<u|g>:<id>,其余一律是微信 sender。"""
    for channel, prefix in CHANNEL_PREFIXES.items():
        if sender.startswith(prefix):
            return channel
    return "ilink"


@dataclass(frozen=True, slots=True)
class InboundMessage:
    """一条进入系统的用户消息(已由基础设施层从 SDK 适配为领域语言)。"""

    sender: str
    text: str
    context_token: str
    sender_name: str = ""  # 备注名(通讯录),无备注时为空
    received_at: float = field(default_factory=time.time)
    is_group: bool = False
    group_id: str | None = None
    is_voice: bool = False  # 语音消息:text 为微信自带转写文本
    attachments: tuple[str, ...] = ()  # 图片/文件落盘路径(绝对路径,CC 可 Read)
    merged_count: int = 1  # 聚合窗并入了几条(1=单条/直通);开工回执按此报"收齐"
    trace_id: str = ""  # 轮 trace(T2):桥线程生成,消费侧接管 contextvar
    channel: str = "ilink"  # 来源渠道:ilink(微信)| feishu | dingtalk;回复器按它分发,缺省保持老行为
    chat_title: str = ""  # 群名/会话标题(渠道给得出才有),IM 页显示用
