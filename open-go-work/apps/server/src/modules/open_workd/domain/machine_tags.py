"""机器标签的领域规则(纯函数,无框架依赖)。

两类标签:
  * 用户标签:用户自己打,存库,整体替换。
  * 系统标签:只读,读取时现算,不入库——os-* / arch-* 来自节点 hello 上报,
    docker / claude / pty 来自最近一次评估里同名检查项通过。
    现算的好处是评估一变标签自然跟着变,不需要同步任务。
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from modules.open_workd.domain.node import OpenWorkdError

TAG_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
MAX_USER_TAGS = 10
# 评估项 id 与标签名一致的能力;顺序即输出顺序
CAPABILITY_TAGS: tuple[str, ...] = ("docker", "claude", "pty")

# Python platform -> Node process.platform / process.arch 的取值,让服务器与节点同口径
_PYTHON_OS_TO_NODE = {"linux": "linux", "darwin": "darwin", "windows": "win32"}
_PYTHON_ARCH_TO_NODE = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64", "arm64": "arm64"}


class InvalidTags(OpenWorkdError):
    """标签不合规:格式、数量,或与系统标签重名。"""


def normalize_user_tags(raw: Iterable[str]) -> tuple[str, ...]:
    """去空白、转小写、去重(保序),逐个校验格式与总数。"""
    seen: dict[str, None] = {}
    for item in raw:
        tag = item.strip().lower()
        if not TAG_PATTERN.fullmatch(tag):
            raise InvalidTags(
                f"invalid tag {item!r}: 1-32 chars of a-z 0-9 . _ -, "
                "starting with a letter or digit"
            )
        seen[tag] = None
    if len(seen) > MAX_USER_TAGS:
        raise InvalidTags(f"too many tags: at most {MAX_USER_TAGS} per machine")
    return tuple(seen)


def _prefixed(prefix: str, value: str | None) -> str | None:
    cleaned = (value or "").strip().lower()
    if not cleaned:  # 没上报就不出标签;否则会生成 "os-" 这种残缺值
        return None
    tag = f"{prefix}-{cleaned}"
    return tag if TAG_PATTERN.fullmatch(tag) else None


def system_tags(
    os_name: str | None,
    arch: str | None,
    assessment_items: Sequence[Mapping[str, Any]] | None,
) -> tuple[str, ...]:
    """节点的系统标签;没上报过 os/arch、没有评估时对应的标签就不出现。"""
    tags = [_prefixed("os", os_name), _prefixed("arch", arch)]
    passed = {str(item.get("id")) for item in assessment_items or () if item.get("ok") is True}
    tags.extend(name for name in CAPABILITY_TAGS if name in passed)
    return tuple(tag for tag in tags if tag is not None)


def server_system_tags(system: str, machine: str) -> tuple[str, ...]:
    """服务器(控制面所在机器)的系统标签:没有评估,只有 os-* / arch-*。"""
    return system_tags(
        _PYTHON_OS_TO_NODE.get(system.lower()),
        _PYTHON_ARCH_TO_NODE.get(machine.lower()),
        None,
    )


def matches_all(required: Iterable[str], tags: Iterable[str]) -> bool:
    return set(required) <= set(tags)
