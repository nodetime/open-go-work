"""控制面能力隧道:白名单、密钥注入不外泄、SSE 分块顺序、并发上限、节点状态闸门、断线清理。"""
from __future__ import annotations

import asyncio
import base64
import json
import threading
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.testclient import WebSocketTestSession
from test_open_workd_server import (
    Env,
    FakeClock,
    FakeMonotonic,
    hello_params,
    rpc,
)

from config import Settings
from infrastructure.db import make_engine
from modules.open_workd import (
    HttpxTunnelUpstream,
    OpenWorkdService,
    SqliteOpenWorkdStore,
    TunnelService,
    TunnelTargets,
    open_workd_router,
)
from modules.open_workd.domain.ports import TunnelUpstreamError
from modules.open_workd.domain.tunnel import TUNNEL_MAX_CONCURRENT_STREAMS

GATEWAY_URL = "http://gateway.test:4600"
APPROVALS_URL = "http://approvals.test:8300"
GATEWAY_KEY = "sk-real-gateway-key"
BRIDGE_TOKEN = "real-bridge-token"
NODE_FORGED_KEY = "sk-node-forged"
WAIT_SECONDS = 5.0


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


@dataclass
class Recorded:
    method: str
    url: str
    headers: dict[str, str]
    body: bytes


@dataclass
class FakeResponse:
    status: int = 200
    headers: dict[str, str] = field(default_factory=lambda: {"content-type": "text/event-stream"})
    parts: list[bytes] = field(default_factory=list)
    # True:产完 parts 后不结束(模拟长流);fail:产完 parts 后抛上游错误
    hang: bool = False
    fail: bool = False
    closed: threading.Event = field(default_factory=threading.Event)

    async def _iterate(self) -> AsyncIterator[bytes]:
        for part in self.parts:
            yield part
        if self.fail:
            raise TunnelUpstreamError("boom")
        if self.hang:
            await asyncio.Event().wait()

    def chunks(self) -> AsyncIterator[bytes]:
        return self._iterate()

    async def aclose(self) -> None:
        self.closed.set()


class FakeUpstream:
    def __init__(self) -> None:
        self.requests: list[Recorded] = []
        self.responses: list[FakeResponse] = []
        self.default = FakeResponse(parts=[b"ok"])
        self.unreachable = False

    async def send(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes
    ) -> FakeResponse:
        if self.unreachable:
            raise TunnelUpstreamError("unreachable")
        self.requests.append(Recorded(method, url, dict(headers), body))
        return self.responses.pop(0) if self.responses else self.default


@dataclass
class TunnelEnv:
    env: Env
    upstream: FakeUpstream


@pytest.fixture()
def tenv(tmp_path: Path) -> Iterator[TunnelEnv]:
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    clock = FakeClock()
    store = SqliteOpenWorkdStore(engine)
    upstream = FakeUpstream()
    targets = TunnelTargets(
        gateway_base_url=lambda: GATEWAY_URL,
        gateway_key=lambda: GATEWAY_KEY,
        approvals_base_url=lambda: APPROVALS_URL,
        bridge_token=lambda: BRIDGE_TOKEN,
    )
    service = OpenWorkdService(
        store, clock=clock, assess_timeout=2.0, tunnel=TunnelService(store, upstream, targets)
    )
    app = FastAPI()
    app.include_router(open_workd_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.open_workd = service
    with TestClient(app) as client:
        yield TunnelEnv(Env(client, service, engine, clock, FakeMonotonic()), upstream)


def tunnel_params(
    stream_id: str = "s1",
    target: str = "gateway",
    method: str = "POST",
    path: str = "/v1/messages",
    headers: dict[str, str] | None = None,
    body: bytes = b"{}",
) -> dict[str, Any]:
    return {
        "stream_id": stream_id,
        "target": target,
        "method": method,
        "path": path,
        "headers": headers or {},
        "body_base64": b64(body),
    }


def call(ws: WebSocketTestSession, request_id: str, **kwargs: Any) -> None:
    ws.send_json(
        {"jsonrpc": "2.0", "id": request_id, "method": "tunnel.request",
         "params": tunnel_params(**kwargs)}
    )


@dataclass
class Collected:
    reply: dict[str, Any]
    chunks: list[dict[str, Any]]
    end: dict[str, Any]
    frames: list[dict[str, Any]]

    @property
    def body(self) -> bytes:
        return b"".join(base64.b64decode(c["data_base64"]) for c in self.chunks)


def collect(ws: WebSocketTestSession, request_id: str) -> Collected:
    """读到该请求的应答与对应流的 tunnel.end 为止,沿途帧原样保留。"""
    frames: list[dict[str, Any]] = []
    reply: dict[str, Any] | None = None
    chunks: list[dict[str, Any]] = []
    while True:
        frame = ws.receive_json()
        frames.append(frame)
        if frame.get("id") == request_id:
            reply = frame
        elif frame.get("method") == "tunnel.chunk":
            chunks.append(frame["params"])
        elif frame.get("method") == "tunnel.end":
            assert reply is not None
            return Collected(reply, chunks, frame["params"], frames)


def wait_until(condition: Any) -> bool:
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return False


def hello(ws: WebSocketTestSession) -> None:
    assert rpc(ws, "h", "node.hello", hello_params())["result"]["accepted"] is True


# ------------------------------------------------------------ 转发与密钥注入
def test_should_inject_gateway_key_and_drop_node_credentials_when_forwarding_to_gateway(
    tenv: TunnelEnv,
) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", headers={
            "authorization": f"Bearer {NODE_FORGED_KEY}",
            "X-Api-Key": NODE_FORGED_KEY,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }, body=b'{"model":"m"}')
        collect(ws, "r1")
    sent = tenv.upstream.requests[0]
    assert sent.headers["authorization"] == f"Bearer {GATEWAY_KEY}"
    assert sent.headers["x-api-key"] == GATEWAY_KEY
    assert NODE_FORGED_KEY not in json.dumps(sent.headers)
    assert sent.headers["anthropic-version"] == "2023-06-01"
    assert (sent.method, sent.url, sent.body) == (
        "POST", f"{GATEWAY_URL}/v1/messages", b'{"model":"m"}')


def test_should_not_expose_real_credentials_when_frames_reach_node(tenv: TunnelEnv) -> None:
    tenv.upstream.default = FakeResponse(parts=[b"data: hi\n\n"])
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1")
        got = collect(ws, "r1")
    wire = json.dumps(got.frames)
    assert GATEWAY_KEY not in wire
    assert BRIDGE_TOKEN not in wire


def test_should_inject_bridge_token_and_drop_node_one_when_forwarding_to_approvals(
    tenv: TunnelEnv,
) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", target="approvals", path="/api/internal/approvals",
             headers={"X-Bridge-Token": "forged", "content-type": "application/json"})
        collect(ws, "r1")
    sent = tenv.upstream.requests[0]
    assert sent.headers["x-bridge-token"] == BRIDGE_TOKEN
    assert "forged" not in json.dumps(sent.headers)
    assert sent.url == f"{APPROVALS_URL}/api/internal/approvals"


def test_should_forward_query_string_when_path_has_one(tenv: TunnelEnv) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", path="/v1/messages?beta=true")
        collect(ws, "r1")
    assert tenv.upstream.requests[0].url == f"{GATEWAY_URL}/v1/messages?beta=true"


def test_should_forward_verdict_long_poll_path_when_approvals_get(tenv: TunnelEnv) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", target="approvals", method="GET",
             path="/api/internal/approvals/12/verdict?wait=105")
        collect(ws, "r1")
    assert tenv.upstream.requests[0].url.endswith("/api/internal/approvals/12/verdict?wait=105")


# ------------------------------------------------------------ 白名单
@pytest.mark.parametrize(
    ("target", "method", "path"),
    [
        ("gateway", "POST", "/v1/chat/completions"),
        ("gateway", "POST", "/key/generate"),
        ("gateway", "GET", "/v1/messages"),
        ("gateway", "POST", "/v1/messages/count_tokens/extra"),
        ("gateway", "POST", "/v1/messages/../key/list"),
        ("gateway", "POST", "/v1/messages\n"),
        ("approvals", "GET", "/api/internal/approvals/1/verdict\n"),
        ("gateway", "POST", "/api/internal/approvals"),
        ("approvals", "POST", "/v1/messages"),
        ("approvals", "GET", "/api/internal/approvals"),
        ("approvals", "GET", "/api/internal/approvals/x/verdict"),
        ("approvals", "POST", "/api/approvals/1/decide"),
    ],
)
def test_should_return_403_without_calling_upstream_when_path_not_whitelisted(
    tenv: TunnelEnv, target: str, method: str, path: str
) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", target=target, method=method, path=path)
        got = collect(ws, "r1")
    assert got.reply["result"]["status"] == 403
    assert tenv.upstream.requests == []


@pytest.mark.parametrize(
    ("method", "path"),
    [("POST", "/v1/messages"), ("POST", "/v1/messages/count_tokens"), ("GET", "/v1/models")],
)
def test_should_forward_when_gateway_path_whitelisted(
    tenv: TunnelEnv, method: str, path: str
) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", method=method, path=path)
        got = collect(ws, "r1")
    assert got.reply["result"]["status"] == 200


# ------------------------------------------------------------ SSE 与流
def test_should_relay_chunks_in_order_when_upstream_streams(tenv: TunnelEnv) -> None:
    tenv.upstream.default = FakeResponse(parts=[b"event: a\n\n", b"event: b\n\n", b"event: c\n\n"])
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", stream_id="sse")
        got = collect(ws, "r1")
    assert [c["seq"] for c in got.chunks] == [0, 1, 2]
    assert got.body == b"event: a\n\nevent: b\n\nevent: c\n\n"
    assert got.end == {"stream_id": "sse"}
    # 应答先于任何分块
    assert got.frames[0]["id"] == "r1"


def test_should_end_with_error_when_upstream_fails_mid_stream(tenv: TunnelEnv) -> None:
    tenv.upstream.default = FakeResponse(parts=[b"partial"], fail=True)
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", stream_id="bad")
        got = collect(ws, "r1")
    assert got.body == b"partial"
    assert got.end["error"] == "upstream_error"


def test_should_strip_length_and_encoding_headers_when_relaying_response(tenv: TunnelEnv) -> None:
    tenv.upstream.default = FakeResponse(
        headers={"content-type": "application/json", "content-length": "2",
                 "content-encoding": "gzip", "x-request-id": "abc"},
        parts=[b"{}"],
    )
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1")
        got = collect(ws, "r1")
    assert got.reply["result"]["headers"] == {
        "content-type": "application/json", "x-request-id": "abc"}


def test_should_return_502_when_upstream_unreachable(tenv: TunnelEnv) -> None:
    tenv.upstream.unreachable = True
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1")
        got = collect(ws, "r1")
    assert got.reply["result"]["status"] == 502


# ------------------------------------------------------------ 并发上限
def test_should_return_429_when_ninth_concurrent_stream_opens(tenv: TunnelEnv) -> None:
    tenv.upstream.default = FakeResponse(parts=[b"x"], hang=True)
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        for index in range(TUNNEL_MAX_CONCURRENT_STREAMS):
            call(ws, f"r{index}", stream_id=f"s{index}")
        statuses: dict[str, int] = {}
        while len(statuses) < TUNNEL_MAX_CONCURRENT_STREAMS:
            frame = ws.receive_json()
            if "result" in frame and "status" in frame["result"]:
                statuses[frame["id"]] = frame["result"]["status"]
        call(ws, "over", stream_id="over")
        got = collect(ws, "over")
    assert set(statuses.values()) == {200}
    assert got.reply["result"]["status"] == 429


def test_should_free_slot_when_stream_finishes(tenv: TunnelEnv) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        for index in range(TUNNEL_MAX_CONCURRENT_STREAMS + 2):
            call(ws, f"r{index}", stream_id=f"s{index}")
            assert collect(ws, f"r{index}").reply["result"]["status"] == 200


def test_should_return_409_when_stream_id_already_active(tenv: TunnelEnv) -> None:
    tenv.upstream.default = FakeResponse(parts=[b"x"], hang=True)
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "a", stream_id="dup")
        assert ws.receive_json()["id"] == "a"
        call(ws, "b", stream_id="dup")
        got = collect(ws, "b")
    assert got.reply["result"]["status"] == 409


# ------------------------------------------------------------ 节点状态闸门
@pytest.mark.parametrize("state", ["waiting", "disabled"])
def test_should_return_403_when_node_state_blocks_tunnel(tenv: TunnelEnv, state: str) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        tenv.env.service._store.set_state(node.node_id, state)
        call(ws, "r1")
        got = collect(ws, "r1")
    assert got.reply["result"]["status"] == 403
    assert tenv.upstream.requests == []


def test_should_return_403_when_node_revoked(tenv: TunnelEnv) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        tenv.env.service._store.mark_revoked(node.node_id, tenv.env.clock.now)
        call(ws, "r1")
        got = collect(ws, "r1")
    assert got.reply["result"]["status"] == 403
    assert tenv.upstream.requests == []


def test_should_reject_tunnel_request_when_hello_not_done(tenv: TunnelEnv) -> None:
    node = tenv.env.enroll()
    with tenv.env.online(node) as ws:
        call(ws, "r1")
        reply = ws.receive_json()
    assert reply["error"]["code"] == -32600
    assert tenv.upstream.requests == []


def test_should_return_invalid_params_when_tunnel_params_malformed(tenv: TunnelEnv) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        reply = rpc(ws, "r1", "tunnel.request", {"stream_id": "s"})
    assert reply["error"]["code"] == -32602


# ------------------------------------------------------------ 断线清理
def test_should_cancel_upstream_when_link_drops_mid_stream(tenv: TunnelEnv) -> None:
    response = FakeResponse(parts=[b"first"], hang=True)
    tenv.upstream.default = response
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        call(ws, "r1", stream_id="live")
        while ws.receive_json().get("method") != "tunnel.chunk":
            pass
    assert response.closed.wait(WAIT_SECONDS)
    service = tenv.env.service
    assert wait_until(lambda: service._sessions._tunnel is not None
                      and service._sessions._tunnel.active_count(node.node_id) == 0)


# ------------------------------------------------------------ httpx 上游适配器
async def _sse_body() -> AsyncIterator[bytes]:
    for part in (b"data: 1\n\n", b"data: 2\n\n"):
        yield part


async def test_should_stream_body_chunks_in_order_when_httpx_upstream_responds() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == GATEWAY_KEY
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=_sse_body())

    upstream = HttpxTunnelUpstream(httpx.MockTransport(handler))
    response = await upstream.send(
        "POST", f"{GATEWAY_URL}/v1/messages", {"x-api-key": GATEWAY_KEY}, b"{}")
    try:
        received = [chunk async for chunk in response.chunks()]
    finally:
        await response.aclose()
    assert (response.status, received) == (200, [b"data: 1\n\n", b"data: 2\n\n"])


async def test_should_raise_upstream_error_when_httpx_cannot_connect() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    upstream = HttpxTunnelUpstream(httpx.MockTransport(handler))
    with pytest.raises(TunnelUpstreamError):
        await upstream.send("GET", f"{GATEWAY_URL}/v1/models", {}, b"")


# ------------------------------------------------------------ tunnel.cancel
def cancel(ws: WebSocketTestSession, stream_id: str) -> None:
    ws.send_json({"jsonrpc": "2.0", "method": "tunnel.cancel", "params": {"stream_id": stream_id}})


def test_should_close_upstream_and_free_slot_when_node_cancels_stream(tenv: TunnelEnv) -> None:
    response = FakeResponse(parts=[b"first"], hang=True)
    tenv.upstream.default = response
    node = tenv.env.enroll()
    tunnel = tenv.env.service._sessions._tunnel
    assert tunnel is not None
    with tenv.env.live(node) as ws:
        call(ws, "r1", stream_id="live")
        while ws.receive_json().get("method") != "tunnel.chunk":
            pass
        assert tunnel.active_count(node.node_id) == 1
        cancel(ws, "live")
        assert response.closed.wait(WAIT_SECONDS)
        assert wait_until(lambda: tunnel.active_count(node.node_id) == 0)


def test_should_ignore_cancel_when_stream_unknown(tenv: TunnelEnv) -> None:
    node = tenv.env.enroll()
    with tenv.env.live(node) as ws:
        cancel(ws, "nope")
        call(ws, "r1")
        assert collect(ws, "r1").reply["result"]["status"] == 200


def test_should_not_cancel_other_nodes_stream_when_stream_id_matches(tenv: TunnelEnv) -> None:
    response = FakeResponse(parts=[b"first"], hang=True)
    tenv.upstream.default = response
    owner = tenv.env.enroll("owner")
    other = tenv.env.enroll("other")
    with tenv.env.live(owner) as owner_ws:
        call(owner_ws, "r1", stream_id="shared")
        while owner_ws.receive_json().get("method") != "tunnel.chunk":
            pass
        with tenv.env.live(other) as other_ws:
            cancel(other_ws, "shared")
            # 同一连接上的后续 RPC 返回,说明取消通知已被处理
            assert rpc(other_ws, "h2", "node.hello", hello_params())["result"]["accepted"]
        assert not response.closed.is_set()
