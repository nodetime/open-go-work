"""RemoteFileBrowser:远端项目的文件面板,FileBrowser 端口(异步)经节点 fs.* 实现。

边界两道:控制面先把相对路径收在项目根内(`..` 越界直接 PermissionError,不发 RPC);
节点再按 work_dirs 白名单与 realpath 校验(符号链接逃逸只有节点能判,回 -32002)。
读取的截断/三态与本地 SafeFileBrowser 同口径,前端无感。
"""
from __future__ import annotations

import base64
import mimetypes
import ntpath
import posixpath
import re
from collections import deque
from typing import Any, Final

from domain.execution import RemoteUnsupported
from domain.files import (
    SEARCH_SKIP_DIRS,
    FileContent,
    FileEntry,
    FileSearchItem,
    FileSearchResult,
    GrepResult,
)
from modules.open_workd.domain.machine import cwd_within_work_dirs
from modules.open_workd.domain.node import RpcRemoteError
from modules.open_workd.domain.protocol import (
    ERROR_PATH_OUT_OF_BOUNDS,
    FS_LIST_DEPTH_MAX,
    FsEntry,
    FsListResult,
    FsReadResult,
    FsStatResult,
)

FS_TIMEOUT_SECONDS: Final = 30.0
TEXT_LIMIT: Final = 64 * 1024
IMAGE_LIMIT: Final = 2 * 1024 * 1024
LIST_LIMIT: Final = 500
BINARY_PROBE_BYTES: Final = 4096
UTF8_MAX_TAIL: Final = 3
SEARCH_ITEM_LIMIT: Final = 100
SEARCH_WALK_BUDGET: Final = 50_000
# 每次 fs.list 是一次往返:远端按名搜索额外限制调用次数,慢链路不能拖垮面板
SEARCH_LIST_CALLS_MAX: Final = 64
_IMAGE_EXTS: Final = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})
_WINDOWS_DRIVE_PATH: Final = re.compile(r"^[A-Za-z]:[\\/]")
_NOT_FOUND_MARKERS: Final = ("ENOENT", "not found", "no such file")
KIND_DIR: Final = "dir"
KIND_FILE: Final = "file"


class RemoteFileBrowser:
    def __init__(self, transport: Any, root: str) -> None:
        self._transport = transport
        self._path_mod: Any = ntpath if _WINDOWS_DRIVE_PATH.match(root) else posixpath
        self._root: str = self._path_mod.normpath(root)

    # ---------------------------------------------------------------- 路径
    def _resolve(self, rel: str) -> str:
        if not rel:
            return self._root
        rel_norm = rel.replace("\\", "/") if self._path_mod is ntpath else rel
        candidate: str = self._path_mod.normpath(self._path_mod.join(self._root, rel_norm))
        if self._path_mod.isabs(rel_norm) or not cwd_within_work_dirs(candidate, [self._root]):
            raise PermissionError(f"越界路径: {rel}")
        return candidate

    def _relative(self, path: str) -> str:
        rel: str = self._path_mod.relpath(path, self._root)
        return rel.replace("\\", "/")

    async def _call(self, method: str, params: dict[str, Any]) -> Any:
        try:
            return await self._transport.request(method, params, FS_TIMEOUT_SECONDS)
        except RpcRemoteError as exc:
            if exc.code == ERROR_PATH_OUT_OF_BOUNDS:
                raise PermissionError("越界路径") from exc
            if any(marker.lower() in str(exc).lower() for marker in _NOT_FOUND_MARKERS):
                raise FileNotFoundError(str(exc)) from exc
            raise

    async def _stat(self, path: str) -> FsEntry:
        raw = await self._call("fs.stat", {"path": path})
        return FsEntry.model_validate(FsStatResult.model_validate(raw).model_dump())

    async def _list(self, path: str, depth: int = 1) -> list[FsEntry]:
        raw = await self._call("fs.list", {"path": path, "depth": depth})
        return list(FsListResult.model_validate(raw).entries)

    async def _read(self, path: str, length: int | None = None) -> tuple[bytes, int]:
        params: dict[str, Any] = {"path": path}
        if length is not None:
            params["length"] = length
        result = FsReadResult.model_validate(await self._call("fs.read", params))
        return base64.b64decode(result.data_base64), result.total_size

    async def _write(self, path: str, data: bytes) -> None:
        parent: str = self._path_mod.dirname(path)
        if parent and parent != path:
            await self._call("fs.mkdir", {"path": parent})
        await self._call(
            "fs.write",
            {"path": path, "data_base64": base64.b64encode(data).decode(), "mode": "overwrite"},
        )

    # ---------------------------------------------------------------- 端口
    async def list_dir(self, rel: str) -> list[FileEntry]:
        entries = await self._list(self._resolve(rel))
        entries.sort(key=lambda e: (e.kind.value != KIND_DIR, e.name.lower()))
        return [
            FileEntry(e.name, e.kind.value == KIND_DIR, e.size, e.mtime_ms / 1000)
            for e in entries[:LIST_LIMIT]
        ]

    async def read_file(self, rel: str) -> FileContent:
        path = self._resolve(rel)
        entry = await self._stat(path)
        if entry.kind.value == KIND_DIR:
            raise IsADirectoryError(rel)
        size = entry.size
        suffix = posixpath.splitext(entry.name)[1].lower()
        if suffix in _IMAGE_EXTS:
            if size > IMAGE_LIMIT:
                return FileContent("binary", "", False, size)
            data, _ = await self._read(path)
            mime = mimetypes.guess_type(entry.name)[0] or "image/png"
            return FileContent(
                "image", f"data:{mime};base64,{base64.b64encode(data).decode()}", False, size
            )
        data, size = await self._read(path, TEXT_LIMIT + BINARY_PROBE_BYTES)
        return _text_or_binary(data, size)

    async def search_names(self, q: str) -> FileSearchResult:
        """BFS 每次取 FS_LIST_DEPTH_MAX 层;目录预算与调用次数双上限,耗尽标 partial。"""
        needle = q.strip().lower()
        if not needle:
            return FileSearchResult((), False, False)
        ranked: list[tuple[int, str, bool, int]] = []
        truncated = False
        budget = SEARCH_WALK_BUDGET
        pending: deque[str] = deque([self._root])
        calls = 0
        while pending:
            if calls >= SEARCH_LIST_CALLS_MAX:
                return _finish(ranked, truncated, partial=True)
            base = pending.popleft()
            calls += 1
            base_depth = self._depth(base)
            for entry in await self._list(base, FS_LIST_DEPTH_MAX):
                rel = self._relative(entry.path)
                if any(part in SEARCH_SKIP_DIRS for part in rel.split("/")):
                    continue
                budget -= 1
                if budget < 0:
                    return _finish(ranked, truncated, partial=True)
                is_dir = entry.kind.value == KIND_DIR
                if is_dir and self._depth(entry.path) - base_depth == FS_LIST_DEPTH_MAX:
                    pending.append(entry.path)
                tier = _tier(needle, entry.name.lower(), rel.lower())
                if tier is None:
                    continue
                if len(ranked) >= SEARCH_ITEM_LIMIT:
                    truncated = True
                    continue
                ranked.append((tier, rel, is_dir, entry.size))
        return _finish(ranked, truncated, partial=False)

    async def search_text(self, q: str) -> GrepResult:
        # 全文搜索要逐文件读,经长连接代价不可控;节点侧 grep 方法未入协议,本期明确不支持
        raise RemoteUnsupported("file_grep", "远端项目暂不支持全文搜索")

    async def write_text(self, rel: str, content: str) -> None:
        await self._write(self._resolve(rel), content.encode("utf-8"))

    async def save_bytes(self, rel: str, data: bytes) -> None:
        await self._write(self._resolve(rel), data)

    async def exists(self, rel: str) -> bool:
        try:
            entry = await self._stat(self._resolve(rel))
        except FileNotFoundError:
            return False
        return entry.kind.value == KIND_FILE

    async def mkdir(self, rel: str) -> None:
        await self._call("fs.mkdir", {"path": self._resolve(rel)})

    async def delete(self, rel: str) -> None:
        path = self._resolve(rel)
        if path == self._root:
            raise PermissionError("不能删除项目根目录")
        entry = await self._stat(path)
        await self._call("fs.remove", {"path": path, "recursive": entry.kind.value == KIND_DIR})

    def _depth(self, path: str) -> int:
        rel = self._relative(path)
        return 0 if rel == "." else len(rel.split("/"))


def _tier(needle: str, base: str, rel: str) -> int | None:
    if base.startswith(needle):
        return 0
    if needle in base:
        return 1
    if needle in rel:
        return 2
    return None


def _finish(
    ranked: list[tuple[int, str, bool, int]], truncated: bool, *, partial: bool
) -> FileSearchResult:
    ranked.sort(key=lambda r: (r[0], r[1]))
    return FileSearchResult(
        tuple(FileSearchItem(p, d, s) for _, p, d, s in ranked[:SEARCH_ITEM_LIMIT]),
        truncated and len(ranked) >= SEARCH_ITEM_LIMIT,
        partial,
    )


def _text_or_binary(data: bytes, size: int) -> FileContent:
    """与 SafeFileBrowser.read_file 同口径:头块或紧随的探针含 NUL 判二进制,边界劈字丢残尾。"""
    head = data[:TEXT_LIMIT]
    probe = data[:BINARY_PROBE_BYTES]
    if len(head) == TEXT_LIMIT:
        probe = probe + data[TEXT_LIMIT:]
    if b"\x00" in probe:
        return FileContent("binary", "", False, size)
    try:
        text = head.decode("utf-8")
    except UnicodeDecodeError as exc:
        if len(head) == TEXT_LIMIT and exc.start >= TEXT_LIMIT - UTF8_MAX_TAIL:
            text = head[: exc.start].decode("utf-8")
        else:
            return FileContent("binary", "", False, size)
    return FileContent("text", text, size > TEXT_LIMIT, size)
