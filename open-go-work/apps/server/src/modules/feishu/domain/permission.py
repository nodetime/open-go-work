"""飞书「缺权限」错误提取开通链接(纯函数)。

飞书在权限不足的错误信息里自带申请链接,形如
https://open.feishu.cn/app/<app_id>/auth?q=<scope1,scope2>&op_from=openapi&token_type=tenant。
提取规则参照官方 openclaw-lark 的 permission-url.ts:只留优先级最高的一个权限(读 > 写 > 其他),
链接更短、管理员一键就能开通最关键的那项。
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

# 只吃 ASCII 的 URL 字符:中文句子里链接后面常紧贴中文标点与正文,不能用 \S 一路吞下去
_URL = re.compile(r"https://[A-Za-z0-9\-._~:/?#@!$&'*+,;=%]+/app/[A-Za-z0-9\-._~:/?#@!$&'*+,;=%]+")
_TRAILING = "。,,.;;!!))]】>\"'"
_FEISHU_HOSTS = ("feishu.cn", "larksuite.com", "larkoffice.com", "feishu-boe.cn")


def _priority(scope: str) -> int:
    lowered = scope.lower()
    has_read, has_write = "read" in lowered, "write" in lowered
    if has_read and not has_write:
        return 1
    if has_write and not has_read:
        return 2
    return 3


def extract_permission_url(message: str) -> str:
    """没有链接、或链接不是飞书域名时返回空串(绝不把任意链接转发给用户)。"""
    match = _URL.search(message or "")
    if not match:
        return ""
    raw = match.group(0).rstrip(_TRAILING)
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    if not any(host == h or host.endswith("." + h) for h in _FEISHU_HOSTS):
        return ""
    query = parse_qsl(parsed.query, keep_blank_values=True)
    best = ""
    for key, value in query:
        if key == "q" and value:
            best = sorted(value.split(","), key=_priority)[0]
    if not best:
        return raw
    # 保留 q 里的冒号原样(可读),其余参数照旧
    rest = urlencode([(k, v) for k, v in query if k != "q"])
    new_query = f"q={best}" + (f"&{rest}" if rest else "")
    return urlunparse(parsed._replace(query=new_query))
