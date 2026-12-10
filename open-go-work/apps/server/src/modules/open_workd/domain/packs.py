"""技能包的纯规则:目录扫描、内容哈希、体积上限。

哈希口径与节点侧(apps/open-workd/src/packs/digest.ts)逐字节一致:文件按相对路径的 UTF-8
字节序排序,每个文件喂入 `path \0 mode \0 size \0 content`(mode 为十进制权限位)。
带长度前缀是为了让「路径/内容」边界不产生歧义。
"""
from __future__ import annotations

import hashlib
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from modules.open_workd.domain.node import OpenWorkdError
from modules.open_workd.domain.protocol import PACK_MAX_BYTES

PACK_NAME_PATTERN: Final = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PERMISSION_MASK: Final = 0o777
# 运行产物不属于包内容:带进去会让两侧哈希随解释器运行而漂移
IGNORED_DIR_NAMES: Final = frozenset({"__pycache__"})
IGNORED_FILE_NAMES: Final = frozenset({".DS_Store"})
FIELD_SEPARATOR: Final = b"\0"


class PackTooLarge(OpenWorkdError):
    """包总体积超过 PACK_MAX_BYTES。"""


@dataclass(frozen=True)
class PackFile:
    path: str
    mode: int
    data: bytes


def collect_pack_files(root: Path) -> list[PackFile]:
    """递归读取包目录;只收普通文件,符号链接与特殊文件忽略,超限即抛 PackTooLarge。"""
    files: list[PackFile] = []
    total = 0
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if any(part in IGNORED_DIR_NAMES for part in relative.parts[:-1]):
            continue
        if path.name in IGNORED_FILE_NAMES or path.is_symlink() or not path.is_file():
            continue
        info = path.stat()
        total += info.st_size
        if total > PACK_MAX_BYTES:
            raise PackTooLarge(f"pack {root.name} exceeds {PACK_MAX_BYTES} bytes")
        files.append(
            PackFile(relative.as_posix(), stat.S_IMODE(info.st_mode) & PERMISSION_MASK,
                     path.read_bytes())
        )
    return files


def pack_digest(files: list[PackFile]) -> str:
    digest = hashlib.sha256()
    for file in sorted(files, key=lambda item: item.path.encode()):
        digest.update(file.path.encode() + FIELD_SEPARATOR)
        digest.update(str(file.mode).encode() + FIELD_SEPARATOR)
        digest.update(str(len(file.data)).encode() + FIELD_SEPARATOR)
        digest.update(file.data)
    return digest.hexdigest()
