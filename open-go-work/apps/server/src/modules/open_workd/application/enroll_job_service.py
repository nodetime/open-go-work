"""一键接入任务:经同一条 SSH 连接依次执行四次命令,把远端 Linux 机器接入为 open-workd 节点。

  1. check    引导脚本自检系统/架构/glibc            (脚本经标准输入)
  2. upload   把节点运行包写到远端 incoming/          (运行包经标准输入)
  3. prepare  找 Node 24(缺才下载)+ 校验解压运行包   (脚本经标准输入)
  4. install  运行包自带的安装器:环境检查、注册、常驻托管  (令牌经标准输入)

SSH 只用于这一步;装完节点自己回连控制面,所以等节点上线之前就可以断开 SSH。
令牌、密码都不进远端命令行,也不进日志与接口响应。
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import shlex
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from modules.open_workd.domain.enroll_job import (
    MAX_LOG_LINES,
    TERMINAL_STATES,
    BundleManifest,
    BundleMissing,  # noqa: F401 - 对外导出:start() 会抛出
    BundleSource,
    EnrollJobSpec,
    ErrorCode,
    JobError,
    JobState,
    JobView,
    LogLine,
    TooManyJobs,
)
from modules.open_workd.domain.node import AssessmentRecord, NodeNameTaken, SshTargetInfo
from modules.open_workd.domain.protocol import EnrollTokenResponse
from modules.open_workd.domain.ssh import (
    HostKeyChanged,
    SshAuthFailed,
    SshConnectionLost,
    SshConnector,
    SshError,
    SshSession,
    SshUnreachable,
)

logger = logging.getLogger(__name__)

DEFAULT_ONLINE_TIMEOUT = 120.0
DEFAULT_JOB_TIMEOUT = 600.0
DEFAULT_MAX_CONCURRENT = 4
DEFAULT_TERMINAL_TTL = 1800.0
DEFAULT_POLL_INTERVAL = 1.0
JOB_ID_BYTES = 12
REDACTED = "***"
UPLOAD_COMMAND = (
    'mkdir -p "$HOME/.open-workd/incoming" && cat > "$HOME/.open-workd/incoming/bundle.tar.gz"'
)

_STEP = re.compile(r"^OGW-STEP (\S+)")
_NODE = re.compile(r"^OGW-NODE path=(?P<path>.+) version=\S+ source=\S+$")
_BUNDLE = re.compile(r"^OGW-BUNDLE dir=(?P<dir>.+)$")
_ENROLLED = re.compile(r"^OGW-ENROLLED node_id=(?P<id>\d+)$")
_ASSESSMENT_PREFIX = "OGW-ASSESSMENT "
_ERROR_PREFIX = "OGW-ERROR "

# (阶段, 退出码) -> 错误码。两个进程的 2、3 含义不同,所以必须带上阶段;
# 表里没有的一律 install_failed。
_EXIT_CODE_ERRORS: dict[tuple[str, int], ErrorCode] = {
    ("check", 4): ErrorCode.UNSUPPORTED_PLATFORM,
    ("prepare", 4): ErrorCode.UNSUPPORTED_PLATFORM,
    ("prepare", 6): ErrorCode.NODE_UNAVAILABLE,
    ("install", 2): ErrorCode.ENV_BLOCKED,
    ("install", 3): ErrorCode.ALREADY_ENROLLED,
    ("install", 5): ErrorCode.ENROLL_FAILED,
}
_FIXED_MESSAGES: dict[ErrorCode, str] = {
    ErrorCode.UNSUPPORTED_PLATFORM: (
        "远端系统或架构不受支持(只支持 glibc >= 2.28 的 Linux x64/arm64),系统信息见日志"
    ),
    ErrorCode.ENV_BLOCKED: "环境检查未通过,修好下面的检查项后重新接入",
}


class EnrollJobHost(Protocol):
    """接入任务需要 OpenWorkdService 提供的那一小部分能力(便于测试替换)。"""

    def issue_enroll_token(self, name: str) -> EnrollTokenResponse: ...

    def has_node_named(self, name: str) -> bool: ...

    def can_resume(self, name: str, host: str, port: int, user: str) -> bool: ...

    def can_replace(self, name: str, host: str, port: int, user: str) -> bool: ...

    async def revoke_for_reinstall(self, name: str) -> None: ...

    def revoked_node_ids_at(self, host: str, port: int, user: str) -> list[int]: ...

    def record_ssh_target(self, node_id: int, target: SshTargetInfo) -> None: ...

    def node_online(self, node_id: int) -> bool: ...

    async def assess_node(self, node_id: int) -> object: ...

    def latest_assessment(self, node_id: int) -> AssessmentRecord | None: ...


class _StageFailed(Exception):
    def __init__(self, error: JobError) -> None:
        super().__init__(error.message)
        self.error = error


@dataclass
class _Job:
    job_id: str
    spec: EnrollJobSpec
    token: str
    state: JobState = JobState.CONNECTING
    step: str | None = None
    log: deque[LogLine] = field(default_factory=lambda: deque(maxlen=MAX_LOG_LINES))
    next_seq: int = 1
    error: JobError | None = None
    assessment: dict[str, Any] | None = None
    node_id: int | None = None
    finished_at: float | None = None
    task: asyncio.Task[None] | None = None
    session: SshSession | None = None
    # 当前阶段从远端输出里解析出的标记
    steps_seen: set[str] = field(default_factory=set)
    node_bin: str | None = None
    bundle_dir: str | None = None
    last_error_line: str | None = None


def _ssh_error(error: SshError) -> JobError:
    if isinstance(error, HostKeyChanged):
        message = (
            f"服务器主机指纹与上次记录的不一致(现在是 {error.fingerprint});"
            "确认无误后可「信任新指纹并重试」"
        )
        return JobError(ErrorCode.HOST_KEY_CHANGED, message)
    if isinstance(error, SshAuthFailed):
        return JobError(ErrorCode.SSH_AUTH_FAILED, str(error))
    if isinstance(error, SshUnreachable):
        return JobError(ErrorCode.SSH_UNREACHABLE, str(error))
    return JobError(ErrorCode.INSTALL_FAILED, f"SSH 连接中断: {error}")


class EnrollJobService:
    def __init__(
        self,
        host: EnrollJobHost,
        connector: SshConnector,
        bundles: BundleSource,
        *,
        clock: Callable[[], float] = time.monotonic,
        online_timeout: float = DEFAULT_ONLINE_TIMEOUT,
        job_timeout: float = DEFAULT_JOB_TIMEOUT,
        max_concurrent: int = DEFAULT_MAX_CONCURRENT,
        terminal_ttl: float = DEFAULT_TERMINAL_TTL,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        installer_extra_args: tuple[str, ...] = (),
        node_replaced: Callable[[int, int], object] | None = None,
    ) -> None:
        self._host, self._connector, self._bundles = host, connector, bundles
        self._clock = clock
        self._online_timeout, self._job_timeout = online_timeout, job_timeout
        self._max_concurrent, self._terminal_ttl = max_concurrent, terminal_ttl
        self._poll_interval = poll_interval
        self._installer_extra_args = installer_extra_args
        # 重装成功后回调 (旧节点 id, 新节点 id):由装配方负责把项目迁到新节点
        self._node_replaced = node_replaced
        self._jobs: dict[str, _Job] = {}

    # --- 对外 ---

    def start(self, spec: EnrollJobSpec) -> str:
        """校验、签发令牌并在后台开跑;必须在事件循环里调用。"""
        self._purge()
        manifest = self._bundles.manifest()
        active = [job for job in self._jobs.values() if job.state not in TERMINAL_STATES]
        if any(job.spec.name == spec.name for job in active):
            raise NodeNameTaken(f"node name already in use: {spec.name}")
        if self._host.has_node_named(spec.name):
            target = spec.target
            # 同名节点是上次接入留下的半成品(离线、同一 SSH 目标)就放行去续装;
            # 重装则要求它确实来自这个 SSH 目标,才允许后面去吊销它
            allowed = (
                self._host.can_replace(spec.name, target.host, target.port, target.user)
                if spec.reinstall
                else self._host.can_resume(spec.name, target.host, target.port, target.user)
            )
            if not allowed:
                raise NodeNameTaken(f"node name already in use: {spec.name}")
        if len(active) >= self._max_concurrent:
            raise TooManyJobs(f"too many concurrent enroll jobs (limit {self._max_concurrent})")
        job = _Job(
            job_id=secrets.token_urlsafe(JOB_ID_BYTES),
            spec=spec,
            token=self._host.issue_enroll_token(spec.name).token,
        )
        self._jobs[job.job_id] = job
        job.task = asyncio.create_task(self._run(job, manifest))
        job.task.add_done_callback(lambda task: self._on_task_done(job, task))
        logger.info(
            "enroll job started: job=%s name=%s host=%s", job.job_id, spec.name, spec.target.host
        )
        return job.job_id

    def get(self, job_id: str) -> JobView | None:
        self._purge()
        job = self._jobs.get(job_id)
        if job is None:
            return None
        return JobView(
            job_id=job.job_id,
            state=job.state,
            step=job.step,
            log=list(job.log),
            error=job.error,
            assessment=dict(job.assessment) if job.assessment is not None else None,
            node_id=job.node_id,
        )

    def cancel(self, job_id: str) -> bool:
        job = self._jobs.get(job_id)
        if job is None or job.state in TERMINAL_STATES or job.task is None:
            return False
        job.task.cancel()
        return True

    # --- 生命周期 ---

    def _purge(self) -> None:
        now = self._clock()
        expired = [
            job_id
            for job_id, job in self._jobs.items()
            if job.finished_at is not None and now - job.finished_at > self._terminal_ttl
        ]
        for job_id in expired:
            del self._jobs[job_id]

    def _finish(self, job: _Job, state: JobState, error: JobError | None = None) -> None:
        job.state, job.error, job.finished_at = state, error, self._clock()
        logger.info(
            "enroll job finished: job=%s state=%s code=%s",
            job.job_id,
            state.value,
            error.code if error else "-",
        )

    def _on_task_done(self, job: _Job, task: asyncio.Task[None]) -> None:
        """兜底:任务在 _run 的 try 之前就被取消(刚 start 就 cancel)时,_run 里的处理一行都没跑到,
        不补这一步任务会永远停在 connecting。"""
        if job.state not in TERMINAL_STATES and task.cancelled():
            self._finish(job, JobState.CANCELLED)

    async def _run(self, job: _Job, manifest: BundleManifest) -> None:
        try:
            async with asyncio.timeout(self._job_timeout):
                await self._execute(job, manifest)
            # 成功后 step 收尾为 done;失败时 step 停在出错的那一步,界面据此标红
            job.step = "done"
            self._finish(job, JobState.DONE)
        except asyncio.CancelledError:
            # 用户取消是正常终态,不再向上抛
            self._finish(job, JobState.CANCELLED)
        except _StageFailed as failure:
            self._finish(job, JobState.FAILED, failure.error)
        except TimeoutError:
            message = f"接入超过 {self._job_timeout:g} 秒仍未完成,已中止"
            self._finish(job, JobState.FAILED, JobError(ErrorCode.INSTALL_FAILED, message))
        except Exception as error:
            logger.exception("enroll job crashed: job=%s", job.job_id)
            code = JobError(ErrorCode.INSTALL_FAILED, f"控制面内部错误: {type(error).__name__}")
            self._finish(job, JobState.FAILED, code)
        finally:
            await self._close(job)

    async def _close(self, job: _Job) -> None:
        session, job.session = job.session, None
        if session is None:
            return
        try:
            await session.close()
        except Exception:
            logger.warning("closing ssh session failed: job=%s", job.job_id, exc_info=True)

    async def _execute(self, job: _Job, manifest: BundleManifest) -> None:
        spec = job.spec
        job.step = "connecting"
        try:
            job.session = await self._connector.connect(
                spec.target,
                spec.credential,
                replace_host_key=spec.replace_host_key,
            )
        except SshError as error:
            raise _StageFailed(_ssh_error(error)) from error
        job.state = JobState.RUNNING

        script = self._bundles.bootstrap_script()
        await self._stage(job, "check", f"sh -s -- check {shlex.quote(manifest.platform)}", script)
        if "preflight" not in job.steps_seen:
            raise _StageFailed(JobError(ErrorCode.INSTALL_FAILED, "引导脚本没有完成系统自检"))

        await self._stage(job, "upload", UPLOAD_COMMAND, self._bundles.bundle_bytes())

        prepare = (
            f"sh -s -- prepare {shlex.quote(manifest.dir_name)} {shlex.quote(manifest.sha256)}"
        )
        await self._stage(job, "prepare", prepare, script)
        if job.node_bin is None or job.bundle_dir is None:
            raise _StageFailed(
                JobError(ErrorCode.INSTALL_FAILED, "引导脚本没有报告 Node 与运行包位置")
            )

        if spec.reinstall and self._host.has_node_named(spec.name):
            # 吊销是破坏性的:放在 SSH 连上、自检与解压都通过、马上要装的时候才做,
            # 连不上机器就不会白白丢掉一个好节点
            await self._host.revoke_for_reinstall(spec.name)
        await self._install(job)
        if spec.reinstall:
            self._move_projects(job)
        # 节点已经注册并常驻:SSH 到此为止,后面只等它自己回连
        await self._close(job)
        await self._wait_online(job)
        await self._assess(job)

    def _move_projects(self, job: _Job) -> None:
        """重装成功后,把同一 SSH 目标上所有已吊销旧节点的项目迁到新节点。"""
        if self._node_replaced is None or job.node_id is None:
            return
        target = job.spec.target
        for old_id in self._host.revoked_node_ids_at(target.host, target.port, target.user):
            try:
                self._node_replaced(old_id, job.node_id)
            except Exception:
                logger.exception(
                    "moving projects failed: job=%s old=%s new=%s", job.job_id, old_id, job.node_id
                )

    # --- 阶段 ---

    async def _stage(self, job: _Job, stage: str, command: str, stdin: bytes) -> None:
        job.steps_seen.clear()
        session = job.session
        assert session is not None
        try:
            code = await session.run(
                command, stdin=stdin, on_line=lambda line: self._on_line(job, line)
            )
        except SshError as error:
            raise _StageFailed(_ssh_error(error)) from error
        if code != 0:
            raise _StageFailed(self._exit_error(job, stage, code))

    async def _install(self, job: _Job) -> None:
        assert job.session is not None and job.node_bin is not None and job.bundle_dir is not None
        spec = job.spec
        command = " ".join(
            [
                shlex.quote(job.node_bin),
                shlex.quote(f"{job.bundle_dir}/src/cli.ts"),
                "install",
                "--server",
                shlex.quote(spec.server_url),
                "--name",
                shlex.quote(spec.name),
                "--label",
                shlex.quote(spec.label),
                "--work-dir",
                shlex.quote(spec.work_dir),
                "--node-bin",
                shlex.quote(job.node_bin),
                *(shlex.quote(arg) for arg in self._installer_extra_args),
                *(("--reinstall",) if spec.reinstall else ()),
            ]
        )
        job.steps_seen.clear()
        try:
            code = await job.session.run(
                command,
                stdin=f"{job.token}\n".encode(),
                on_line=lambda line: self._on_line(job, line),
            )
        except SshConnectionLost as lost:
            if job.node_id is None:
                raise _StageFailed(_ssh_error(lost)) from lost
            # 注册已成功、只是 SSH 之后才断:报失败会让用户重复注册,继续等节点上线才对
            logger.warning("ssh lost after enrollment, waiting for node: job=%s", job.job_id)
            return
        except SshError as error:
            raise _StageFailed(_ssh_error(error)) from error
        if code != 0:
            raise _StageFailed(self._exit_error(job, "install", code))
        if job.node_id is None:
            raise _StageFailed(JobError(ErrorCode.INSTALL_FAILED, "安装器没有报告注册结果"))

    async def _wait_online(self, job: _Job) -> None:
        assert job.node_id is not None
        job.state, job.step = JobState.WAITING_ONLINE, "waiting_online"
        deadline = asyncio.get_running_loop().time() + self._online_timeout
        while not self._host.node_online(job.node_id):
            if asyncio.get_running_loop().time() >= deadline:
                message = (
                    f"节点已安装,但 {self._online_timeout:g} 秒内没有回连控制面;"
                    f"请检查远端能否访问回连地址 {job.spec.server_url}"
                )
                raise _StageFailed(JobError(ErrorCode.ONLINE_TIMEOUT, message))
            await asyncio.sleep(self._poll_interval)

    async def _assess(self, job: _Job) -> None:
        assert job.node_id is not None
        job.state, job.step = JobState.ASSESSING, "assessing"
        try:
            await self._host.assess_node(job.node_id)
        except Exception:
            logger.warning(
                "re-assess failed, using stored assessment: job=%s", job.job_id, exc_info=True
            )
        record = self._host.latest_assessment(job.node_id)
        if record is not None:
            job.assessment = {
                "verdict": record.verdict,
                "checked_at": record.checked_at.isoformat(),
                "items": json.loads(record.items_json),
            }

    # --- 解析与错误 ---

    def _exit_error(self, job: _Job, stage: str, code: int) -> JobError:
        error_code = _EXIT_CODE_ERRORS.get((stage, code), ErrorCode.INSTALL_FAILED)
        message = _FIXED_MESSAGES.get(error_code) or job.last_error_line or self._log_tail(job)
        return JobError(
            error_code,
            f"{message}(退出码 {code})" if error_code is ErrorCode.INSTALL_FAILED else message,
        )

    @staticmethod
    def _log_tail(job: _Job) -> str:
        return job.log[-1].text if job.log else f"{job.spec.target.host} 上的命令失败,没有输出"

    def _on_line(self, job: _Job, raw: str) -> None:
        """令牌先脱敏再入日志与解析:远端回显令牌也不会漏出去。"""
        text = raw.replace(job.token, REDACTED)
        job.log.append(LogLine(job.next_seq, text))
        job.next_seq += 1
        if step := _STEP.match(text):
            job.step = step.group(1)
            job.steps_seen.add(step.group(1))
        elif match := _NODE.match(text):
            job.node_bin = match.group("path")
        elif match := _BUNDLE.match(text):
            job.bundle_dir = match.group("dir")
        elif match := _ENROLLED.match(text):
            self._on_enrolled(job, int(match.group("id")))
        elif text.startswith(_ASSESSMENT_PREFIX):
            self._on_assessment(job, text[len(_ASSESSMENT_PREFIX) :])
        elif text.startswith(_ERROR_PREFIX):
            job.last_error_line = text[len(_ERROR_PREFIX) :]

    def _on_enrolled(self, job: _Job, node_id: int) -> None:
        job.node_id = node_id
        credential = job.spec.credential
        target = SshTargetInfo(
            host=job.spec.target.host,
            port=job.spec.target.port,
            user=job.spec.target.user,
            auth="password" if credential.password else "key",
            key_path=credential.key_path,
        )
        try:
            self._host.record_ssh_target(node_id, target)
        except Exception:
            logger.exception("saving ssh target failed: job=%s node_id=%s", job.job_id, node_id)

    @staticmethod
    def _on_assessment(job: _Job, payload: str) -> None:
        try:
            parsed = json.loads(payload)
        except ValueError:
            logger.warning("unparseable OGW-ASSESSMENT line: job=%s", job.job_id)
            return
        if isinstance(parsed, dict):
            job.assessment = parsed
