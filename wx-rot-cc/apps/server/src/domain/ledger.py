"""领域值对象:消息流水记录(入站/出站)。纯 Python。"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class MessageRecord:
    """一条消息流水的投影:方向、发送者、全文、终态、与入站的关联。"""

    direction: str  # "in" | "out"
    sender: str
    text: str
    status: str  # "replied" | "failed"
    sender_name: str = ""  # 发送者备注名(in 记录来自通讯录,out 跟随触发消息)
    duration_sec: float = 0.0
    detail: str = ""
    in_reply_to: int | None = None  # out 记录指向触发它的 in 记录 id
    record_id: int | None = None  # 仓储填充
    created_at: datetime | None = None  # 仓储填充

    def __post_init__(self) -> None:
        assert self.direction in ("in", "out"), f"未知方向: {self.direction}"


@dataclass(frozen=True, slots=True)
class MessageDelivery:
    """一次 IM 投递的回执:哪个渠道、结果、何时。纯事实,由发送出口程序落账。

    模型(AI)永远不产生这个对象——它在 claude 调用链之外,物理隔离。
    """

    channel: str  # "ilink" | "feishu" | "wecom" | "dingtalk"
    status: str  # "sent" | "failed"
    record_id: int | None = None  # 关联出站流水;api_push 类孤儿交付为空
    detail: str = ""  # 渠道回执摘要 / 错误(截 200)
    source: str = "reply"  # reply | api_push:排查时定位触发来源
    delivered_at: datetime | None = None
    id: int | None = None  # 仓储填充

    def __post_init__(self) -> None:
        assert self.channel, "channel 不能为空"
        assert self.status in ("sent", "failed"), f"未知交付状态: {self.status}"


def interrupted_prompts(
    records: list["MessageRecord"], now: datetime,
    *, min_age_sec: float = 60.0, max_age_sec: float = 1800.0,
) -> list["MessageRecord"]:
    """启动补告筛选(ADR 复盘:重启杀轮诱发重发):入站 pending 且停摆
    在合理窗口内的——上一进程被重启杀掉处理的消息。用户端表现为
    "发出去没下文",不主动告知会诱发一遍遍重发(时间线堆同文)。

    窗口:60s 下限防误伤刚到的;30min 上限防重启风暴后狂轰旧账。
    created_at 为 naive UTC(库内纪律)。
    """
    from datetime import UTC as _UTC

    out: list[MessageRecord] = []
    for m in records:
        if m.direction != "in" or m.status != "pending" or m.created_at is None:
            continue
        age = (now.replace(tzinfo=_UTC) - m.created_at.replace(tzinfo=_UTC)).total_seconds()
        if min_age_sec <= age <= max_age_sec:
            out.append(m)
    return out
