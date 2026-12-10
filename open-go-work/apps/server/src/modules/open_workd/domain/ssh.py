"""SSH 接入的领域类型与端口。

SSH 只用于「一键接入」这一步:连上去、推运行包、跑安装器,然后断开;
接入后的终端、文件、对话都走节点回连的长连接,与这里无关。
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from modules.open_workd.domain.node import OpenWorkdError


@dataclass(frozen=True)
class SshTarget:
    host: str
    port: int
    user: str


@dataclass(frozen=True)
class SshCredential:
    """凭据只在一次接入任务的协程里流转,不落盘、不写日志。"""

    password: str | None = None
    private_key: str | None = None  # 私钥内容(PEM / OpenSSH)
    key_path: str | None = None  # 控制面机器上的私钥文件路径
    passphrase: str | None = None

    def __repr__(self) -> str:
        # dataclass 默认 repr 会把密码打进日志与 pytest 失败输出
        kind = "password" if self.password else "key"
        return f"SshCredential({kind}, ***)"


class SshError(OpenWorkdError):
    """SSH 阶段的失败基类。"""


class SshUnreachable(SshError):
    """连不上:拒绝连接、超时、域名解析失败、握手前被断开。"""


class SshAuthFailed(SshError):
    """认证失败:密码错、私钥无法解析、私钥口令错、服务端不接受该密钥。"""


class SshConnectionLost(SshError):
    """已建立的连接在命令执行中途断开。"""


class HostKeyChanged(SshError):
    """服务端主机指纹与控制面上次记录的不一致(可能是重装系统,也可能是中间人)。"""

    def __init__(self, fingerprint: str) -> None:
        super().__init__(f"host key changed, server now presents {fingerprint}")
        self.fingerprint = fingerprint


class SshSession(Protocol):
    async def run(
        self, command: str, *, stdin: bytes | None, on_line: Callable[[str], None],
    ) -> int:
        """执行命令:stdin 写完即关闭,stdout 与 stderr 合并后逐行回调,返回退出码。"""
        ...

    async def close(self) -> None: ...


class SshConnector(Protocol):
    async def connect(
        self, target: SshTarget, credential: SshCredential, *, replace_host_key: bool,
    ) -> SshSession: ...
