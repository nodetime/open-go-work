"""领域数据:文件浏览与读写的结果形状(实现在 infrastructure,经 ports 协议注入)。"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class FileEntry:
    """目录一行:目录在前、名称排序由实现保证。"""

    name: str
    is_dir: bool
    size: int
    mtime: float


@dataclass(frozen=True, slots=True)
class FileContent:
    """读结果三态:encoding = text | image | binary;截断仅文本。"""

    encoding: str
    content: str
    truncated: bool
    size: int
