"""远端项目的 IM 附件归一:暂存区(控制面本机)-> 节点项目 uploads/(经文件端口 fs.*)。

与本机 ProjectAssetManager.adopt_uploads 同语义:只搬暂存区内的普通文件(链接与
区外路径原样透传),目标名「时间戳_序号_原名」,搬完删暂存件(移动语义)。
返回节点上的绝对路径,CC 在节点上直接 Read。
"""
from __future__ import annotations

import asyncio
import logging
import posixpath
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final

from application.ports import FileBrowser
from domain.project import Project
from domain.timeutil import now_utc, to_display

logger = logging.getLogger(__name__)

UPLOADS_DIR: Final = "uploads"
STAMP_FORMAT: Final = "%Y%m%d%H%M%S"
NAME_SEPARATOR: Final = "_"


class RemoteUploader:
    def __init__(self, browser_for: Callable[[Project], FileBrowser], upload_root: Path) -> None:
        self._browser_for = browser_for
        self._upload_root = Path(upload_root).resolve()

    async def __call__(self, project: Project, paths: Sequence[str]) -> tuple[str, ...]:
        browser = self._browser_for(project)
        stamp = to_display(now_utc(), STAMP_FORMAT)
        out: list[str] = []
        for index, raw in enumerate(paths):
            src = Path(raw)
            staged = src.is_file() and not src.is_symlink()
            if not staged or self._upload_root not in src.resolve().parents:
                out.append(raw)  # 与本机同策:链接/幽灵/区外路径原样透传
                continue
            origin = src.name.split(NAME_SEPARATOR, 1)[-1]
            rel = await self._free_name(browser, f"{stamp}_{index}", origin)
            data = await asyncio.to_thread(src.read_bytes)
            await browser.save_bytes(rel, data)
            src.unlink(missing_ok=True)
            out.append(posixpath.join(project.cwd, rel))
        return tuple(out)

    @staticmethod
    async def _free_name(browser: FileBrowser, prefix: str, origin: str) -> str:
        rel = f"{UPLOADS_DIR}/{prefix}_{origin}"
        seq = 0
        while await browser.exists(rel):
            seq += 1
            rel = f"{UPLOADS_DIR}/{prefix}_{seq}_{origin}"
        return rel
