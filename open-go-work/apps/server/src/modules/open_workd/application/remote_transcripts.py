"""远端项目的 CC 转录副本:控制面按会话从归属机器增量同步,转录类能力在副本上原样复用。

为什么是副本而不是在节点上解析:CC 的转录格式没有契约,解析(历史、用量、workflow、回退定位)
只在控制面维护一份;节点只提供不懂格式的原语(列出、按偏移读、核对大小后截断),版本错开也不怕。
转录只追加,所以同步是「本地副本大小 = 已同步偏移」:只拉新增字节;远端变小或尾部对不上就整份重拉。

副本目录按 `node<机器>-work-p<项目>` 命名,用量索引沿用 `-work-pN` 的项目归属规则,无需另建映射。
唯一的写操作(回退截断)在节点上执行,节点核对大小防并发写入,成功后副本按同一长度截断。

生命周期与本机转录一致:删会话、删项目时副本跟着删;节点上的原始转录属于那台机器,控制面不动。
会话 id 只收 UUID:副本路径由它拼出,非法 id 直接拒绝,不让它决定写到哪里。
"""
from __future__ import annotations

import asyncio
import base64
import logging
import posixpath
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any, Final

from pydantic import ValidationError

from domain.execution import RemoteUnsupported
from modules.open_workd.application.rpc import ERROR_METHOD_NOT_FOUND
from modules.open_workd.domain.node import RpcRemoteError
from modules.open_workd.domain.protocol import (
    ERROR_TRANSCRIPT_CHANGED,
    FS_READ_MAX_BYTES,
    TranscriptFile,
    TranscriptReadResult,
)

logger = logging.getLogger(__name__)

RPC_TIMEOUT_SECONDS: Final = 60.0
# 增量前先比对已同步部分的尾巴:远端被改写(而非追加)时整份重拉,副本不会拼出错乱内容
TAIL_CHECK_BYTES: Final = 64
MAIN_SUFFIX: Final = ".jsonl"
WORKFLOW_SEGMENT: Final = "/workflows/"
WORKFLOW_SUFFIXES: Final = (".jsonl", ".json")
# 控制面本地回退截空时留一个换行(CC 对空文件的续接未验证),副本与节点保持同一结果
EMPTY_TRANSCRIPT: Final = b"\n"
FEATURE: Final = "transcript"
NODE_TOO_OLD: Final = "归属机器上的 open-workd 版本过旧,不支持读取转录,升级后可用"
INVALID_SESSION_ID: Final = "会话 id 不是合法的 UUID,无法定位远端转录"
SESSION_ID: Final = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def is_session_id(value: str | None) -> bool:
    return bool(value) and SESSION_ID.fullmatch(value or "") is not None


class RemoteTranscriptMirror:
    """全部远端转录副本的根;按会话取 RemoteTranscriptSession 操作。"""

    def __init__(self, transport_of: Callable[[int], Any], root: Path) -> None:
        self._transport_of = transport_of
        self.root = Path(root)
        self._locks: dict[tuple[int, int, str], asyncio.Lock] = {}

    def area(self, node_id: int, project_id: int) -> Path:
        return self.root / f"node{int(node_id)}-work-p{int(project_id)}"

    def session(
        self, *, node_id: int, project_id: int, cwd: str, session_id: str
    ) -> RemoteTranscriptSession:
        if not is_session_id(session_id):
            raise RemoteUnsupported(FEATURE, INVALID_SESSION_ID)
        key = (node_id, project_id, session_id)
        lock = self._locks.setdefault(key, asyncio.Lock())
        return RemoteTranscriptSession(
            self._transport_of(node_id), self.area(node_id, project_id), cwd, session_id, lock)

    def for_project(self, project: Any, session_id: str) -> RemoteTranscriptSession:
        """按项目(需带 node_id / id / cwd)取会话副本。"""
        return self.session(
            node_id=project.node_id, project_id=project.id, cwd=project.cwd,
            session_id=session_id)

    async def forget_session(self, *, node_id: int, project_id: int, session_id: str) -> None:
        """删会话:副本(主转录 + 会话目录)随之删除。等在途同步结束再删,删完不会被它写回。"""
        if not is_session_id(session_id):
            return  # 非 UUID 的 id 从未建过副本
        lock = self._locks.pop((node_id, project_id, session_id), None) or asyncio.Lock()
        area = self.area(node_id, project_id)
        async with lock:
            await asyncio.to_thread(_remove_session_copy, area, session_id)

    async def forget_project(self, *, node_id: int, project_id: int) -> None:
        """删项目:整个副本区删除。"""
        for key in [k for k in self._locks if k[:2] == (node_id, project_id)]:
            self._locks.pop(key, None)
        area = self.area(node_id, project_id)
        if area.exists():
            await asyncio.to_thread(shutil.rmtree, area)


def _remove_session_copy(area: Path, session_id: str) -> None:
    (area / f"{session_id}{MAIN_SUFFIX}").unlink(missing_ok=True)
    session_dir = area / session_id
    if session_dir.exists():
        shutil.rmtree(session_dir)


class RemoteTranscriptSession:
    def __init__(
        self, transport: Any, area: Path, cwd: str, session_id: str, lock: asyncio.Lock
    ) -> None:
        self._transport = transport
        self.area = area
        self._cwd = cwd
        self._sid = session_id
        self._lock = lock
        self.main_path = area / f"{session_id}{MAIN_SUFFIX}"
        self.session_dir = area / session_id

    # ------------------------------------------------------------------ 同步
    async def sync_main(self) -> Path | None:
        """只同步主转录(历史、回退用);节点上没有转录返回 None。"""
        await self._sync(lambda rel: rel == self.main_path.name)
        return self.main_path if self.main_path.exists() else None

    async def sync_workflow(self) -> None:
        """只同步 workflow 产物(运行快照与编排 journal,KB 级),供运行期轮询。"""
        prefix = f"{self._sid}/"
        await self._sync(lambda rel: rel.startswith(prefix) and WORKFLOW_SEGMENT in rel
                         and rel.endswith(WORKFLOW_SUFFIXES))

    async def sync_all(self) -> Path | None:
        """主转录 + 会话目录下全部产物(子代理转录计入用量),一轮结束时调用。"""
        await self._sync(lambda rel: True)
        return self.main_path if self.main_path.exists() else None

    async def _sync(self, wanted: Callable[[str], bool]) -> None:
        async with self._lock:
            listing = await self._request(
                "transcript.list", {"cwd": self._cwd, "session_id": self._sid})
            if listing.get("truncated"):
                logger.warning("transcript list truncated: session=%s", self._sid[:8])
            for raw in listing.get("files") or []:
                file = self._listed(raw)
                if file is not None and wanted(file.rel):
                    await self._pull(file.rel, file.size)

    def _listed(self, raw: Any) -> TranscriptFile | None:
        """逐条校验节点给的列表:路径不在本会话区内的条目丢弃,不让坏数据写出副本目录。"""
        try:
            file = TranscriptFile.model_validate(raw)
        except ValidationError:
            logger.warning("transcript list entry rejected: session=%s", self._sid[:8])
            return None
        normalized = posixpath.normpath(file.rel)
        inside = normalized == self.main_path.name or normalized.startswith(f"{self._sid}/")
        return file if inside and normalized == file.rel else None

    async def _pull(self, rel: str, remote_size: int) -> None:
        local = self.area / rel
        local.parent.mkdir(parents=True, exist_ok=True)
        have = local.stat().st_size if local.exists() else 0
        if remote_size < have or (remote_size > have > 0 and not await self._tail_matches(
                rel, local, have)):
            local.write_bytes(b"")  # 改写过:整份重拉
            have = 0
        if remote_size == have:
            return
        with local.open("ab") as out:
            offset = have
            while offset < remote_size:
                data = await self._read(rel, offset, min(FS_READ_MAX_BYTES, remote_size - offset))
                if not data:
                    break  # 读的同时被截短:下次同步按大小纠正
                out.write(data)
                offset += len(data)

    async def _tail_matches(self, rel: str, local: Path, have: int) -> bool:
        size = min(TAIL_CHECK_BYTES, have)
        with local.open("rb") as fh:
            fh.seek(have - size)
            mine = fh.read(size)
        return await self._read(rel, have - size, size) == mine

    async def _read(self, rel: str, offset: int, length: int) -> bytes:
        raw = await self._request("transcript.read", {
            "cwd": self._cwd, "session_id": self._sid, "rel": rel,
            "offset": offset, "length": length,
        })
        return base64.b64decode(TranscriptReadResult.model_validate(raw).data_base64)

    # ------------------------------------------------------------------ 截断
    async def truncate(self, *, expected_size: int, length: int) -> bool:
        """在节点上把主转录截到 length 字节;核对时大小已变(有新写入)返回 False,副本不动。"""
        async with self._lock:
            try:
                await self._request("transcript.truncate", {
                    "cwd": self._cwd, "session_id": self._sid,
                    "expected_size": expected_size, "length": length,
                })
            except RpcRemoteError as exc:
                if exc.code == ERROR_TRANSCRIPT_CHANGED:
                    return False
                raise
            if self.main_path.exists():
                if length == 0:
                    self.main_path.write_bytes(EMPTY_TRANSCRIPT)
                else:
                    with self.main_path.open("r+b") as fh:
                        fh.truncate(length)
            return True

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        try:
            return await self._transport.request(method, params, RPC_TIMEOUT_SECONDS)
        except RpcRemoteError as exc:
            if exc.code == ERROR_METHOD_NOT_FOUND:
                raise RemoteUnsupported(FEATURE, NODE_TOO_OLD) from exc
            raise
