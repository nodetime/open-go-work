"""能力隧道的纯规则:目标白名单、请求/响应头过滤、并发上限常量。

Why 白名单在控制面:节点不可信,隧道只是把「CC 要用的两个本机能力」(模型网关、审批)
借道出去;任何不在清单内的路径一律拒绝,不让节点借控制面凭据访问网关管理面或其他内部接口。
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

TARGET_GATEWAY: Final = "gateway"
TARGET_APPROVALS: Final = "approvals"

# 单节点同时活跃的隧道流上限;超出直接 429,避免一个节点占满网关/审批通道
TUNNEL_MAX_CONCURRENT_STREAMS: Final = 8

STATUS_FORBIDDEN: Final = 403
STATUS_CONFLICT: Final = 409
STATUS_TOO_MANY: Final = 429
STATUS_BAD_GATEWAY: Final = 502

# 状态为这些值的节点不得使用隧道(评估未过 / 被禁用);吊销另由 revoked_at 判定
TUNNEL_BLOCKED_NODE_STATES: Final = frozenset({"waiting", "disabled"})

_GATEWAY_ROUTES: Final = (
    ("POST", re.compile(r"^/v1/messages$")),
    ("POST", re.compile(r"^/v1/messages/count_tokens$")),
    ("GET", re.compile(r"^/v1/models$")),
)
_APPROVALS_ROUTES: Final = (
    ("POST", re.compile(r"^/api/internal/approvals$")),
    ("GET", re.compile(r"^/api/internal/approvals/[0-9]{1,18}/verdict$")),
)
_ROUTES: Final = {TARGET_GATEWAY: _GATEWAY_ROUTES, TARGET_APPROVALS: _APPROVALS_ROUTES}

# 节点不得自带的凭据头:真实凭据只由控制面注入
_CREDENTIAL_HEADERS: Final = frozenset({"authorization", "x-api-key", "x-bridge-token", "cookie"})
# 逐跳头与由 HTTP 库按实际报文重算的头
_HOP_HEADERS: Final = frozenset(
    {
        "host",
        "content-length",
        "connection",
        "keep-alive",
        "transfer-encoding",
        "te",
        "trailer",
        "upgrade",
        "proxy-authorization",
        "proxy-connection",
        "accept-encoding",
    }
)
# 响应侧:上游已解压后再分块转发,长度/编码头不再成立;set-cookie 不应经隧道到节点
_RESPONSE_DROPPED: Final = frozenset(
    {"content-length", "content-encoding", "transfer-encoding", "connection", "keep-alive",
     "set-cookie"}
)


def split_path_and_query(raw_path: str) -> tuple[str, str]:
    path, _, query = raw_path.partition("?")
    return path, query


def is_allowed(target: str, method: str, raw_path: str) -> bool:
    routes = _ROUTES.get(target)
    if routes is None:
        return False
    path, _ = split_path_and_query(raw_path)
    return any(method.upper() == allowed and pattern.fullmatch(path) for allowed, pattern in routes)


def outbound_headers(node_headers: Mapping[str, str]) -> dict[str, str]:
    """丢弃节点带来的凭据与逐跳头,其余原样透传(anthropic-version/beta 等必须保留)。"""
    dropped = _CREDENTIAL_HEADERS | _HOP_HEADERS
    return {k: v for k, v in node_headers.items() if k.lower() not in dropped}


def inbound_headers(upstream_headers: Mapping[str, str]) -> dict[str, str]:
    return {k: v for k, v in upstream_headers.items() if k.lower() not in _RESPONSE_DROPPED}
