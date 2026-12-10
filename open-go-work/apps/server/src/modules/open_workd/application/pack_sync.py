"""平台技能包同步:节点 hello 成功后比对哈希,有差异的整包下发。

日志纪律:只记 node_id 与包名;不记文件内容。
"""
from __future__ import annotations

import asyncio
import base64
import logging
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from modules.open_workd.domain.node import OpenWorkdError
from modules.open_workd.domain.packs import (
    PACK_NAME_PATTERN,
    PackFile,
    PackTooLarge,
    collect_pack_files,
    pack_digest,
)
from modules.open_workd.domain.ports import ConnectionClosed
from modules.open_workd.domain.protocol_gen import PacksManifestResult

logger = logging.getLogger(__name__)

METHOD_PACKS_MANIFEST: Final = "packs.manifest"
METHOD_PACKS_PUT: Final = "packs.put"
MANIFEST_TIMEOUT_SECONDS: Final = 15.0
PUT_TIMEOUT_SECONDS: Final = 120.0

NodeRequest = Callable[[int, str, dict[str, Any], float], Awaitable[Any]]


class PackSyncService:
    def __init__(self, pack_dirs: Callable[[], Mapping[str, Path]], request: NodeRequest) -> None:
        self._pack_dirs = pack_dirs
        self._request = request

    async def sync(self, node_id: int) -> list[str]:
        """返回本次实际下发的包名;单包失败只记日志,不影响其余包与连接。"""
        local = await asyncio.to_thread(self._load_local)
        if not local:
            return []
        try:
            raw = await self._request(
                node_id, METHOD_PACKS_MANIFEST, {}, MANIFEST_TIMEOUT_SECONDS
            )
            remote = {p.name: p.sha256 for p in PacksManifestResult.model_validate(raw).packs}
        except (OpenWorkdError, ConnectionClosed, ValidationError) as exc:
            logger.warning(
                "open-workd node %s packs.manifest failed: %s", node_id, type(exc).__name__
            )
            return []
        pushed: list[str] = []
        for name, (digest, files) in local.items():
            if remote.get(name) == digest:
                continue
            params = {
                "name": name,
                "sha256": digest,
                "files": [
                    {
                        "path": f.path,
                        "data_base64": base64.b64encode(f.data).decode(),
                        "mode": f.mode,
                    }
                    for f in files
                ],
            }
            try:
                await self._request(node_id, METHOD_PACKS_PUT, params, PUT_TIMEOUT_SECONDS)
            except (OpenWorkdError, ConnectionClosed) as exc:
                logger.warning(
                    "open-workd node %s packs.put %s failed: %s", node_id, name, type(exc).__name__
                )
                continue
            pushed.append(name)
        if pushed:
            logger.info("open-workd node %s packs synced: %s", node_id, ",".join(pushed))
        return pushed

    def _load_local(self) -> dict[str, tuple[str, list[PackFile]]]:
        loaded: dict[str, tuple[str, list[PackFile]]] = {}
        for name, root in self._pack_dirs().items():
            if not PACK_NAME_PATTERN.fullmatch(name) or not root.is_dir():
                logger.warning("open-workd pack skipped: name=%s (invalid name/dir)", name)
                continue
            try:
                files = collect_pack_files(root)
            except PackTooLarge:
                logger.error("open-workd pack skipped: name=%s exceeds size limit", name)
                continue
            loaded[name] = (pack_digest(files), files)
        return loaded
