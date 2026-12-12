"""自定义凭证测活配置:校验与 SSRF 防护(声明式,不执行任何用户脚本)。

服务端会拿着凭证向用户填的地址发请求,所以这里是安全边界:
- 只许 https(凭证不能明文上路),地址不得带 user:pass@;
- 字面量 IP 与 DNS 解析结果只要有一个落在内网/回环/链路本地/保留段就拒绝
  (典型目标:云元数据 169.254.169.254、本机 127.0.0.1、内网服务);
- 已知局限:校验与实际连接各解析一次,存在极窄的 DNS 重绑定窗口;该功能仅管理员可用,
  且不跟随重定向、不回显响应体,风险面已压到最小。
"""

from __future__ import annotations

import ipaddress
import re
import socket
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

URL_MAX = 500
METHODS = ("GET", "POST")
AUTH_STYLES = ("bearer", "header", "query", "cookie")
_AUTH_NAME = re.compile(r"^[A-Za-z0-9_-]{1,40}$")


class ProbeConfigError(ValueError):
    """测活配置不合法或目标地址不安全;消息可直接给用户看。"""


def _is_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """只放行全球可路由地址。用 is_global 而不是枚举 is_private 等:
    运营商级 NAT 段 100.64/10(含阿里云元数据 100.100.100.200)is_private 为 False,枚举会漏。"""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped  # ::ffff:a.b.c.d 按其内嵌的 IPv4 判断
    return not ip.is_global or ip.is_multicast


def normalize_probe_config(raw: dict[str, Any]) -> dict[str, str]:
    """校验并规整成存库形态;语法层校验(不做 DNS):https、无内嵌凭据、非内网字面量 IP。"""
    url = str(raw.get("url", "")).strip()
    if not url or len(url) > URL_MAX:
        raise ProbeConfigError(f"测试地址必填,且不超过 {URL_MAX} 个字符")
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ProbeConfigError("测试地址必须是 https:// 开头的完整地址")
    if parsed.username or parsed.password:
        raise ProbeConfigError("测试地址里不要带用户名密码")
    try:
        literal = ipaddress.ip_address(parsed.hostname)
    except ValueError:
        literal = None
    if literal is not None and _is_blocked(literal):
        raise ProbeConfigError("不允许指向内网或本机地址")
    method = str(raw.get("method") or "GET").upper()
    if method not in METHODS:
        raise ProbeConfigError("请求方法只支持 GET 或 POST")
    auth = str(raw.get("auth") or "bearer").lower()
    if auth not in AUTH_STYLES:
        raise ProbeConfigError("鉴权方式只支持 bearer / header / query / cookie")
    auth_name = str(raw.get("auth_name") or "").strip()
    if auth == "bearer":
        auth_name = ""
    elif not _AUTH_NAME.match(auth_name):
        raise ProbeConfigError("请求头/参数/Cookie 名只能是字母数字、下划线、短横,1~40 个字符")
    return {"url": url, "method": method, "auth": auth, "auth_name": auth_name}


def check_probe_host(
    host: str,
    *,
    port: int = 443,
    resolver: Callable[..., list[Any]] = socket.getaddrinfo,
) -> str:
    """DNS 解析后逐个地址检查;任一地址在内网段即拒绝(防「公网域名指向内网」)。
    返回第一个通过校验的 IP:调用方必须连这个 IP,而不是让 HTTP 库再解析一次(DNS 重绑定)。"""
    try:
        infos = resolver(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ProbeConfigError(f"无法解析测试地址的域名:{host}") from exc
    if not infos:
        raise ProbeConfigError(f"无法解析测试地址的域名:{host}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_blocked(ip):
            raise ProbeConfigError("测试地址解析到内网/私有地址,不允许")
    return str(infos[0][4][0])
