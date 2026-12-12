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


class InstallKind(StrEnum):
    none = 'none'
    managed = 'managed'
    npm_global = 'npm_global'
    native = 'native'
    unknown = 'unknown'


class ClaudeInspectParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )


class FinishedAtMs(RootModel[int]):
    root: Annotated[int, Field(ge=0, le=9007199254740991)]


class State(StrEnum):
    running = 'running'
    done = 'done'
    failed = 'failed'


class ClaudeUpgradeJob(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    after_version: str | None
    before_version: str | None
    changed: bool
    error: str | None
    finished_at_ms: FinishedAtMs | None
    lines: list[str]
    lines_total: Annotated[int, Field(ge=0, le=9007199254740991)]
    started_at_ms: Annotated[int, Field(ge=0, le=9007199254740991)]
    state: State


class ClaudeUpgradeParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )


class ClaudeUpgradeResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    bin: str | None
    command: str
    found: bool
    install_kind: InstallKind
    job: ClaudeUpgradeJob | None
    prefix: str | None
    version: str | None


class Label(StrEnum):
    local = 'local'
    remote = 'remote'


class EnrollRequest(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    assessment: Assessment
    label: Label | None = None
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


class Kind(StrEnum):
    file = 'file'
    dir = 'dir'
    symlink = 'symlink'


class FsEntry(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    kind: Kind
    mtime_ms: Annotated[int, Field(ge=0, le=9007199254740991)]
    name: str
    path: Annotated[str, Field(min_length=1)]
    size: Annotated[int, Field(ge=0, le=9007199254740991)]


class FsListParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    depth: Annotated[int | None, Field(ge=1, le=3)] = None
    path: Annotated[str, Field(min_length=1)]


class FsListResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    entries: list[FsEntry]


class FsMkdirParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    path: Annotated[str, Field(min_length=1)]


class FsMkdirResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class FsReadParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    length: Annotated[int | None, Field(ge=1, le=8388608)] = None
    offset: Annotated[int | None, Field(ge=0, le=9007199254740991)] = None
    path: Annotated[str, Field(min_length=1)]


class FsReadResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    data_base64: str
    total_size: Annotated[int, Field(ge=0, le=9007199254740991)]


class FsRemoveParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    path: Annotated[str, Field(min_length=1)]
    recursive: bool


class FsRemoveResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class FsRenameParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    from_: Annotated[str, Field(alias='from', min_length=1)]
    to: Annotated[str, Field(min_length=1)]


class FsRenameResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class FsStatParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    path: Annotated[str, Field(min_length=1)]


class FsStatResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    kind: Kind
    mtime_ms: Annotated[int, Field(ge=0, le=9007199254740991)]
    name: str
    path: Annotated[str, Field(min_length=1)]
    size: Annotated[int, Field(ge=0, le=9007199254740991)]


class Mode(StrEnum):
    create = 'create'
    overwrite = 'overwrite'


class FsWriteParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    data_base64: str
    mode: Mode
    path: Annotated[str, Field(min_length=1)]


class FsWriteResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class GitRunParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    args: list[str]
    cwd: Annotated[str, Field(min_length=1)]
    timeout_ms: Annotated[int | None, Field(ge=1, le=9007199254740991)] = None


class GitRunResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    code: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    stderr: str
    stdout: str


class ModelSource(StrEnum):
    gateway = 'gateway'
    subscription = 'subscription'


class GovConfigureParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    inherit_local_resources: bool | None = None
    max_concurrency: Annotated[int | None, Field(ge=1, le=8)] = None
    model_source: ModelSource | None = None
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


class Memory(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    available_bytes: Annotated[int, Field(ge=0, le=9007199254740991)]
    process_rss_bytes: Annotated[int, Field(ge=0, le=9007199254740991)]
    total_bytes: Annotated[int, Field(ge=0, le=9007199254740991)]


class Channel(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: str
    max_seq: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class SessionInventory(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    pending_exit: list[str]
    running: list[str]


class WorkDir(RootModel[str]):
    root: Annotated[str, Field(min_length=1)]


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
    session_inventory: SessionInventory | None = None
    work_dirs: list[WorkDir] | None = None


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


class PacksManifestParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )


class Pack(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    name: Annotated[str, Field(min_length=1)]
    sha256: Annotated[str, Field(pattern='^[0-9a-f]{64}$')]


class PacksManifestResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    packs: list[Pack]


class File(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    data_base64: str
    mode: Annotated[int, Field(ge=0, le=9007199254740991)]
    path: Annotated[str, Field(min_length=1)]


class PacksPutParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    files: list[File]
    name: Annotated[str, Field(min_length=1)]
    sha256: Annotated[str, Field(pattern='^[0-9a-f]{64}$')]


class PacksPutResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class PtyCloseParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    pty_id: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,64}$')]


class PtyCloseResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class PtyExitParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    code: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    pty_id: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,64}$')]


class PtyInputParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    data_base64: str
    pty_id: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,64}$')]


class PtyOpenParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    cols: Annotated[int, Field(ge=1, le=9007199254740991)]
    cwd: Annotated[str, Field(min_length=1)]
    pty_id: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,64}$')]
    rows: Annotated[int, Field(ge=1, le=9007199254740991)]


class PtyOpenResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class PtyOutputParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    data_base64: str
    pty_id: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,64}$')]


class PtyResizeParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    cols: Annotated[int, Field(ge=1, le=9007199254740991)]
    pty_id: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,64}$')]
    rows: Annotated[int, Field(ge=1, le=9007199254740991)]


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


class SessionCloseStdinParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,128}$')]


class Code(RootModel[int]):
    root: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class SessionExitParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,128}$')]
    code: Code | None
    signal: str | None
    stderr_tail: str


class SessionInputParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,128}$')]
    data: str


class SessionOutputParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: str
    data: str
    seq: Annotated[int, Field(ge=1, le=9007199254740991)]
    ts: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class Signal(StrEnum):
    SIGINT = 'SIGINT'
    SIGTERM = 'SIGTERM'
    SIGKILL = 'SIGKILL'


class SessionSignalParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,128}$')]
    signal: Signal


class SessionSignalResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class SessionStartParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    channel: Annotated[str, Field(pattern='^[A-Za-z0-9._-]{1,128}$')]
    claude_args: list[str]
    cwd: Annotated[str, Field(min_length=1)]
    env: dict[str, str]
    model_source: ModelSource
    resume_session_id: str | None = None


class SessionStartResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    pid: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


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


class TranscriptFile(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    mtime_ms: Annotated[int, Field(ge=0, le=9007199254740991)]
    rel: Annotated[
        str,
        Field(pattern='^[0-9a-fA-F-]{36}(\\.jsonl|(\\/[A-Za-z0-9_][A-Za-z0-9._-]*)+)$'),
    ]
    size: Annotated[int, Field(ge=0, le=9007199254740991)]


class TranscriptListParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    cwd: Annotated[str, Field(min_length=1)]
    session_id: Annotated[
        str,
        Field(
            pattern='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
        ),
    ]


class TranscriptListResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    files: Annotated[list[TranscriptFile], Field(max_length=2000)]
    truncated: bool


class TranscriptReadParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    cwd: Annotated[str, Field(min_length=1)]
    length: Annotated[int, Field(ge=1, le=8388608)]
    offset: Annotated[int, Field(ge=0, le=9007199254740991)]
    rel: Annotated[
        str,
        Field(pattern='^[0-9a-fA-F-]{36}(\\.jsonl|(\\/[A-Za-z0-9_][A-Za-z0-9._-]*)+)$'),
    ]
    session_id: Annotated[
        str,
        Field(
            pattern='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
        ),
    ]


class TranscriptReadResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    data_base64: str
    total_size: Annotated[int, Field(ge=0, le=9007199254740991)]


class TranscriptTruncateParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    cwd: Annotated[str, Field(min_length=1)]
    expected_size: Annotated[int, Field(ge=0, le=9007199254740991)]
    length: Annotated[int, Field(ge=0, le=9007199254740991)]
    session_id: Annotated[
        str,
        Field(
            pattern='^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$'
        ),
    ]


class TranscriptTruncateResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    ok: Literal[True]


class TunnelCancelParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    stream_id: Annotated[str, Field(min_length=1)]


class TunnelChunkParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    data_base64: str
    seq: Annotated[int, Field(ge=0, le=9007199254740991)]
    stream_id: Annotated[str, Field(min_length=1)]


class TunnelEndParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    error: str | None = None
    stream_id: Annotated[str, Field(min_length=1)]


class Target(StrEnum):
    gateway = 'gateway'
    approvals = 'approvals'


class TunnelRequestParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    body_base64: str
    headers: dict[str, str]
    method: Annotated[str, Field(min_length=1)]
    path: Annotated[str, Field(min_length=1)]
    stream_id: Annotated[str, Field(min_length=1)]
    target: Target


class TunnelRequestResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    headers: dict[str, str]
    status: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]


class ClaudeInfo(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    bin: str | None
    command: str
    found: bool
    install_kind: InstallKind
    job: ClaudeUpgradeJob | None
    prefix: str | None
    version: str | None


class ClaudeInspectResult(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    bin: str | None
    command: str
    found: bool
    install_kind: InstallKind
    job: ClaudeUpgradeJob | None
    prefix: str | None
    version: str | None


class NodeHeartbeatParams(BaseModel):
    model_config = ConfigDict(
        extra='forbid',
    )
    active_channels: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    load: tuple[float, float, float]
    max_concurrency: Annotated[int, Field(ge=-9007199254740991, le=9007199254740991)]
    memory: Memory | None = None
    state: NodeState
