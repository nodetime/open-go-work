"""SSH 主机指纹记录:首次连接记住,之后变了就拒绝(防中间人,远端重装系统后需要人确认)。

自己的一个小文件而不是 ~/.ssh/known_hosts:控制面机器上的用户配置不应该影响接入,
接入也不该往用户的 known_hosts 里写东西。
"""
from __future__ import annotations

import os
from enum import StrEnum
from pathlib import Path

DEFAULT_SSH_PORT = 22


class HostKeyVerdict(StrEnum):
    NEW = "new"
    SAME = "same"
    CHANGED = "changed"


def _entry_key(host: str, port: int) -> str:
    return host if port == DEFAULT_SSH_PORT else f"[{host}]:{port}"


class HostKeyStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def verify(self, host: str, port: int, fingerprint: str) -> HostKeyVerdict:
        recorded = self._load().get(_entry_key(host, port))
        if recorded is None:
            return HostKeyVerdict.NEW
        return HostKeyVerdict.SAME if recorded == fingerprint else HostKeyVerdict.CHANGED

    def remember(self, host: str, port: int, fingerprint: str) -> None:
        entries = self._load()
        entries[_entry_key(host, port)] = fingerprint
        body = "".join(f"{key} {value}\n" for key, value in sorted(entries.items()))
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._path.with_name(self._path.name + ".tmp")
        # 0600:指纹不算机密,但这个目录里还会有别的接入状态,保持一致的私有权限
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(body)
        temp.replace(self._path)

    def _load(self) -> dict[str, str]:
        try:
            text = self._path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return {}
        entries: dict[str, str] = {}
        for line in text.splitlines():
            key, _, fingerprint = line.partition(" ")
            if key and fingerprint:
                entries[key] = fingerprint.strip()
        return entries
