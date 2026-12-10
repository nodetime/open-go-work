"""SSH 连接器:进程内起真的 SSH 服务端(asyncssh.create_server),不 mock asyncssh。"""

from __future__ import annotations

import socket
from dataclasses import dataclass
from pathlib import Path

import asyncssh
import pytest

from modules.open_workd.domain.ssh import (
    HostKeyChanged,
    SshAuthFailed,
    SshCredential,
    SshTarget,
    SshUnreachable,
)
from modules.open_workd.infrastructure.ssh_connector import AsyncsshConnector
from modules.open_workd.infrastructure.ssh_host_keys import HostKeyStore, HostKeyVerdict

PASSWORD = "pw"
SPECIAL_PASSWORD = "p\"w'é你 $x"
USER = "tester"


class _Server(asyncssh.SSHServer):
    def begin_auth(self, username: str) -> bool:
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return password in {PASSWORD, SPECIAL_PASSWORD}


async def _handle(process: asyncssh.SSHServerProcess) -> None:
    """回显 stdin 的每一行,再回显命令本身;命令里写 `exit N` 就用 N 退出。"""
    command = process.command or ""
    data = await process.stdin.read()
    for line in data.splitlines():
        process.stdout.write(f"echo:{line}\n")
    process.stdout.write(f"cmd:{command}\n")
    code = int(command.rsplit("exit ", 1)[1]) if "exit " in command else 0
    process.exit(code)


@dataclass
class _Rig:
    port: int
    client_key: asyncssh.SSHKey
    host_key: asyncssh.SSHKey
    host_keys: HostKeyStore

    def target(self) -> SshTarget:
        return SshTarget(host="127.0.0.1", port=self.port, user=USER)

    def connector(self) -> AsyncsshConnector:
        return AsyncsshConnector(self.host_keys, connect_timeout=5.0)


@pytest.fixture
async def rig(tmp_path: Path):  # type: ignore[no-untyped-def]
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    client_key = asyncssh.generate_private_key("ssh-ed25519")
    authorized = asyncssh.import_authorized_keys(client_key.export_public_key().decode())
    server = await asyncssh.create_server(
        _Server,
        "127.0.0.1",
        0,
        server_host_keys=[host_key],
        authorized_client_keys=authorized,
        process_factory=_handle,
    )
    try:
        yield _Rig(server.get_port(), client_key, host_key, HostKeyStore(tmp_path / "known_hosts"))
    finally:
        server.close()
        await server.wait_closed()


async def _run(
    rig: _Rig,
    command: str,
    *,
    stdin: bytes | None = None,
    password: str = PASSWORD,
    replace: bool = False,
) -> tuple[int, list[str]]:
    session = await rig.connector().connect(
        rig.target(),
        SshCredential(password=password),
        replace_host_key=replace,
    )
    lines: list[str] = []
    try:
        code = await session.run(command, stdin=stdin, on_line=lines.append)
    finally:
        await session.close()
    return code, lines


# --- HostKeyStore ---


def test_should_return_new_then_same_when_remembered(tmp_path: Path) -> None:
    store = HostKeyStore(tmp_path / "known_hosts")
    assert store.verify("h", 22, "SHA256:a") is HostKeyVerdict.NEW
    store.remember("h", 22, "SHA256:a")
    assert store.verify("h", 22, "SHA256:a") is HostKeyVerdict.SAME


def test_should_return_changed_when_fingerprint_differs(tmp_path: Path) -> None:
    store = HostKeyStore(tmp_path / "known_hosts")
    store.remember("h", 22, "SHA256:a")
    assert store.verify("h", 22, "SHA256:b") is HostKeyVerdict.CHANGED


def test_should_key_non_default_port_separately(tmp_path: Path) -> None:
    store = HostKeyStore(tmp_path / "known_hosts")
    store.remember("h", 2222, "SHA256:a")
    assert store.verify("h", 22, "SHA256:z") is HostKeyVerdict.NEW
    assert "[h]:2222" in (tmp_path / "known_hosts").read_text(encoding="utf-8")


def test_should_survive_reload_when_store_is_recreated(tmp_path: Path) -> None:
    HostKeyStore(tmp_path / "known_hosts").remember("h", 22, "SHA256:a")
    assert HostKeyStore(tmp_path / "known_hosts").verify("h", 22, "SHA256:a") is HostKeyVerdict.SAME


# --- 连接器 ---


async def test_should_run_command_and_stream_lines_and_return_exit_code_when_password_ok(
    rig: _Rig,
) -> None:
    code, lines = await _run(rig, "uname exit 7")
    assert code == 7
    assert lines == ["cmd:uname exit 7"]


async def test_should_deliver_stdin_bytes_to_remote_when_stdin_given(rig: _Rig) -> None:
    code, lines = await _run(rig, "cat", stdin=b"first\nsecond\n")
    assert code == 0
    assert lines == ["echo:first", "echo:second", "cmd:cat"]


async def test_should_deliver_large_binary_stdin_when_uploading_bundle(rig: _Rig) -> None:
    payload = (b"x" * 1023 + b"\n") * 2048  # 2 MiB,够把 SSH 窗口顶满
    code, lines = await _run(rig, "cat", stdin=payload)
    assert code == 0
    assert len(lines) == 2049


@pytest.mark.parametrize("inline", [True, False])
async def test_should_connect_with_key_path_and_with_inline_private_key(
    rig: _Rig,
    tmp_path: Path,
    inline: bool,
) -> None:
    pem = rig.client_key.export_private_key().decode()
    key_file = tmp_path / "id_ed25519"
    key_file.write_text(pem, encoding="utf-8")
    credential = SshCredential(private_key=pem) if inline else SshCredential(key_path=str(key_file))
    session = await rig.connector().connect(rig.target(), credential, replace_host_key=False)
    try:
        assert await session.run("true", stdin=None, on_line=lambda _line: None) == 0
    finally:
        await session.close()


async def test_should_raise_auth_failed_when_password_wrong(rig: _Rig) -> None:
    with pytest.raises(SshAuthFailed):
        await _run(rig, "true", password="nope")


async def test_should_raise_auth_failed_when_key_passphrase_wrong(rig: _Rig) -> None:
    pem = rig.client_key.export_private_key(passphrase="right").decode()
    with pytest.raises(SshAuthFailed):
        await rig.connector().connect(
            rig.target(),
            SshCredential(private_key=pem, passphrase="wrong"),
            replace_host_key=False,
        )


async def test_should_accept_password_with_quotes_and_unicode(rig: _Rig) -> None:
    code, _lines = await _run(rig, "true", password=SPECIAL_PASSWORD)
    assert code == 0


async def test_should_raise_unreachable_when_port_closed(tmp_path: Path) -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    connector = AsyncsshConnector(HostKeyStore(tmp_path / "known_hosts"), connect_timeout=2.0)
    with pytest.raises(SshUnreachable):
        await connector.connect(
            SshTarget("127.0.0.1", closed_port, USER),
            SshCredential(password=PASSWORD),
            replace_host_key=False,
        )


async def test_should_remember_fingerprint_on_first_connect(rig: _Rig) -> None:
    await _run(rig, "true")
    assert rig.host_keys.verify("127.0.0.1", rig.port, "SHA256:other") is HostKeyVerdict.CHANGED


async def test_should_raise_host_key_changed_when_fingerprint_differs(rig: _Rig) -> None:
    rig.host_keys.remember("127.0.0.1", rig.port, "SHA256:recorded-earlier")
    with pytest.raises(HostKeyChanged) as raised:
        await _run(rig, "true")
    assert raised.value.fingerprint.startswith("SHA256:")


async def test_should_overwrite_and_connect_when_replace_host_key_true(rig: _Rig) -> None:
    rig.host_keys.remember("127.0.0.1", rig.port, "SHA256:recorded-earlier")
    code, _lines = await _run(rig, "true", replace=True)
    assert code == 0
    # 覆盖后下一次不带 replace 也能连
    code, _lines = await _run(rig, "true")
    assert code == 0


async def test_should_not_read_user_ssh_config_or_agent_when_connecting(
    rig: _Rig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """控制面机器上的 ~/.ssh 不能影响接入:密码认证不能被默认私钥或 ssh-agent 抢先。"""
    fake_home = tmp_path / "home"
    (fake_home / ".ssh").mkdir(parents=True)
    hostile_config = "Host *\n  User nobody\n  Port 1\n"
    (fake_home / ".ssh" / "config").write_text(hostile_config, encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "no-agent.sock"))
    code, _lines = await _run(rig, "true")
    assert code == 0


async def test_should_ignore_user_known_hosts_file_and_still_record_fingerprint(
    rig: _Rig,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """控制面机器 ~/.ssh/known_hosts 里恰好有这台主机时,也必须走自己的指纹校验与记录:
    否则自有记录 A、~/.ssh 里是 B,服务器换成 B 会被静默放行。"""
    fake_home = tmp_path / "home"
    (fake_home / ".ssh").mkdir(parents=True)
    public = rig.host_key.export_public_key("openssh").decode().strip()
    (fake_home / ".ssh" / "known_hosts").write_text(
        f"[127.0.0.1]:{rig.port} {public}\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(fake_home))
    code, _lines = await _run(rig, "true")
    assert code == 0
    # 走了自己的回调:指纹已记录(旧实现命中 ~/.ssh/known_hosts 后根本不会进回调)
    assert rig.host_keys.verify("127.0.0.1", rig.port, rig.host_key.get_fingerprint()) is (
        HostKeyVerdict.SAME
    )


async def test_should_connect_when_server_presents_host_certificate(tmp_path: Path) -> None:
    """企业环境常见:服务器同时带主机证书。证书算法排在前面时握手会去校验 CA 而失败,
    我们只信指纹,所以必须只协商普通公钥算法。"""
    host_key = asyncssh.generate_private_key("ssh-ed25519")
    ca_key = asyncssh.generate_private_key("ssh-ed25519")
    certificate = ca_key.generate_host_certificate(host_key, "host", principals=("127.0.0.1",))
    server = await asyncssh.create_server(
        _Server,
        "127.0.0.1",
        0,
        server_host_keys=[host_key],
        server_host_certs=[certificate],
        process_factory=_handle,
    )
    try:
        store = HostKeyStore(tmp_path / "known_hosts")
        connector = AsyncsshConnector(store, connect_timeout=5.0)
        session = await connector.connect(
            SshTarget("127.0.0.1", server.get_port(), USER),
            SshCredential(password=PASSWORD),
            replace_host_key=False,
        )
        try:
            assert await session.run("true", stdin=None, on_line=lambda _line: None) == 0
        finally:
            await session.close()
        fingerprint = host_key.get_fingerprint()
        assert store.verify("127.0.0.1", server.get_port(), fingerprint) is HostKeyVerdict.SAME
    finally:
        server.close()
        await server.wait_closed()
