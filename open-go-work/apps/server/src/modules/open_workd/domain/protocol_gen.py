# 生成文件,勿手改。
# 生成命令(apps/server 下): uv run python scripts/gen_open_workd_protocol.py
# 来源: packages/open-workd-protocol/schema/open-workd-protocol.schema.json

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, RootModel


class OpenWorkdProtocol(RootModel[Any]):
    root: Annotated[Any, Field(title='open-workd-protocol')]


class Level(StrEnum):
    hard = 'hard'
    soft = 'soft'


class Item(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    detail: str
    fix: str | None = None
    id: str
    level: Level
    ok: bool


class Verdict(StrEnum):
    ready = 'ready'
    conditional = 'conditional'
    blocked = 'blocked'


class Assessment(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    checked_at: AwareDatetime
    items: list[Item]
    verdict: Verdict


class Auth(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    node_id: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    nonce: str
    signature: Annotated[str, Field(pattern='^[A-Za-z0-9+/]{86}==$')]
    ts: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    type: Literal['auth']


class Challenge(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    nonce: Annotated[str, Field(pattern='^[A-Za-z0-9+/]{43}=$')]
    server_time: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    type: Literal['challenge']


class EnrollRequest(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    assessment: Assessment
    name: Annotated[
        str, Field(max_length=64, min_length=1, pattern='^[A-Za-z0-9._-]+$')
    ]
    public_key: Annotated[str, Field(pattern='^[A-Za-z0-9+/]{43}=$')]
    token: str


class EnrollResponse(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    node_id: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    ws_path: Literal['/api/open-workd/ws']


class EnrollTokenRequest(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    name: Annotated[
        str, Field(max_length=64, min_length=1, pattern='^[A-Za-z0-9._-]+$')
    ]


class EnrollTokenResponse(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    expires_at: AwareDatetime
    token: str


class Error(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    code: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    data: Any | None = None
    message: str


class Id(RootModel[str]):
    root: Annotated[str, Field(min_length=1)]


class ErrorResponse(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    error: Error
    id: Id | None
    jsonrpc: Literal['2.0']


class GovConfigureParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    inherit_local_resources: bool | None = None
    max_concurrency: Annotated[int | None, Field(ge=1, le=8)] = None
    work_dirs: list[str] | None = None


class GovConfigureResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class GovDisconnectParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    reason: str | None = None


class GovDisconnectResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class GovRevokeParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )


class GovRevokeResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class NodeAssessParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )


class Item1(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    detail: str
    fix: str | None = None
    id: str
    level: Level
    ok: bool


class NodeAssessResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    checked_at: AwareDatetime
    items: list[Item1]
    verdict: Verdict


class Channel(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: str
    max_seq: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class NodeHelloParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    arch: str
    assessment: Assessment
    capabilities: list[str]
    channels: list[Channel]
    node_runtime: str
    open_workd_version: str
    os: str
    protocol_version: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class NodeHelloResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    accepted: Literal[True]
    server_time: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class NodeState(StrEnum):
    pending = 'pending'
    running = 'running'
    waiting = 'waiting'
    degraded = 'degraded'
    failed = 'failed'
    stopping = 'stopping'
    disabled = 'disabled'
    stale = 'stale'


class Notification(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    jsonrpc: Literal['2.0']
    method: Annotated[str, Field(min_length=1)]
    params: dict[str, Any]


class Ready(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    node_id: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    type: Literal['ready']


class Rejected(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    code: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    message: str
    type: Literal['rejected']


class Request(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: Annotated[str, Field(min_length=1)]
    jsonrpc: Literal['2.0']
    method: Annotated[str, Field(min_length=1)]
    params: dict[str, Any]


class SessionOutputParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: str
    data: str
    seq: Annotated[int, Field(ge=1, le=9007199254740991)]
    ts: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class StreamAckParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: str
    seq: Annotated[int, Field(ge=0, le=9007199254740991)]


class StreamResumeParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    after_seq: Annotated[int, Field(ge=0, le=9007199254740991)]
    channel: str


class StreamResumeResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    replayed: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class SuccessResponse(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    id: Annotated[str, Field(min_length=1)]
    jsonrpc: Literal['2.0']
    result: Any


class NodeHeartbeatParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    active_channels: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    load: tuple[float, float, float]
    max_concurrency: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    state: NodeState
