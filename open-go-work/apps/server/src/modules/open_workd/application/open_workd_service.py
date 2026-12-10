"""open-workd 用例:启动令牌、注册、节点列表、按需评估;长连接会话委托 NodeSessionHandler。"""
from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any, Final

from pydantic import ValidationError

from domain.timeutil import now_utc
from modules.open_workd.application.connection_registry import ConnectionRegistry
from modules.open_workd.application.node_session import NodeSessionHandler, SessionConfig
from modules.open_workd.application.stream_ack import StreamCursorBook
from modules.open_workd.domain.node import (
    AssessmentBlocked,
    DoctorFakeRejected,
    NodeNotFound,
    NodeOffline,
    NodeSummary,
    OpenWorkdError,
    RpcRemoteError,
    TokenInvalid,
    assessment_items_json,
    compute_verdict,
    decode_public_key,
    has_doctor_fake_item,
    state_after_assessment,
)
from modules.open_workd.domain.ports import NodeConnection, OpenWorkdStore
from modules.open_workd.domain.protocol import (
    ENROLL_TOKEN_TTL_SECONDS,
    STALE_AFTER_SECONDS,
    EnrollRequest,
    EnrollResponse,
    EnrollTokenResponse,
    NodeAssessResult,
)
from modules.open_workd.domain.protocol_gen import NodeState, Verdict

logger = logging.getLogger(__name__)

TOKEN_BYTES: Final = 32
# 固定前缀:token_urlsafe 可能以 "-" 开头,节点 CLI 会把它当成未知选项
TOKEN_PREFIX: Final = "owt_"
ASSESS_TIMEOUT_SECONDS: Final = 30.0
METHOD_NODE_ASSESS: Final = "node.assess"


class AssessFailed(OpenWorkdError):
    """节点返回了无法解析的评估结果。"""


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class OpenWorkdService:
    def __init__(
        self,
        store: OpenWorkdStore,
        registry: ConnectionRegistry | None = None,
        *,
        stale_after_sec: int = STALE_AFTER_SECONDS,
        session_config: SessionConfig | None = None,
        clock: Callable[[], datetime] = now_utc,
        assess_timeout: float = ASSESS_TIMEOUT_SECONDS,
        allow_doctor_fake: bool = False,
    ) -> None:
        self._store = store
        self.registry = registry or ConnectionRegistry()
        self._stale_after = timedelta(seconds=stale_after_sec)
        self._clock = clock
        self._assess_timeout = assess_timeout
        self._allow_doctor_fake = allow_doctor_fake
        # 服务级而非连接级:重连后的新连接要从这里续上连续前缀与重放起点
        self.stream_cursors = StreamCursorBook()
        self._sessions = NodeSessionHandler(
            store,
            self.registry,
            session_config,
            clock,
            allow_doctor_fake=allow_doctor_fake,
            cursors=self.stream_cursors,
        )

    def issue_enroll_token(self, name: str) -> EnrollTokenResponse:
        """明文只在返回值里出现一次,库内只存 sha256。"""
        token = TOKEN_PREFIX + secrets.token_urlsafe(TOKEN_BYTES)
        now = self._clock()
        expires_at = now + timedelta(seconds=ENROLL_TOKEN_TTL_SECONDS)
        self._store.add_enroll_token(hash_token(token), name, expires_at, now)
        logger.info("open-workd enroll token issued: name=%s", name)
        return EnrollTokenResponse(token=token, expires_at=expires_at)

    def enroll(self, request: EnrollRequest) -> EnrollResponse:
        now = self._clock()
        token_hash = hash_token(request.token)
        # 先验令牌:无有效令牌的调用方拿不到评估/名称冲突等任何内部信息
        if not self._store.enroll_token_usable(token_hash, now):
            raise TokenInvalid("enroll token missing, used or expired")
        if not self._allow_doctor_fake and has_doctor_fake_item(request.assessment.items):
            raise DoctorFakeRejected("test-only doctor_fake assessment not allowed")
        verdict = compute_verdict(request.assessment.items)
        if verdict is Verdict.blocked:
            raise AssessmentBlocked("takeover assessment blocked")
        decode_public_key(request.public_key)
        node_id = self._store.enroll_node(
            token_hash,
            request.name,
            request.public_key,
            verdict.value,
            assessment_items_json(request.assessment.items),
            request.assessment.checked_at,
            now,
        )
        logger.info("open-workd node enrolled: node_id=%s name=%s", node_id, request.name)
        return EnrollResponse(node_id=node_id, ws_path="/api/open-workd/ws")

    def list_nodes(self) -> list[tuple[NodeSummary, str, bool]]:
        """(摘要, 展示 state, online)。

        在线 = 有活动连接且距上次心跳不超过阈值;否则未吊销节点展示为 stale,
        吊销节点展示为 disabled。
        """
        now = self._clock()
        result: list[tuple[NodeSummary, str, bool]] = []
        for summary in self._store.list_nodes():
            node = summary.node
            beat = node.last_heartbeat_at
            online = (
                node.revoked_at is None
                and self.registry.is_online(node.id)
                and beat is not None
                and now - beat <= self._stale_after
            )
            if node.revoked_at is not None:
                state = NodeState.disabled.value
            else:
                state = node.state if online else NodeState.stale.value
            result.append((summary, state, online))
        return result

    async def assess_node(self, node_id: int) -> NodeAssessResult:
        if self._store.get_node(node_id) is None:
            raise NodeNotFound(f"node {node_id} not found")
        if not self.registry.is_online(node_id):
            raise NodeOffline(f"node {node_id} is offline")
        raw: Any = await self.registry.request(
            node_id, METHOD_NODE_ASSESS, {}, self._assess_timeout
        )
        try:
            result = NodeAssessResult.model_validate(raw)
        except ValidationError as exc:
            raise AssessFailed(
                f"node {node_id} returned invalid assessment: {exc.error_count()} error(s)"
            ) from exc
        verdict = compute_verdict(result.items)
        self._store.save_assessment(
            node_id, result.checked_at, verdict.value, assessment_items_json(result.items)
        )
        # 重新读取:评估期间心跳可能已改过状态,以落库时的当前值为推导起点
        node = self._store.get_node(node_id)
        if node is not None:
            self._store.set_state(node_id, state_after_assessment(node.state, verdict))
        return result.model_copy(update={"verdict": verdict})

    async def serve_connection(self, conn: NodeConnection) -> None:
        await self._sessions.serve(conn)


__all__ = ["AssessFailed", "OpenWorkdService", "RpcRemoteError", "hash_token"]
