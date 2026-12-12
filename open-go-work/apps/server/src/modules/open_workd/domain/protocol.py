"""open-workd 协议手写薄层:重导出生成模型 + 协议常量。

Why 常量手写而非生成:JSON Schema 表达不了超时/限额/错误码这类运行期数值;
数值以 TS 侧 packages/open-workd-protocol/src/constants.ts 为准,
tests/unit/test_open_workd_protocol_contract.py 会逐项比对,防止两侧漂移。
"""
from typing import Final

from modules.open_workd.domain.protocol_gen import (  # noqa: F401
    Assessment,
    Auth,
    Challenge,
    EnrollRequest,
    EnrollResponse,
    EnrollTokenRequest,
    EnrollTokenResponse,
    ErrorResponse,
    FsEntry,
    FsListParams,
    FsListResult,
    FsMkdirParams,
    FsMkdirResult,
    FsReadParams,
    FsReadResult,
    FsRemoveParams,
    FsRemoveResult,
    FsRenameParams,
    FsRenameResult,
    FsStatParams,
    FsStatResult,
    FsWriteParams,
    FsWriteResult,
    GitRunParams,
    GitRunResult,
    GovConfigureParams,
    GovConfigureResult,
    GovDisconnectParams,
    GovDisconnectResult,
    GovRevokeParams,
    GovRevokeResult,
    NodeAssessParams,
    NodeAssessResult,
    NodeHeartbeatParams,
    NodeHelloParams,
    NodeHelloResult,
    NodeState,
    Notification,
    PacksManifestParams,
    PacksManifestResult,
    PacksPutParams,
    PacksPutResult,
    PtyCloseParams,
    PtyCloseResult,
    PtyExitParams,
    PtyInputParams,
    PtyOpenParams,
    PtyOpenResult,
    PtyOutputParams,
    PtyResizeParams,
    Ready,
    Rejected,
    Request,
    SessionCloseStdinParams,
    SessionExitParams,
    SessionInputParams,
    SessionOutputParams,
    SessionSignalParams,
    SessionSignalResult,
    SessionStartParams,
    SessionStartResult,
    StreamAckParams,
    StreamResumeParams,
    StreamResumeResult,
    SuccessResponse,
    TranscriptFile,
    TranscriptListParams,
    TranscriptListResult,
    TranscriptReadParams,
    TranscriptReadResult,
    TranscriptTruncateParams,
    TranscriptTruncateResult,
    TunnelCancelParams,
    TunnelChunkParams,
    TunnelEndParams,
    TunnelRequestParams,
    TunnelRequestResult,
)

PROTOCOL_VERSION: Final = 2
WS_PATH: Final = "/api/open-workd/ws"

MIB: Final = 1024 * 1024

HANDSHAKE_TIMEOUT_SECONDS: Final = 10
SIGNATURE_WINDOW_SECONDS: Final = 60
HEARTBEAT_INTERVAL_SECONDS: Final = 30
STALE_AFTER_SECONDS: Final = 90
RECONNECT_BACKOFF_INITIAL_SECONDS: Final = 1
RECONNECT_BACKOFF_MAX_SECONDS: Final = 60
RECONNECT_JITTER_RATIO: Final = 0.2
ENROLL_TOKEN_TTL_SECONDS: Final = 600

SEGMENT_ROLL_BYTES: Final = 64 * MIB
UNACKED_BACKLOG_MAX_BYTES: Final = 256 * MIB
STREAM_RETENTION_DAYS_AFTER_ACKED: Final = 7

MAX_CONCURRENCY_MIN: Final = 1
MAX_CONCURRENCY_MAX: Final = 8
ENROLL_NAME_MAX_LENGTH: Final = 64
ENROLL_LABELS: Final = ("local", "remote")

FS_READ_MAX_BYTES: Final = 8 * MIB
PACK_MAX_BYTES: Final = 32 * MIB
FS_LIST_DEPTH_MIN: Final = 1
FS_LIST_DEPTH_MAX: Final = 3

CHANNEL_PATTERN: Final = "^[A-Za-z0-9._-]{1,128}$"
PTY_ID_PATTERN: Final = "^[A-Za-z0-9._-]{1,64}$"
SHA256_PATTERN: Final = "^[0-9a-f]{64}$"

MODEL_SOURCES: Final = ("gateway", "subscription")
TUNNEL_TARGETS: Final = ("gateway", "approvals")
SESSION_SIGNALS: Final = ("SIGINT", "SIGTERM", "SIGKILL")
FS_WRITE_MODES: Final = ("create", "overwrite")
FS_ENTRY_KINDS: Final = ("file", "dir", "symlink")
GIT_ALLOWED_SUBCOMMANDS: Final = (
    "rev-parse", "init", "remote", "ls-remote", "fetch", "checkout", "branch", "status",
    "diff", "add", "commit", "log", "clean", "push", "pull",
)

ERROR_UNAUTHENTICATED: Final = -32001
ERROR_PATH_OUT_OF_BOUNDS: Final = -32002
ERROR_CONCURRENCY_FULL: Final = -32003
ERROR_CHANNEL_NOT_FOUND: Final = -32004
ERROR_VERSION_INCOMPATIBLE: Final = -32005
ERROR_HARNESS_UNAVAILABLE: Final = -32006
ERROR_ASSESSMENT_NOT_PASSED: Final = -32007
ERROR_DOCKER_UNAVAILABLE: Final = -32008
ERROR_DEPLOY_FAILED: Final = -32009
ERROR_TRANSCRIPT_CHANGED: Final = -32010

# 仅测试用的评估伪造开关的标记:节点在 hello capabilities 中带 DOCTOR_FAKE_CAPABILITY,
# 在评估 items 中带 DOCTOR_FAKE_ITEM_ID(注册请求无 capabilities 字段,只能走 items)。
# 源头是 TS constants.ts 的 DOCTOR_FAKE,契约测试逐项比对:改名漂移会让生产拒绝静默失效
DOCTOR_FAKE_CAPABILITY: Final = "doctor-fake"
DOCTOR_FAKE_ITEM_ID: Final = "doctor_fake"
