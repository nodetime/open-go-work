"""贯穿主链路:飞书事件 -> 入站服务 -> ProcessMessage -> 路由回复器 -> 飞书传输层。
CC 用假的,飞书 SDK 用假传输;其余(解析/授权/去重/路由/回执)全是真实代码。"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from test_process_message import FakeLedger, make_use_case

from application.ledgered_replier import LedgeredReplier
from application.routing_replier import RoutingReplier
from domain.message import InboundMessage
from modules.feishu.application.inbound_service import FeishuInboundService
from modules.feishu.application.replier import FeishuReplier


class DeliveryLedger(FakeLedger):
    """多一个交付回执端口:验证回执按飞书渠道落账。"""

    def __init__(self) -> None:
        super().__init__()
        self.deliveries: list[dict[str, Any]] = []

    def add_delivery(
        self, record_id: Any, *, channel: str, status: str, detail: str = "", source: str = "reply"
    ) -> None:
        self.deliveries.append({"channel": channel, "status": status, "source": source})


BOT = "ou_bot"


class FakeTransport:
    def __init__(self) -> None:
        self.replies: list[tuple[str, str]] = []
        self.reactions: list[str] = []
        self.removed: list[str] = []

    def bot_open_id(self) -> str:
        return BOT

    def reply(self, message_id: str, text: str) -> None:
        self.replies.append((message_id, text))

    def add_reaction(self, message_id: str, emoji: str) -> str | None:
        self.reactions.append(message_id)
        return "rid"

    def remove_reaction(self, message_id: str, reaction_id: str) -> None:
        self.removed.append(message_id)

    def download(self, message_id: str, kind: str, key: str) -> bytes | None:
        return b"\x89PNG\r\n" + b"x" * 8


def _event(text: str, *, mid: str = "om_1") -> dict[str, Any]:
    return {
        "sender": {"sender_id": {"open_id": "ou_u1"}, "sender_type": "user"},
        "message": {
            "message_id": mid,
            "chat_id": "oc_g",
            "chat_type": "group",
            "message_type": "text",
            "content": json.dumps({"text": f"@_user_1 {text}"}, ensure_ascii=False),
            "mentions": [{"key": "@_user_1", "id": {"open_id": BOT}, "name": "bot"}],
        },
    }


async def test_should_round_trip_a_group_message_through_the_real_pipeline(tmp_path: Path) -> None:
    from datetime import UTC, datetime

    from modules.feishu.domain.binding import FeishuBinding
    from modules.feishu.domain.policy import GroupScope

    transport = FakeTransport()
    binding = FeishuBinding(
        id=1,
        app_id="cli",
        app_secret="s",
        brand="feishu",
        owner_open_id="ou_o",
        bot_open_id=BOT,
        tenant_id=None,
        owner_user_id=None,
        group_scope=GroupScope.everyone,
        allowlist=(),
        created_at=datetime.now(UTC),
    )
    inbox: list[InboundMessage] = []
    inbound = FeishuInboundService(
        get_binding=lambda: binding,
        get_transport=lambda: transport,
        emit=inbox.append,
        claim_ownership=lambda s, t, o: None,
        upload_root=tmp_path / "up",
        clock=lambda: 1.0,
    )
    assert await inbound.handle(_event("你好")) == "emitted"
    msg = inbox[0]

    delivery_ledger = DeliveryLedger()
    uc, _fake_replier, _claude, _sharer, _ledger, _projects = make_use_case()
    router = RoutingReplier(
        {
            "feishu": LedgeredReplier(FeishuReplier(lambda: transport), delivery_ledger),
        }
    )
    uc._replier = router  # type: ignore[attr-defined]  # 换成真实的路由回复器
    outcome = await asyncio.wait_for(uc.execute(msg), timeout=5)

    assert outcome == "replied"
    assert transport.replies, "AI 的回复应当回到飞书原消息下"
    assert all(mid == "om_1" for mid, _ in transport.replies)
    assert transport.removed == transport.reactions  # 「处理中」表情发出后必须撤掉
    assert delivery_ledger.deliveries and {d["channel"] for d in delivery_ledger.deliveries} == {
        "feishu"
    }
    assert all(d["status"] == "sent" for d in delivery_ledger.deliveries)
