"""远端执行门面:控制面各执行接缝(CC 进程、文件、git、终端)拿到的节点侧实现都从这里出。

- start_session:session.start 起节点上的 claude,返回 Process 同形的 RemoteProcess;
  先登记 ExecHub 再发请求,首行输出不会早于订阅到达而丢。
- browser / git_runner / terminal:按 node_id 绑定的 fs.* / git.run / pty.* 适配器。
- model_source:取节点落库的模型来源(D15),runner 据此决定是否带 --model。
"""
from __future__ import annotations

import logging
import uuid
from typing import Any, Final

from application.ports import GitCommandResult
from modules.open_workd.application.connection_registry import ConnectionRegistry
from modules.open_workd.application.exec_hub import ExecHub
from modules.open_workd.application.remote_files import RemoteFileBrowser
from modules.open_workd.application.remote_process import NodeTransport, RemoteProcess
from modules.open_workd.application.remote_pty import RemotePtyTerminal
from modules.open_workd.domain.node import NodeNotFound, OpenWorkdError, RemoteLaunchError
from modules.open_workd.domain.ports import OpenWorkdStore
from modules.open_workd.domain.protocol import GitRunResult, SessionStartResult

logger = logging.getLogger(__name__)

SESSION_START_TIMEOUT_SECONDS: Final = 30.0
# git.run 自带超时(timeout_ms);RPC 等待在其上留余量,避免节点已应答而控制面先放弃
GIT_RPC_MARGIN_SECONDS: Final = 10.0
MS_PER_SECOND: Final = 1000
CHANNEL_PREFIX: Final = "cc-"
GIT_CONFIG_FLAG: Final = "-c"


class RemoteGitRunner:
    """GitCommandRunner 的节点实现。

    节点拒绝任何 `-c`(防 core.sshCommand / core.hooksPath 注入),GitOps 唯一用到的
    `-c core.quotepath=false` 在这里剥掉:代价是远端非 ASCII 路径以 git 转义形式展示。
    """

    def __init__(self, transport: NodeTransport) -> None:
        self._transport = transport

    async def run(self, cwd: str | None, args: list[str], timeout: int) -> GitCommandResult:
        if cwd is None:
            raise ValueError("remote git requires a working directory")
        params = {
            "cwd": cwd,
            "args": _strip_config_overrides(args),
            "timeout_ms": timeout * MS_PER_SECOND,
        }
        raw = await self._transport.request(
            "git.run", params, timeout + GIT_RPC_MARGIN_SECONDS
        )
        result = GitRunResult.model_validate(raw)
        return GitCommandResult(result.code, result.stdout, result.stderr)


def _strip_config_overrides(args: list[str]) -> list[str]:
    out: list[str] = []
    skip_next = False
    for arg in args:
        if skip_next:
            skip_next = False
            continue
        if arg == GIT_CONFIG_FLAG:
            skip_next = True
            continue
        out.append(arg)
    return out


class RemoteExec:
    def __init__(self, registry: ConnectionRegistry, hub: ExecHub, store: OpenWorkdStore) -> None:
        self._registry = registry
        self._hub = hub
        self._store = store

    def transport(self, node_id: int) -> NodeTransport:
        return NodeTransport(self._registry, node_id)

    def model_source(self, node_id: int) -> str:
        node = self._store.get_node(node_id)
        if node is None:
            raise NodeNotFound(f"node {node_id} not found")
        return node.model_source

    async def start_session(
        self, node_id: int, claude_args: list[str], cwd: str, env: dict[str, str]
    ) -> RemoteProcess:
        """失败一律抛 RemoteLaunchError(OSError 族):runner 对本地 spawn 失败的处理原样适用。"""
        channel = CHANNEL_PREFIX + uuid.uuid4().hex
        process = RemoteProcess(self.transport(node_id), channel, self._hub)
        self._hub.subscribe_session(node_id, channel, process)
        params: dict[str, Any] = {
            "channel": channel,
            "cwd": cwd,
            "claude_args": claude_args,
            "env": env,
        }
        try:
            params["model_source"] = self.model_source(node_id)
            raw = await self._registry.request(
                node_id, "session.start", params, SESSION_START_TIMEOUT_SECONDS
            )
            process.pid = SessionStartResult.model_validate(raw).pid
        except OpenWorkdError as exc:
            self._hub.unsubscribe_session(node_id, channel)
            logger.warning(
                "open-workd node %s session.start failed: %s", node_id, type(exc).__name__
            )
            raise RemoteLaunchError(f"归属机器无法启动 claude:{exc}") from exc
        logger.info("open-workd node %s session started: channel=%s", node_id, channel)
        return process

    def browser(self, node_id: int, root: str) -> RemoteFileBrowser:
        return RemoteFileBrowser(self.transport(node_id), root)

    def git_runner(self, node_id: int) -> RemoteGitRunner:
        return RemoteGitRunner(self.transport(node_id))

    def terminal(self, node_id: int, cwd: str) -> RemotePtyTerminal:
        return RemotePtyTerminal(self.transport(node_id), self._hub, cwd)
