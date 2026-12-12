"""钉钉 Stream 网关:回调立即 ack、业务异步处理、可真正停止、异常有状态。用假 Stream 客户端。"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from domain.message import InboundMessage  # noqa: F401  (保证包可导入)
from modules.dingtalk.domain.binding import DingtalkBinding
from modules.dingtalk.domain.policy import GroupScope
from modules.dingtalk.infrastructure.gateway import (
    STATE_CONNECTED,
    STATE_ERROR,
    STATE_STOPPED,
    DingtalkGateway,
)

TOPIC = "/v1.0/im/bot/messages/get"


def binding(client_id: str = "dingbot") -> DingtalkBinding:
    from datetime import UTC, datetime

    return DingtalkBinding(
        id=1,
        client_id=client_id,
        client_secret="s",
        tenant_id=None,
        owner_user_id=None,
        group_scope=GroupScope.everyone,
        allowlist=(),
        created_at=datetime.now(UTC),
    )


class FakeStream:
    def __init__(self, client_id: str, secret: str, fail: Exception | None = None) -> None:
        self.client_id, self.secret = client_id, secret
        self.handlers: dict[str, Any] = {}
        self.websocket: object | None = None
        self.stopped = asyncio.Event()
        self.stop_calls = 0
        self.fail = fail

    def register_callback_handler(self, topic: str, handler: Any) -> None:
        self.handlers[topic] = handler

    async def start(self) -> None:
        if self.fail:
            raise self.fail
        self.websocket = object()  # 连上了
        await self.stopped.wait()
        self.websocket = None

    async def stop(self) -> None:
        self.stop_calls += 1
        self.stopped.set()


class Callback:
    def __init__(self, data: Any) -> None:
        self.data = data


def make_gateway(
    handled: list[dict[str, Any]], made: list[FakeStream], fail: Exception | None = None
):
    async def handler(data: dict[str, Any]) -> str:
        handled.append(data)
        return "emitted"

    def factory(cid: str, secret: str) -> FakeStream:
        s = FakeStream(cid, secret, fail)
        made.append(s)
        return s

    return DingtalkGateway(handler=handler, stream_factory=factory)


async def settle(cond, tries: int = 200) -> None:
    for _ in range(tries):
        if cond():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition not met")


async def test_should_register_bot_topic_and_reach_connected_state() -> None:
    handled: list = []
    made: list[FakeStream] = []
    gw = make_gateway(handled, made)
    transport = await gw.start(binding())
    assert transport is gw.transport()
    await settle(lambda: gw.state == STATE_CONNECTED)
    assert TOPIC in made[0].handlers and (made[0].client_id, made[0].secret) == ("dingbot", "s")
    await gw.stop()


async def test_should_ack_immediately_and_process_in_the_background() -> None:
    handled: list = []
    release = asyncio.Event()
    made: list[FakeStream] = []

    async def slow_handler(data: dict[str, Any]) -> str:
        await release.wait()
        handled.append(data)
        return "emitted"

    gw = DingtalkGateway(
        handler=slow_handler, stream_factory=lambda c, s: made.append(FakeStream(c, s)) or made[-1]
    )
    await gw.start(binding())
    await settle(lambda: gw.state == STATE_CONNECTED)
    code, text = await made[0].handlers[TOPIC].process(Callback({"msgId": "m1"}))
    assert (code, text) == (200, "OK")  # 业务还卡着,ack 已回:钉钉不会因超时重投
    assert handled == []
    release.set()
    await settle(lambda: handled == [{"msgId": "m1"}])
    await gw.stop()


async def test_should_accept_json_string_payloads() -> None:
    handled: list = []
    made: list[FakeStream] = []
    gw = make_gateway(handled, made)
    await gw.start(binding())
    await settle(lambda: gw.state == STATE_CONNECTED)
    await made[0].handlers[TOPIC].process(Callback(json.dumps({"msgId": "m2"})))
    await settle(lambda: handled == [{"msgId": "m2"}])
    await gw.stop()


async def test_should_still_ack_and_survive_when_payload_is_garbage_or_handler_crashes() -> None:
    made: list[FakeStream] = []

    async def crashing(data: dict[str, Any]) -> str:
        raise RuntimeError("boom")

    gw = DingtalkGateway(
        handler=crashing, stream_factory=lambda c, s: made.append(FakeStream(c, s)) or made[-1]
    )
    await gw.start(binding())
    await settle(lambda: gw.state == STATE_CONNECTED)
    h = made[0].handlers[TOPIC]
    assert (await h.process(Callback("not json")))[0] == 200
    assert (await h.process(Callback({"msgId": "x"})))[0] == 200
    await asyncio.sleep(0.02)
    assert gw.state == STATE_CONNECTED  # 单条处理崩了不影响连接
    await gw.stop()


async def test_should_stop_for_real_and_drop_the_transport() -> None:
    handled: list = []
    made: list[FakeStream] = []
    gw = make_gateway(handled, made)
    await gw.start(binding())
    await settle(lambda: gw.state == STATE_CONNECTED)
    await gw.stop()
    assert made[0].stop_calls == 1 and gw.state == STATE_STOPPED and gw.transport() is None


async def test_should_replace_the_previous_connection_on_restart() -> None:
    handled: list = []
    made: list[FakeStream] = []
    gw = make_gateway(handled, made)
    await gw.start(binding("a"))
    await gw.start(binding("b"))
    assert [m.client_id for m in made] == ["a", "b"] and made[0].stop_calls == 1
    await settle(lambda: gw.state == STATE_CONNECTED)
    await gw.stop()


async def test_should_report_error_state_with_reason_when_stream_fails() -> None:
    handled: list = []
    made: list[FakeStream] = []
    gw = make_gateway(handled, made, fail=RuntimeError("invalid clientSecret"))
    await gw.start(binding())
    await settle(lambda: gw.state == STATE_ERROR)
    assert "invalid clientSecret" in gw.last_error
    assert gw.transport() is None  # 连不上就不对外提供出站能力,免得回复静默失败
    await gw.stop()
    assert gw.state == STATE_STOPPED


async def test_should_drop_late_messages_after_stop() -> None:
    handled: list = []
    made: list[FakeStream] = []
    gw = make_gateway(handled, made)
    await gw.start(binding())
    await settle(lambda: gw.state == STATE_CONNECTED)
    handler = made[0].handlers[TOPIC]
    await gw.stop()
    code, _ = await handler.process(Callback({"msgId": "late"}))
    await asyncio.sleep(0.02)
    assert code == 200 and handled == []  # 解绑后迟到的回调只 ack 不处理
