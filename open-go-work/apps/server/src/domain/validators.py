"""跨层共用的轻校验规则(application 与 infrastructure 同源引用)。"""
from __future__ import annotations

import re

_SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")


def valid_version(v: str) -> bool:
    """严格三段版本号(预发布后缀不算,防 npm 渠道泥沙)。"""
    return bool(_SEMVER_RE.match(v))
