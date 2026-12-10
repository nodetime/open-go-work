"""open-workd 控制面:启动令牌、注册、ed25519 握手、JSON-RPC 循环、连接注册表、评估接口。

TestClient 必须用 with 形态:整个用例共享一个事件循环,
连接注册表里的锁/future 才不会跨循环。节点由 cryptography 生成的密钥对充当。
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
from open_workd_fakes import FakeRegistry
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from config import Settings
from infrastructure.db import make_engine
from modules.open_workd import OpenWorkdService, SqliteOpenWorkdStore, open_workd_router
from modules.open_workd.application.node_session import NodeSessionHandler, SessionConfig
from modules.open_workd.application.remote_process import NodeTransport, RemoteProcess
from modules.open_workd.application.stream_ack import ChannelAckState
from modules.open_workd.domain.node import (
    InvalidPublicKey,
    NodeOffline,
    RpcTimeout,
    decode_public_key,
)
from modules.open_workd.infrastructure.open_workd_store import (
    OpenWorkdAssessmentRow,
    OpenWorkdNodeRow,
)

ADMIN = {"X-Admin-Key": "k"}
SERVER_ROOT = Path(__file__).resolve().parents[2]
T0 = datetime(2026, 12, 10, 8, 0, 0, tzinfo=UTC)
DOCTOR_FAKE_FIXTURE = (
    SERVER_ROOT.parent.parent
    / "packages/open-workd-protocol/fixtures/valid/Assessment.doctor-fake.json"
)


class FakeClock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


class FakeMonotonic:
    def __init__(self) -> None:
        self.value = 100.0

    def __call__(self) -> float:
        return self.value


def b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode()


def assessment(*, hard_ok: bool = True, soft_ok: bool = True) -> dict[str, Any]:
    return {
        "checked_at": "2026-12-10T08:00:00Z",
        "verdict": "ready",  # 节点自报的值不被信任,控制面重算
        "items": [
            {"id": "node", "level": "hard", "ok": hard_ok, "detail": "node 24"},
            {"id": "docker", "level": "soft", "ok": soft_ok, "detail": "docker"},
        ],
    }


@dataclass
class Node:
    key: Ed25519PrivateKey
    node_id: int

    def sign(self, nonce: str, ts: int, node_id: int | None = None) -> str:
        nid = self.node_id if node_id is None else node_id
        return b64(self.key.sign(f"{nonce}.{nid}.{ts}".encode()))


@dataclass
class Env:
    client: TestClient
    service: OpenWorkdService
    engine: sa.Engine
    clock: FakeClock
    monotonic: FakeMonotonic

    def public_key_b64(self, key: Ed25519PrivateKey) -> str:
        return b64(
            key.public_key().public_bytes(
                serialization.Encoding.Raw, serialization.PublicFormat.Raw
            )
        )

    def issue_token(self, name: str = "n1") -> str:
        response = self.client.post(
            "/api/open-workd/enroll-tokens", json={"name": name}, headers=ADMIN
        )
        assert response.status_code == 200
        return str(response.json()["token"])

    def enroll_body(self, token: str, key: Ed25519PrivateKey, name: str = "n1") -> dict[str, Any]:
        return {
            "token": token,
            "name": name,
            "public_key": self.public_key_b64(key),
            "assessment": assessment(),
        }

    def enroll(self, name: str = "n1") -> Node:
        key = Ed25519PrivateKey.generate()
        response = self.client.post(
            "/api/open-workd/enroll", json=self.enroll_body(self.issue_token(name), key, name)
        )
        assert response.status_code == 200, response.text
        return Node(key, response.json()["node_id"])

    def now_ms(self) -> int:
        return int(self.clock.now.timestamp() * 1000)

    @contextmanager
    def connect(self, node: Node, *, ts_offset_ms: int = 0, bad_signature: bool = False,
                node_id: int | None = None) -> Iterator[WebSocketTestSession]:
        """发出 auth 后交给用例读取下一帧(Ready 或 Rejected)。"""
        with self.client.websocket_connect("/api/open-workd/ws") as ws:
            challenge = ws.receive_json()
            assert challenge["type"] == "challenge"
            ts = self.now_ms() + ts_offset_ms
            nid = node.node_id if node_id is None else node_id
            signature = node.sign(challenge["nonce"], ts, nid)
            if bad_signature:
                signature = b64(bytes(64))
            ws.send_json({"type": "auth", "node_id": nid, "nonce": challenge["nonce"],
                          "ts": ts, "signature": signature})
            yield ws

    @contextmanager
    def online(self, node: Node) -> Iterator[WebSocketTestSession]:
        with self.connect(node) as ws:
            assert ws.receive_json() == {"type": "ready", "node_id": node.node_id}
            yield ws

    @contextmanager
    def live(self, node: Node, **hello: Any) -> Iterator[WebSocketTestSession]:
        """握手 + 成功 hello:控制面只对 hello 过的连接放行其他方法并登记在线。"""
        with self.online(node) as ws:
            reply = rpc(ws, "hello-1", "node.hello", hello_params(**hello))
            assert reply["result"]["accepted"] is True, reply
            yield ws


def hello_params(**overrides: Any) -> dict[str, Any]:
    params: dict[str, Any] = {
        "protocol_version": 2, "open_workd_version": "0.1.0", "os": "linux", "arch": "x64",
        "node_runtime": "v24.0.0", "capabilities": [], "channels": [],
        "assessment": assessment(),
    }
    params.update(overrides)
    return params


def rpc(ws: WebSocketTestSession, request_id: str, method: str, params: dict[str, Any]) -> Any:
    ws.send_json({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
    return ws.receive_json()


def make_env(tmp_path: Path, config: SessionConfig | None = None, stale: int = 90,
             allow_doctor_fake: bool = False) -> Iterator[Env]:
    engine = make_engine(f"sqlite:///{tmp_path}/t.db")
    clock = FakeClock()
    monotonic = FakeMonotonic()
    store = SqliteOpenWorkdStore(engine)
    service = OpenWorkdService(store, stale_after_sec=stale, session_config=config, clock=clock,
                           assess_timeout=2.0, allow_doctor_fake=allow_doctor_fake)
    service._sessions._monotonic = monotonic  # 注入单调时钟,避免真实等待
    app = FastAPI()
    app.include_router(open_workd_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.open_workd = service
    with TestClient(app) as client:
        yield Env(client, service, engine, clock, monotonic)


@pytest.fixture()
def env(tmp_path: Path) -> Iterator[Env]:
    yield from make_env(tmp_path)


@pytest.fixture()
def flush_env(tmp_path: Path) -> Iterator[Env]:
    # 批量阈值调大,确保 ack 只能来自周期 flusher
    yield from make_env(tmp_path, SessionConfig(ack_batch_size=64, ack_interval=0.2))


@pytest.fixture()
def fast_env(tmp_path: Path) -> Iterator[Env]:
    yield from make_env(tmp_path, SessionConfig(handshake_timeout=0.3, ack_batch_size=3))


# ------------------------------------------------------------------ 令牌与注册
def test_should_store_only_token_hash_when_token_issued(env: Env) -> None:
    token = env.issue_token()
    with env.engine.connect() as conn:
        stored = conn.execute(
            sa.text("SELECT token_hash FROM open_workd_enroll_token")
        ).scalar_one()
    assert stored == hashlib.sha256(token.encode()).hexdigest()
    assert token not in stored


def test_should_issue_token_with_owt_prefix_when_token_issued(env: Env) -> None:
    # 前缀保证不以 "-" 开头:否则节点 CLI 会把它当成未知选项
    assert all(env.issue_token().startswith("owt_") for _ in range(200))


def test_should_reject_token_issue_when_admin_key_missing(env: Env) -> None:
    response = env.client.post("/api/open-workd/enroll-tokens", json={"name": "n1"})
    assert response.status_code == 401


def test_should_create_pending_node_and_consume_token_when_enroll_succeeds(env: Env) -> None:
    node = env.enroll()
    with env.engine.connect() as conn:
        state = conn.execute(sa.text("SELECT state FROM open_workd_node")).scalar_one()
        used = conn.execute(sa.text("SELECT used_at FROM open_workd_enroll_token")).scalar_one()
        verdict = conn.execute(sa.text("SELECT verdict FROM open_workd_assessment")).scalar_one()
    assert (node.node_id, state, verdict) == (1, "pending", "ready")
    assert used is not None


def test_should_return_401_when_token_expired(env: Env) -> None:
    token = env.issue_token()
    env.clock.advance(601)
    key = Ed25519PrivateKey.generate()
    response = env.client.post("/api/open-workd/enroll", json=env.enroll_body(token, key))
    assert response.status_code == 401


def test_should_return_401_when_token_already_used(env: Env) -> None:
    token = env.issue_token()
    first = env.client.post(
        "/api/open-workd/enroll", json=env.enroll_body(token, Ed25519PrivateKey.generate()))
    second = env.client.post(
        "/api/open-workd/enroll", json=env.enroll_body(token, Ed25519PrivateKey.generate(), "n2"))
    assert (first.status_code, second.status_code) == (200, 401)


def test_should_reject_second_enroll_when_token_consumed_between_check_and_write(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模拟竞态:两个请求都通过了"令牌可用"预检,第二个写入时令牌已被第一个占走。"""
    token = env.issue_token()
    store = env.service._store
    monkeypatch.setattr(store, "enroll_token_usable", lambda *_: True)
    first = env.client.post(
        "/api/open-workd/enroll", json=env.enroll_body(token, Ed25519PrivateKey.generate()))
    second = env.client.post(
        "/api/open-workd/enroll", json=env.enroll_body(token, Ed25519PrivateKey.generate(), "n2"))
    with env.engine.connect() as conn:
        nodes = conn.execute(sa.text("SELECT count(*) FROM open_workd_node")).scalar_one()
    assert (first.status_code, second.status_code, nodes) == (200, 401, 1)


def test_should_leave_token_unused_when_name_conflict_rolls_back_enroll(env: Env) -> None:
    env.enroll("dup")
    token = env.issue_token("dup")
    key = Ed25519PrivateKey.generate()
    conflict = env.client.post("/api/open-workd/enroll", json=env.enroll_body(token, key, "dup"))
    retry = env.client.post("/api/open-workd/enroll", json=env.enroll_body(token, key, "other"))
    assert (conflict.status_code, retry.status_code) == (409, 200)


def test_should_return_401_when_token_unknown(env: Env) -> None:
    response = env.client.post(
        "/api/open-workd/enroll", json=env.enroll_body("nope", Ed25519PrivateKey.generate()))
    assert response.status_code == 401


def test_should_return_422_with_code_when_hard_item_failed_despite_claimed_ready(env: Env) -> None:
    token = env.issue_token()
    body = env.enroll_body(token, Ed25519PrivateKey.generate())
    body["assessment"] = assessment(hard_ok=False)
    response = env.client.post("/api/open-workd/enroll", json=body)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == -32007


def test_should_keep_token_usable_when_assessment_blocked(env: Env) -> None:
    token = env.issue_token()
    key = Ed25519PrivateKey.generate()
    blocked = env.enroll_body(token, key)
    blocked["assessment"] = assessment(hard_ok=False)
    env.client.post("/api/open-workd/enroll", json=blocked)
    retry = env.client.post("/api/open-workd/enroll", json=env.enroll_body(token, key))
    assert retry.status_code == 200


def test_should_return_422_when_public_key_has_wrong_length(env: Env) -> None:
    body = env.enroll_body(env.issue_token(), Ed25519PrivateKey.generate())
    body["public_key"] = b64(bytes(16))
    assert env.client.post("/api/open-workd/enroll", json=body).status_code == 422


def test_should_raise_when_decoded_public_key_is_not_32_bytes() -> None:
    with pytest.raises(InvalidPublicKey):
        decode_public_key(b64(bytes(16)))


def test_should_return_409_when_name_held_by_active_node(env: Env) -> None:
    env.enroll("dup")
    key = Ed25519PrivateKey.generate()
    response = env.client.post(
        "/api/open-workd/enroll", json=env.enroll_body(env.issue_token("dup"), key, "dup"))
    assert response.status_code == 409


def test_should_allow_name_reuse_when_previous_holder_revoked(env: Env) -> None:
    first = env.enroll("reuse")
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE open_workd_node SET revoked_at=CURRENT_TIMESTAMP"))
    second = env.enroll("reuse")
    assert second.node_id != first.node_id


# ---------------------------------------------------------------------- 握手
def test_should_send_ready_when_signature_valid(env: Env) -> None:
    node = env.enroll()
    with env.connect(node) as ws:
        assert ws.receive_json() == {"type": "ready", "node_id": node.node_id}


def test_should_reject_and_close_1008_when_signature_wrong(env: Env) -> None:
    node = env.enroll()
    with env.connect(node, bad_signature=True) as ws:
        assert ws.receive_json() == {
            "type": "rejected", "code": -32001, "message": "authentication failed"}
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1008


def test_should_reject_when_signed_with_other_key(env: Env) -> None:
    node = env.enroll()
    impostor = Node(Ed25519PrivateKey.generate(), node.node_id)
    with env.connect(impostor) as ws:
        assert ws.receive_json()["type"] == "rejected"


@pytest.mark.parametrize("offset_ms", [61_000, -61_000])
def test_should_reject_when_timestamp_outside_window(env: Env, offset_ms: int) -> None:
    node = env.enroll()
    with env.connect(node, ts_offset_ms=offset_ms) as ws:
        assert ws.receive_json()["type"] == "rejected"


def test_should_accept_when_timestamp_at_window_edge(env: Env) -> None:
    node = env.enroll()
    with env.connect(node, ts_offset_ms=-60_000) as ws:
        assert ws.receive_json()["type"] == "ready"


def test_should_reject_when_node_revoked(env: Env) -> None:
    node = env.enroll()
    with env.engine.begin() as conn:
        conn.execute(sa.text("UPDATE open_workd_node SET revoked_at=CURRENT_TIMESTAMP"))
    with env.connect(node) as ws:
        assert ws.receive_json()["type"] == "rejected"


def test_should_reject_when_node_unknown(env: Env) -> None:
    node = env.enroll()
    with env.connect(node, node_id=999) as ws:
        assert ws.receive_json()["type"] == "rejected"


def test_should_reject_when_auth_not_sent_before_timeout(fast_env: Env) -> None:
    with fast_env.client.websocket_connect("/api/open-workd/ws") as ws:
        assert ws.receive_json()["type"] == "challenge"
        assert ws.receive_json()["type"] == "rejected"
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1008


# ------------------------------------------------------------------ RPC 循环
def test_should_close_with_32005_when_hello_protocol_version_incompatible(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        reply = rpc(ws, "1", "node.hello", hello_params(protocol_version=1))
        assert reply["error"]["code"] == -32005
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_should_mark_running_and_record_info_when_hello_accepted(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        reply = rpc(ws, "1", "node.hello", hello_params())
    assert reply["result"]["accepted"] is True
    with env.engine.connect() as conn:
        row = conn.execute(sa.text(
            "SELECT state, open_workd_version, os, arch, node_runtime FROM open_workd_node")).one()
        count = conn.execute(sa.text("SELECT count(*) FROM open_workd_assessment")).scalar_one()
    assert tuple(row) == ("running", "0.1.0", "linux", "x64", "v24.0.0")
    assert count == 2  # 注册时一条 + hello 一条


def test_should_mark_waiting_when_hello_assessment_blocked(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        rpc(ws, "1", "node.hello", hello_params(assessment=assessment(hard_ok=False)))
    with env.engine.connect() as conn:
        assert conn.execute(sa.text("SELECT state FROM open_workd_node")).scalar_one() == "waiting"


def test_should_update_heartbeat_and_state_when_heartbeat_received(env: Env) -> None:
    with env.live(env.enroll()) as ws:
        env.clock.advance(30)
        reply = rpc(ws, "h1", "node.heartbeat", {
            "active_channels": 0, "load": [0.1, 0.2, 0.3], "max_concurrency": 2,
            "state": "degraded"})
    assert reply["result"] == {"ok": True}
    with env.engine.connect() as conn:
        state, beat = conn.execute(sa.text(
            "SELECT state, last_heartbeat_at FROM open_workd_node")).one()
    assert state == "degraded"
    assert str(beat).startswith("2026-12-10 08:00:30")


def heartbeat_params(state: str) -> dict[str, Any]:
    return {"active_channels": 0, "load": [0.1, 0.2, 0.3], "max_concurrency": 2, "state": state}


def node_state(env: Env) -> str:
    with env.engine.connect() as conn:
        return str(conn.execute(sa.text("SELECT state FROM open_workd_node")).scalar_one())


def test_should_reject_with_32600_and_close_when_request_sent_before_hello(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        reply = rpc(ws, "h1", "node.heartbeat", heartbeat_params("running"))
        assert reply["error"]["code"] == -32600
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_should_close_without_touching_state_when_heartbeat_notification_precedes_hello(
    env: Env,
) -> None:
    with env.online(env.enroll()) as ws:
        notify(ws, "node.heartbeat", heartbeat_params("running"))
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    assert node_state(env) == "pending"


def test_should_not_list_node_online_when_handshake_done_but_hello_missing(env: Env) -> None:
    node = env.enroll()
    with env.online(node):
        assert not env.service.registry.is_online(node.node_id)


def test_should_keep_waiting_when_heartbeat_reports_running_after_blocked_hello(env: Env) -> None:
    with env.live(env.enroll(), assessment=assessment(hard_ok=False)) as ws:
        reply = rpc(ws, "h1", "node.heartbeat", heartbeat_params("running"))
    assert reply["result"] == {"ok": True}
    assert node_state(env) == "waiting"


@pytest.mark.parametrize("state", ["disabled", "stale", "pending", "failed", "stopping"])
def test_should_return_32602_when_heartbeat_reports_state_node_may_not_set(
    env: Env, state: str
) -> None:
    with env.live(env.enroll()) as ws:
        reply = rpc(ws, "h1", "node.heartbeat", heartbeat_params(state))
    assert reply["error"]["code"] == -32602
    assert node_state(env) == "running"


def test_should_return_32601_when_method_unknown(env: Env) -> None:
    with env.live(env.enroll()) as ws:
        assert rpc(ws, "1", "no.such", {})["error"]["code"] == -32601


def test_should_return_32602_when_params_invalid(env: Env) -> None:
    with env.live(env.enroll()) as ws:
        assert rpc(ws, "1", "node.heartbeat", {"state": "bogus"})["error"]["code"] == -32602


def test_should_return_32700_when_frame_not_json(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        ws.send_text("{not json")
        reply = ws.receive_json()
    assert (reply["error"]["code"], reply["id"]) == (-32700, None)


def output(channel: str, seq: int) -> dict[str, Any]:
    return {"channel": channel, "seq": seq, "ts": 1, "data": "x"}


def notify(ws: WebSocketTestSession, method: str, params: dict[str, Any]) -> None:
    ws.send_json({"jsonrpc": "2.0", "method": method, "params": params})


def test_should_ack_max_contiguous_seq_once_batch_reached_when_output_has_duplicates(
    fast_env: Env,
) -> None:
    with fast_env.live(fast_env.enroll()) as ws:
        for seq in (1, 2, 2, 1, 3):  # 重复不计数;3 条新数据达到批量 3
            notify(ws, "session.output", output("c1", seq))
        ack = ws.receive_json()
    assert ack == {"jsonrpc": "2.0", "method": "stream.ack", "params": {"channel": "c1", "seq": 3}}


def test_should_not_ack_beyond_gap_when_seq_out_of_order(fast_env: Env) -> None:
    with fast_env.live(fast_env.enroll()) as ws:
        for seq in (1, 3, 4):  # 缺 2:连续前缀只到 1
            notify(ws, "session.output", output("c1", seq))
        ack = ws.receive_json()
    assert ack["params"]["seq"] == 1


def test_should_ack_when_interval_elapsed_since_last_ack(fast_env: Env) -> None:
    with fast_env.live(fast_env.enroll()) as ws:
        notify(ws, "session.output", output("c1", 1))
        fast_env.monotonic.value += 1.5
        notify(ws, "session.output", output("c1", 2))
        ack = ws.receive_json()
    assert ack["params"] == {"channel": "c1", "seq": 2}


def test_should_track_channels_independently_when_two_channels_output(fast_env: Env) -> None:
    with fast_env.live(fast_env.enroll()) as ws:
        for seq in (1, 2):
            notify(ws, "session.output", output("a", seq))
            notify(ws, "session.output", output("b", seq))
        # 两通道各 2 条,均未到批量,不应有 ack;再给 a 一条触发 a 的 ack
        notify(ws, "session.output", output("a", 3))
        ack = ws.receive_json()
    assert ack["params"] == {"channel": "a", "seq": 3}


def test_should_ack_short_tail_once_when_idle_after_three_outputs(flush_env: Env) -> None:
    with flush_env.live(flush_env.enroll()) as ws:
        for seq in (1, 2, 3):
            notify(ws, "session.output", output("c1", seq))
        ack = ws.receive_json()
    assert ack["params"] == {"channel": "c1", "seq": 3}


def test_should_not_ack_again_when_nothing_new_since_last_ack(flush_env: Env) -> None:
    with flush_env.live(flush_env.enroll()) as ws:
        notify(ws, "session.output", output("c1", 1))
        assert ws.receive_json()["params"]["seq"] == 1
        # 静默 3 个周期无新数据:下一帧只能是后发的 ack(seq 2),而不是 1 的重复
        flush_env.client.portal.call(asyncio.sleep, 0.6)
        notify(ws, "session.output", output("c1", 2))
        assert ws.receive_json()["params"]["seq"] == 2


def test_should_ack_pending_channel_when_stream_resume_completes(env: Env) -> None:
    node = env.enroll()
    with env.live(node) as ws:
        worker = threading.Thread(target=lambda: env.client.portal.call(
            env.service.registry.request, node.node_id, "stream.resume",
            {"channel": "c1", "after_seq": 0}, 5.0))
        worker.start()
        request = ws.receive_json()
        for seq in (1, 2, 3):  # 重放数据先到,批量/周期均未触发(默认 1s)
            notify(ws, "session.output", output("c1", seq))
        ws.send_json({"jsonrpc": "2.0", "id": request["id"], "result": {"replayed": 3}})
        ack = ws.receive_json()
        worker.join(5)
    assert ack["params"] == {"channel": "c1", "seq": 3}


def next_request(ws: WebSocketTestSession) -> dict[str, Any]:
    """跳过周期 ack,取下一条控制面请求。"""
    while True:
        frame: dict[str, Any] = ws.receive_json()
        if "id" in frame:
            return frame


def acks_until(ws: WebSocketTestSession, target: int) -> list[int]:
    """收集 ack 直到确认到 target;缺陷存在时这里会一直等,由用例整体超时暴露。"""
    seqs: list[int] = []
    while not seqs or seqs[-1] < target:
        frame = ws.receive_json()
        if frame.get("method") == "stream.ack":
            seqs.append(frame["params"]["seq"])
    return seqs


def ack_prefix(env: Env, node: Node, channel: str, last: int) -> None:
    """第一条连接:收齐 1..last 并等到确认,随后断开。"""
    with env.live(node) as ws:
        for seq in range(1, last + 1):
            notify(ws, "session.output", output(channel, seq))
        assert acks_until(ws, last)[-1] == last


def test_should_keep_acking_new_data_when_node_reconnects_after_acked_prefix(
    flush_env: Env,
) -> None:
    node = flush_env.enroll()
    ack_prefix(flush_env, node, "c1", 3)
    with flush_env.live(node) as ws:
        for seq in (4, 5, 6, 7):
            notify(ws, "session.output", output("c1", seq))
        seqs = acks_until(ws, 7)
    assert seqs[-1] == 7


def test_should_resume_from_zero_when_server_has_no_cursor_for_reported_channel(env: Env) -> None:
    with env.live(env.enroll(), channels=[{"channel": "c1", "max_seq": 5}]) as ws:
        request = next_request(ws)
    assert (request["method"], request["params"]) == (
        "stream.resume", {"channel": "c1", "after_seq": 0})


def subscribe_before_disconnect(env: Env, node: Node) -> RemoteProcess:
    channel = "cc-reconnect"
    process = RemoteProcess(NodeTransport(env.service.registry, node.node_id), channel)
    with env.live(node):
        env.service.exec_hub.subscribe_session(node.node_id, channel, process)
    return process


def test_should_keep_silent_process_when_node_reports_it_running(env: Env) -> None:
    node = env.enroll()
    process = subscribe_before_disconnect(env, node)
    with env.live(node, session_inventory={"running": [process.channel], "pending_exit": []}):
        assert process.returncode is None


def heartbeat_barrier(ws: WebSocketTestSession) -> list[dict[str, Any]]:
    """把心跳当栅栏:它的应答排在 hello 之后下发的控制面请求后面。
    返回栅栏前收到的全部控制面请求:缺陷存在时用例直接失败,而不是干等。"""
    ws.send_json({"jsonrpc": "2.0", "id": "hb-1", "method": "node.heartbeat", "params": {
        "state": "running", "active_channels": 0, "load": [0.0, 0.0, 0.0], "max_concurrency": 1}})
    requests: list[dict[str, Any]] = []
    while True:
        frame: dict[str, Any] = ws.receive_json()
        if frame.get("id") == "hb-1":
            return requests
        if "id" in frame:  # 控制面请求(周期 ack 没有 id)
            requests.append(frame)


def test_should_terminate_unowned_running_sessions_when_node_reconnects(env: Env) -> None:
    """控制面重启、启动请求超时,都会在节点上留下没人等的进程:没人再读它的输出,
    它还会和重发的任务改同一份工作目录。重连对账时回收;本控制面仍有人等的通道保留。"""
    node = env.enroll()
    owned = subscribe_before_disconnect(env, node)
    inventory = {"running": [owned.channel, "cc-orphan"], "pending_exit": []}
    with env.live(node, session_inventory=inventory) as ws:
        requests = heartbeat_barrier(ws)
    assert [(request["method"], request["params"]) for request in requests] == [
        ("session.signal", {"channel": "cc-orphan", "signal": "SIGTERM"})]
    assert owned.returncode is None


def test_should_not_reap_when_old_node_reports_no_session_inventory(env: Env) -> None:
    """老节点不带进程清单:留存日志不能证明进程还活着,也就无从判断谁是无主的,不动。"""
    with env.live(env.enroll()) as ws:
        assert heartbeat_barrier(ws) == []


def test_should_escalate_to_sigkill_when_unowned_session_outlives_grace() -> None:
    """先礼后兵:与节点自身关停同一套(SIGTERM 宽限后 SIGKILL,信号打到进程组)。"""
    async def scenario() -> list[tuple[int, str, dict[str, Any]]]:
        registry = FakeRegistry()
        registry.on("session.signal", lambda params: {"ok": True})
        handler = NodeSessionHandler(SimpleNamespace(), registry, SessionConfig(orphan_grace=0.01))  # type: ignore[arg-type]
        await handler.reap_unowned(7, "cc-orphan")
        return registry.requests

    assert asyncio.run(scenario()) == [
        (7, "session.signal", {"channel": "cc-orphan", "signal": "SIGTERM"}),
        (7, "session.signal", {"channel": "cc-orphan", "signal": "SIGKILL"}),
    ]


def test_should_stop_reaping_when_node_goes_offline_before_sigterm_is_delivered() -> None:
    """链路又断了就停:下一次 hello 会按同一份清单再回收,不必在这里等到请求超时。"""
    async def scenario() -> list[tuple[int, str, dict[str, Any]]]:
        registry = FakeRegistry()
        registry.online = False
        handler = NodeSessionHandler(SimpleNamespace(), registry, SessionConfig(orphan_grace=0.01))  # type: ignore[arg-type]
        await asyncio.wait_for(handler.reap_unowned(7, "cc-orphan"), timeout=1.0)
        return registry.requests

    assert asyncio.run(scenario()) == []


@pytest.mark.parametrize("pending_exit", [False, True])
def test_should_replay_before_exit_when_only_log_remains(env: Env, pending_exit: bool) -> None:
    node = env.enroll()
    process = subscribe_before_disconnect(env, node)
    channel = process.channel
    inventory = {"running": [], "pending_exit": [channel] if pending_exit else []}
    with env.live(node, channels=[{"channel": channel, "max_seq": 1}],
                  session_inventory=inventory) as ws:
        resume = next_request(ws)
        if pending_exit:
            notify(ws, "session.exit", {"channel": channel, "code": 0,
                                        "signal": None, "stderr_tail": ""})
        notify(ws, "session.output", output(channel, 1))
        ws.send_json({"jsonrpc": "2.0", "id": resume["id"], "result": {"replayed": 1}})
        assert env.client.portal is not None
        code = env.client.portal.call(asyncio.wait_for, process.wait(), 1)
        assert code == (0 if pending_exit else 1)
        assert env.client.portal.call(process.stdout.readline).strip() == output(channel, 1)[
            "data"
        ].encode()


def test_should_resume_after_cursor_when_reconnecting_within_same_process(env: Env) -> None:
    node = env.enroll()
    ack_prefix(env, node, "c1", 3)
    with env.live(node, channels=[{"channel": "c1", "max_seq": 7}]) as ws:
        request = next_request(ws)
    assert request["params"] == {"channel": "c1", "after_seq": 3}


def test_should_resume_from_zero_when_cursor_ahead_of_node_max_seq(env: Env) -> None:
    node = env.enroll()
    ack_prefix(env, node, "c1", 3)
    # 节点库被重建,流从头再来:旧游标 3 不能沿用,否则新 seq 1..3 会被当成重复丢弃
    with env.live(node, channels=[{"channel": "c1", "max_seq": 2}]) as ws:
        request = next_request(ws)
    assert request["params"] == {"channel": "c1", "after_seq": 0}


def test_should_continue_contiguous_prefix_when_state_resumed_from_cursor() -> None:
    state = ChannelAckState.resumed_from(3)
    accepted = [state.accept(seq) for seq in (3, 4, 5, 6, 7)]
    assert (accepted, state.contiguous, state.has_pending_ack()) == (
        [False, True, True, True, True], 7, True)


def test_should_stop_flusher_when_connection_closes(flush_env: Env) -> None:
    async def flusher_tasks() -> int:
        return sum(1 for t in asyncio.all_tasks() if "_ack_flusher" in repr(t.get_coro()))

    with flush_env.live(flush_env.enroll()) as ws:
        notify(ws, "session.output", output("c1", 1))
        ws.receive_json()
        assert flush_env.client.portal.call(flusher_tasks) == 1
    flush_env.client.portal.call(asyncio.sleep, 0.3)
    assert flush_env.client.portal.call(flusher_tasks) == 0


def test_should_dedupe_and_advance_contiguous_prefix_when_gap_filled() -> None:
    state = ChannelAckState()
    results = [state.accept(seq) for seq in (2, 1, 1, 3)]
    assert (results, state.contiguous, state.received_total) == (
        [True, True, False, True], 3, 3)


# ------------------------------------------------------- 连接注册表与 request
def test_should_raise_timeout_when_node_does_not_answer_request(env: Env) -> None:
    node = env.enroll()
    with env.live(node) as ws:
        with pytest.raises(RpcTimeout):
            env.client.portal.call(env.service.registry.request, node.node_id, "x.y", {}, 0.2)
        assert ws.receive_json()["method"] == "x.y"  # 请求确已发出


def test_should_resolve_request_when_node_answers_with_matching_id(env: Env) -> None:
    node = env.enroll()
    with env.live(node) as ws:
        outcome: dict[str, Any] = {}

        def call() -> None:
            outcome["result"] = env.client.portal.call(
                env.service.registry.request, node.node_id, "x.y", {"a": 1}, 5.0)

        worker = threading.Thread(target=call)
        worker.start()
        request = ws.receive_json()
        ws.send_json({"jsonrpc": "2.0", "id": request["id"], "result": {"done": True}})
        worker.join(5)
    assert outcome["result"] == {"done": True}


def test_should_raise_offline_when_requesting_node_without_connection(env: Env) -> None:
    node = env.enroll()
    with pytest.raises(NodeOffline):
        env.client.portal.call(env.service.registry.request, node.node_id, "x.y", {}, 0.2)


def test_should_close_old_connection_with_4000_when_new_connection_replaces_it(env: Env) -> None:
    node = env.enroll()
    with env.live(node) as old, env.live(node):
        with pytest.raises(WebSocketDisconnect) as closed:
            old.receive_json()
        assert closed.value.code == 4000
        # 新连接仍在册:旧连接收尾不得把它摘掉
        assert env.service.registry.is_online(node.node_id)
    assert not env.service.registry.is_online(node.node_id)


# ----------------------------------------------------------------- 节点列表
def list_nodes(env: Env) -> list[dict[str, Any]]:
    response = env.client.get("/api/open-workd/nodes", headers=ADMIN)
    assert response.status_code == 200
    return list(response.json())


def test_should_show_stale_when_node_never_connected(env: Env) -> None:
    env.enroll()
    item = list_nodes(env)[0]
    assert (item["state"], item["online"], item["latest_verdict"]) == ("stale", False, "ready")


def test_should_show_online_state_when_connected_and_heartbeat_fresh(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        rpc(ws, "1", "node.hello", hello_params())
        item = list_nodes(env)[0]
    assert (item["state"], item["online"], item["os"]) == ("running", True, "linux")


def test_should_show_stale_when_heartbeat_older_than_threshold(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        rpc(ws, "1", "node.hello", hello_params())
        env.clock.advance(91)
        item = list_nodes(env)[0]
    assert (item["state"], item["online"]) == ("stale", False)


def test_should_respect_configured_stale_threshold(tmp_path: Path) -> None:
    for env in make_env(tmp_path, stale=10):
        with env.online(env.enroll()) as ws:
            rpc(ws, "1", "node.hello", hello_params())
            env.clock.advance(11)
            assert list_nodes(env)[0]["online"] is False


def test_should_show_stale_when_connection_gone_even_if_heartbeat_fresh(env: Env) -> None:
    with env.online(env.enroll()) as ws:
        rpc(ws, "1", "node.hello", hello_params())
    assert list_nodes(env)[0]["state"] == "stale"


def test_should_require_admin_when_listing_nodes(env: Env) -> None:
    assert env.client.get("/api/open-workd/nodes").status_code == 401


# ---------------------------------------------------------------- assess 接口
def test_should_return_409_when_assessing_offline_node(env: Env) -> None:
    node = env.enroll()
    assert env.client.post(f"/api/open-workd/nodes/{node.node_id}/assess", headers=ADMIN
                           ).status_code == 409


def test_should_return_404_when_assessing_unknown_node(env: Env) -> None:
    assert env.client.post("/api/open-workd/nodes/99/assess", headers=ADMIN).status_code == 404


def test_should_store_and_return_recomputed_assessment_when_node_online(env: Env) -> None:
    node = env.enroll()
    with env.live(node) as ws:
        outcome: dict[str, Any] = {}

        def call() -> None:
            outcome["response"] = env.client.post(
                f"/api/open-workd/nodes/{node.node_id}/assess", headers=ADMIN)

        worker = threading.Thread(target=call)
        worker.start()
        request = ws.receive_json()
        assert request["method"] == "node.assess"
        result = assessment(soft_ok=False)  # 自报 ready,实际 soft 失败 => conditional
        ws.send_json({"jsonrpc": "2.0", "id": request["id"], "result": result})
        worker.join(5)
    response = outcome["response"]
    assert response.status_code == 200
    assert response.json()["verdict"] == "conditional"
    with env.engine.connect() as conn:
        latest = conn.execute(sa.text(
            "SELECT verdict FROM open_workd_assessment ORDER BY id DESC LIMIT 1")).scalar_one()
    assert latest == "conditional"


def answer_assess(env: Env, node: Node, result: dict[str, Any], **hello: Any) -> int:
    """在线节点对一次 HTTP assess 以给定结果作答;返回 HTTP 状态码。"""
    with env.live(node, **hello) as ws:
        outcome: dict[str, Any] = {}
        worker = threading.Thread(target=lambda: outcome.update(response=env.client.post(
            f"/api/open-workd/nodes/{node.node_id}/assess", headers=ADMIN)))
        worker.start()
        request = ws.receive_json()
        ws.send_json({"jsonrpc": "2.0", "id": request["id"], "result": result})
        worker.join(5)
    return int(outcome["response"].status_code)


def test_should_mark_waiting_when_assess_verdict_blocked(env: Env) -> None:
    assert answer_assess(env, env.enroll(), assessment(hard_ok=False)) == 200
    assert node_state(env) == "waiting"


def test_should_restore_running_when_assess_passes_after_blocked_hello(env: Env) -> None:
    node = env.enroll()
    status = answer_assess(env, node, assessment(), assessment=assessment(hard_ok=False))
    assert (status, node_state(env)) == (200, "running")


def test_should_use_distinct_request_ids_when_node_reconnects(env: Env) -> None:
    # 节点回执跨重连持久:每连接从头计数的 id 会撞上旧回执而不被执行
    node = env.enroll()
    ids = []
    for _ in range(2):
        with env.live(node) as ws:
            with pytest.raises(RpcTimeout):
                env.client.portal.call(
                    env.service.registry.request, node.node_id, "node.assess", {}, 0.2)
            ids.append(ws.receive_json()["id"])
    assert ids[0] != ids[1]


def test_should_return_504_when_node_does_not_answer_assess(tmp_path: Path) -> None:
    for env in make_env(tmp_path):
        env.service._assess_timeout = 0.2
        node = env.enroll()
        with env.live(node):
            response = env.client.post(
                f"/api/open-workd/nodes/{node.node_id}/assess", headers=ADMIN
            )
        assert response.status_code == 504


# ------------------------------------------------------------ 元数据与迁移
def test_should_register_open_workd_tables_on_shared_metadata() -> None:
    from infrastructure.db_base import Base

    expected = {"open_workd_node", "open_workd_enroll_token", "open_workd_assessment"}
    assert expected <= set(Base.metadata.tables)
    assert OpenWorkdNodeRow.__tablename__ == "open_workd_node"
    assert OpenWorkdAssessmentRow.__tablename__ == "open_workd_assessment"


def test_should_create_open_workd_tables_when_alembic_upgrades_to_e020(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "m.sqlite"
    monkeypatch.setenv("OGW_DB_PATH", str(db))
    cfg = Config(str(SERVER_ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(SERVER_ROOT / "migrations"))
    # 存量库由 create_all + stamp 到 e019 起步(基线迁移不可在已有表上重放),
    # 这里从 e019 升到 head,只验 e020 本身
    command.stamp(cfg, "e019")
    command.upgrade(cfg, "head")
    tables = set(sa.inspect(sa.create_engine(f"sqlite:///{db}")).get_table_names())
    assert {"open_workd_node", "open_workd_enroll_token", "open_workd_assessment"} <= tables


def test_should_not_log_secrets_when_handshake_rejected(env: Env, caplog) -> None:
    node = env.enroll()
    with caplog.at_level("DEBUG"), env.connect(node, bad_signature=True) as ws:
        ws.receive_json()
    assert b64(bytes(64)) not in caplog.text
    assert json.dumps(env.public_key_b64(node.key)) not in caplog.text


# ------------------------------------------------- 仅测试用的 doctor-fake 开关
FAKE_ITEM = {"id": "doctor_fake", "level": "soft", "ok": True, "detail": "test-only fake"}


@pytest.fixture()
def fake_env(tmp_path: Path) -> Iterator[Env]:
    yield from make_env(tmp_path, allow_doctor_fake=True)


def fake_assessment() -> dict[str, Any]:
    return {"checked_at": "2026-12-10T08:00:00Z", "verdict": "ready", "items": [FAKE_ITEM]}


def test_should_return_422_32007_when_enroll_carries_doctor_fake_item_by_default(env: Env) -> None:
    key = Ed25519PrivateKey.generate()
    body = env.enroll_body(env.issue_token(), key)
    body["assessment"] = fake_assessment()
    response = env.client.post("/api/open-workd/enroll", json=body)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == -32007


def test_should_enroll_when_doctor_fake_allowed_by_setting(fake_env: Env) -> None:
    key = Ed25519PrivateKey.generate()
    body = fake_env.enroll_body(fake_env.issue_token(), key)
    body["assessment"] = fake_assessment()
    assert fake_env.client.post("/api/open-workd/enroll", json=body).status_code == 200


def test_should_close_with_32007_when_hello_declares_doctor_fake_capability_by_default(
    env: Env,
) -> None:
    with env.online(env.enroll()) as ws:
        reply = rpc(ws, "1", "node.hello", hello_params(capabilities=["doctor-fake"]))
        assert reply["error"]["code"] == -32007
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_should_close_with_32007_when_hello_assessment_carries_doctor_fake_item_by_default(
    env: Env,
) -> None:
    with env.online(env.enroll()) as ws:
        reply = rpc(ws, "1", "node.hello", hello_params(assessment=fake_assessment()))
        assert reply["error"]["code"] == -32007


def node_fake_assessment() -> dict[str, Any]:
    # 与节点 fakeReadyAssessment() 输出逐字一致的共享夹具(节点侧测试锁定其一致性)
    return dict(json.loads(DOCTOR_FAKE_FIXTURE.read_text("utf-8")))


def test_should_return_422_32007_when_enroll_carries_node_fake_assessment_by_default(
    env: Env,
) -> None:
    body = env.enroll_body(env.issue_token(), Ed25519PrivateKey.generate())
    body["assessment"] = node_fake_assessment()
    response = env.client.post("/api/open-workd/enroll", json=body)
    assert (response.status_code, response.json()["detail"]["code"]) == (422, -32007)


def test_should_close_with_32007_when_hello_carries_node_fake_assessment_by_default(
    env: Env,
) -> None:
    with env.online(env.enroll()) as ws:
        reply = rpc(ws, "1", "node.hello", hello_params(assessment=node_fake_assessment()))
        assert reply["error"]["code"] == -32007


def test_should_default_allow_doctor_fake_to_false_when_env_unset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OGW_OPEN_WORKD_ALLOW_DOCTOR_FAKE", raising=False)
    assert Settings(_env_file=None).open_workd_allow_doctor_fake is False


def test_should_read_allow_doctor_fake_from_ogw_env_when_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OGW_OPEN_WORKD_ALLOW_DOCTOR_FAKE", "true")
    assert Settings(_env_file=None).open_workd_allow_doctor_fake is True


def test_should_accept_hello_when_doctor_fake_allowed_by_setting(fake_env: Env) -> None:
    with fake_env.online(fake_env.enroll()) as ws:
        reply = rpc(ws, "1", "node.hello", hello_params(capabilities=["doctor-fake"]))
    assert reply["result"]["accepted"] is True
