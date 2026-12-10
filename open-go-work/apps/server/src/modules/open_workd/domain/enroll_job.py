"""一键接入任务的领域类型。"""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Protocol

from modules.open_workd.domain.node import OpenWorkdError
from modules.open_workd.domain.ssh import SshCredential, SshTarget

MAX_LOG_LINES = 300


class JobState(StrEnum):
    CONNECTING = "connecting"
    RUNNING = "running"
    WAITING_ONLINE = "waiting_online"
    ASSESSING = "assessing"
    DONE = "done"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATES = frozenset({JobState.DONE, JobState.FAILED, JobState.CANCELLED})


class ErrorCode(StrEnum):
    BUNDLE_MISSING = "bundle_missing"
    NAME_TAKEN = "name_taken"
    TOO_MANY_JOBS = "too_many_jobs"
    SSH_UNREACHABLE = "ssh_unreachable"
    SSH_AUTH_FAILED = "ssh_auth_failed"
    HOST_KEY_CHANGED = "host_key_changed"
    UNSUPPORTED_PLATFORM = "unsupported_platform"
    NODE_UNAVAILABLE = "node_unavailable"
    ENV_BLOCKED = "env_blocked"
    ALREADY_ENROLLED = "already_enrolled"
    ENROLL_FAILED = "enroll_failed"
    INSTALL_FAILED = "install_failed"
    ONLINE_TIMEOUT = "online_timeout"


@dataclass(frozen=True)
class JobError:
    code: str
    message: str


@dataclass(frozen=True)
class EnrollJobSpec:
    name: str
    label: str
    target: SshTarget
    credential: SshCredential
    work_dir: str
    server_url: str
    replace_host_key: bool = False
    # 吊销同名旧节点、清掉远端旧身份后重新注册(破坏性,界面二次确认)
    reinstall: bool = False


@dataclass(frozen=True)
class LogLine:
    seq: int
    text: str


@dataclass(frozen=True)
class JobView:
    job_id: str
    state: JobState
    step: str | None
    log: list[LogLine]
    error: JobError | None
    assessment: dict[str, Any] | None
    node_id: int | None


class TooManyJobs(OpenWorkdError):
    """同时进行的接入任务已达上限。"""


class BundleMissing(OpenWorkdError):
    """控制面没有可用的节点运行包(未构建、或目录不完整)。"""


@dataclass(frozen=True)
class BundleManifest:
    """节点运行包清单(deploy/node_bundle.py 的产出里服务端用得到的字段)。"""

    version: str
    commit: str
    platform: str  # 如 "linux-x64",远端自检要与它一致
    glibc: str
    file: str
    sha256: str
    size: int

    @property
    def dir_name(self) -> str:
        """远端解压目录名 <版本>-<提交>。"""
        return f"{self.version}-{self.commit}"


class BundleSource(Protocol):
    """节点运行包的来源;缺失或不完整时 manifest() 抛 BundleMissing。"""

    def manifest(self) -> BundleManifest: ...

    def bundle_bytes(self) -> bytes: ...

    def bootstrap_script(self) -> bytes: ...
