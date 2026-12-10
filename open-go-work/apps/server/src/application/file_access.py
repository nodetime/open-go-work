"""本机文件浏览器的异步适配:同步实现整体挪到线程池,满足异步 FileBrowser 端口。"""
from __future__ import annotations

import asyncio

from application.ports import SyncFileBrowser
from domain.files import FileContent, FileEntry, FileSearchResult, GrepResult


class ThreadedFileBrowser:
    def __init__(self, inner: SyncFileBrowser) -> None:
        self._inner = inner

    async def list_dir(self, rel: str) -> list[FileEntry]:
        return await asyncio.to_thread(self._inner.list_dir, rel)

    async def read_file(self, rel: str) -> FileContent:
        return await asyncio.to_thread(self._inner.read_file, rel)

    async def search_names(self, q: str) -> FileSearchResult:
        return await asyncio.to_thread(self._inner.search_names, q)

    async def search_text(self, q: str) -> GrepResult:
        return await asyncio.to_thread(self._inner.search_text, q)

    async def write_text(self, rel: str, content: str) -> None:
        await asyncio.to_thread(self._inner.write_text, rel, content)

    async def save_bytes(self, rel: str, data: bytes) -> None:
        await asyncio.to_thread(self._inner.save_bytes, rel, data)

    async def exists(self, rel: str) -> bool:
        return await asyncio.to_thread(self._inner.exists, rel)

    async def mkdir(self, rel: str) -> None:
        await asyncio.to_thread(self._inner.mkdir, rel)

    async def delete(self, rel: str) -> None:
        await asyncio.to_thread(self._inner.delete, rel)
