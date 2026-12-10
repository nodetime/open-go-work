"""基于 asyncssh 的 SSH 连接器。

刻意关掉 asyncssh 的「贴心」默认:控制面机器上的 ~/.ssh/config、默认私钥、ssh-agent
都不能参与接入,否则密码认证会被某把默认私钥抢先,或者连到别的主机别名上。
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

import asyncssh
from asyncssh.public_key import get_default_public_key_algs

from modules.open_workd.domain.ssh import (
    HostKeyChanged,
    SshAuthFailed,
    SshConnectionLost,
    SshConnector,
    SshCredential,
    SshSession,
    SshTarget,
    SshUnreachable,
)
from modules.open_workd.infrastructure.ssh_host_keys import HostKeyStore, HostKeyVerdict

logger = logging.getLogger(__name__)

STDIN_CHUNK_BYTES = 1 << 16
_NO_TRUSTED_HOSTS = asyncssh.import_known_hosts("")
_PLAIN_HOST_KEY_ALGS = [
    alg.decode() if isinstance(alg, bytes) else alg
    for alg in get_default_public_key_algs()
]
UNKNOWN_EXIT_STATUS = -1


class _HostKeyClient(asyncssh.SSHClient):
    """主机指纹的信任决策:首次记住,变了拒绝(除非调用方明确要求覆盖)。"""

    def __init__(self, store: HostKeyStore, host: str, port: int, replace: bool) -> None:
        self._store, self._host, self._port, self._replace = store, host, port, replace
        self.rejected_fingerprint: str | None = None

    def validate_host_public_key(
        self, host: str, addr: str, port: int, key: asyncssh.SSHKey,
    ) -> bool:
        fingerprint = key.get_fingerprint()
        verdict = self._store.verify(self._host, self._port, fingerprint)
        if verdict is HostKeyVerdict.SAME:
            return True
        if verdict is HostKeyVerdict.NEW or self._replace:
            self._store.remember(self._host, self._port, fingerprint)
            return True
        self.rejected_fingerprint = fingerprint
        return False


class _Session(SshSession):
    def __init__(self, connection: asyncssh.SSHClientConnection) -> None:
        self._connection = connection

    async def run(
        self, command: str, *, stdin: bytes | None, on_line: Callable[[str], None],
    ) -> int:
        try:
            process = await self._connection.create_process(
                command, encoding=None, stderr=asyncssh.STDOUT,
            )
            feeder = asyncio.create_task(_feed(process, stdin))
            try:
                while line := await process.stdout.readline():
                    on_line(line.decode("utf-8", errors="replace").rstrip("\r\n"))
                await feeder
                await process.wait()
            finally:
                feeder.cancel()
        except (asyncssh.DisconnectError, asyncssh.ConnectionLost, OSError) as error:
            raise SshConnectionLost(f"SSH connection lost: {error}") from error
        status = process.exit_status
        if status is None:
            # 被信号杀掉或通道被强行关闭:没有退出码就不能当成功
            raise SshConnectionLost("remote command ended without an exit status")
        return status

    async def close(self) -> None:
        self._connection.close()
        await self._connection.wait_closed()


async def _feed(process: asyncssh.SSHClientProcess[bytes], data: bytes | None) -> None:
    """分块写 stdin 并 drain:一次写入几十 MB 运行包会撑爆内存与 SSH 窗口。"""
    if data:
        for offset in range(0, len(data), STDIN_CHUNK_BYTES):
            process.stdin.write(data[offset : offset + STDIN_CHUNK_BYTES])
            await process.stdin.drain()
    process.stdin.write_eof()


def _load_client_keys(credential: SshCredential) -> list[asyncssh.SSHKey]:
    try:
        if credential.private_key:
            return [asyncssh.import_private_key(credential.private_key, credential.passphrase)]
        if credential.key_path:
            return [asyncssh.read_private_key(credential.key_path, credential.passphrase)]
    except (asyncssh.KeyImportError, asyncssh.KeyEncryptionError, OSError) as error:
        raise SshAuthFailed(f"private key unusable: {error}") from error
    return []


class AsyncsshConnector(SshConnector):
    def __init__(self, host_keys: HostKeyStore, connect_timeout: float = 20.0) -> None:
        self._host_keys = host_keys
        self._connect_timeout = connect_timeout

    async def connect(
        self, target: SshTarget, credential: SshCredential, *, replace_host_key: bool,
    ) -> SshSession:
        client = _HostKeyClient(self._host_keys, target.host, target.port, replace_host_key)
        keys = _load_client_keys(credential)
        try:
            connection = await asyncio.wait_for(
                asyncssh.connect(
                    target.host,
                    target.port,
                    username=target.user,
                    password=credential.password,
                    client_keys=keys,
                    client_factory=lambda: client,
                    # 一个「空但非空值」的 known_hosts 对象:没有任何受信主机密钥,每把密钥都交给
                    # validate_host_public_key,并且不会回退去读控制面机器的 ~/.ssh/known_hosts
                    # (asyncssh 对 () / [] 这类「假值」会回退到那个文件)。
                    # 绝不能是 None(那等于关闭校验)。
                    known_hosts=_NO_TRUSTED_HOSTS,
                    # 只协商普通公钥算法:我们只信指纹。证书算法排在前面时,带主机证书的服务器会
                    # 去校验 CA 而握手失败(「Host CA key is not trusted」),被误报成连不上。
                    server_host_key_algs=_PLAIN_HOST_KEY_ALGS,
                    config=[],
                    agent_path=None,
                    connect_timeout=self._connect_timeout,
                    login_timeout=self._connect_timeout,
                ),
                timeout=self._connect_timeout + 5,
            )
        except asyncssh.PermissionDenied as error:
            raise SshAuthFailed(
                f"authentication rejected for {target.user}@{target.host}"
            ) from error
        except (asyncssh.HostKeyNotVerifiable, asyncssh.DisconnectError) as error:
            if client.rejected_fingerprint is not None:
                raise HostKeyChanged(client.rejected_fingerprint) from error
            raise SshUnreachable(f"ssh handshake failed: {error}") from error
        except (OSError, TimeoutError) as error:
            raise SshUnreachable(
                f"cannot reach {target.host}:{target.port}: {error or type(error).__name__}"
            ) from error
        logger.info("ssh connected host=%s port=%s user=%s", target.host, target.port, target.user)
        return _Session(connection)
