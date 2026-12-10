"""领域数据:文件浏览与读写的结果形状(实现在 infrastructure,经 ports 协议注入)。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Final

# 本地与远端浏览器共用的搜索跳过目录;.claude 特意不在名单(ADR-003:hooks 配置用户要能核对)
SEARCH_SKIP_DIRS: Final = frozenset({
    ".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build",
    ".next", ".nuxt", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".vite",
    "target", ".idea", ".vscode", ".turbo", "coverage", ".cache", ".gradle",
    ".terraform", ".sass-cache", ".parcel-cache",
})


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


@dataclass(frozen=True, slots=True)
class FileSearchItem:
    """按文件名搜索的一行命中:path 为项目相对路径(含目录)。"""

    path: str
    is_dir: bool
    size: int


@dataclass(frozen=True, slots=True)
class GrepHit:
    """全文搜索的一行命中:1-based 行号(跳转 openAt 直接可用)。"""

    path: str
    line: int
    text: str


@dataclass(frozen=True, slots=True)
class FileSearchResult:
    """按文件名搜索的结果与可信度标志(学 Orca #55647:未搜完≠无匹配)。

    truncated:命中多于上限被截断(「还有更多」);
    partial:目录树没走完(条目预算耗尽,「无结果」不可信)。
    """

    items: tuple[FileSearchItem, ...]
    truncated: bool
    partial: bool


@dataclass(frozen=True, slots=True)
class GrepResult:
    """全文搜索的结果:上限截断如实报(「太多匹配」而非「无匹配」)。"""

    hits: tuple[GrepHit, ...]
    truncated: bool
