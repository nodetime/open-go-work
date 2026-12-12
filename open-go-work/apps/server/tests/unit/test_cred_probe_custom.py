"""自定义凭证的声明式测活:配置校验 + SSRF 防护 + 三态映射。不执行任何用户脚本。"""

from __future__ import annotations

import httpx
import pytest

from infrastructure import cred_probe
from infrastructure.cred_probe_config import (
    ProbeConfigError,
    check_probe_host,
    normalize_probe_config,
)

PUBLIC = [(2, 1, 6, "", ("93.184.216.34", 443))]


def resolver(*addrs: str):
    def _resolve(host, port, *a, **k):
        return [(2, 1, 6, "", (ip, port)) for ip in addrs]

    return _resolve


# ---------------------------------------------------------------- 配置校验
def test_should_normalize_defaults_to_get_and_bearer() -> None:
    cfg = normalize_probe_config({"url": "https://api.example.com/v1/models"})
    assert cfg == {
        "url": "https://api.example.com/v1/models",
        "method": "GET",
        "auth": "bearer",
        "auth_name": "",
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"url": "http://api.example.com/x"},  # 只许 https:凭证不能明文上路
        {"url": "ftp://api.example.com/x"},
        {"url": "https:///nohost"},
        {"url": "https://127.0.0.1/x"},  # 字面量回环
        {"url": "https://10.0.0.5/x"},
        {"url": "https://169.254.169.254/latest/meta-data"},  # 云元数据
        {"url": "https://[::1]/x"},
        {"url": "https://user:pw@api.example.com/x"},  # 带凭据的 URL 易泄露
        {"url": "https://api.example.com/x", "method": "DELETE"},
        {"url": "https://api.example.com/x", "auth": "magic"},
        {"url": "https://api.example.com/x", "auth": "header"},  # 缺参数名
        {"url": "https://api.example.com/x", "auth": "query", "auth_name": "bad name!"},
        {"url": "https://api.example.com/" + "a" * 600},
        {},
    ],
)
def test_should_reject_unsafe_or_incomplete_probe_config(bad: dict) -> None:
    with pytest.raises(ProbeConfigError):
        normalize_probe_config(bad)


def test_should_keep_auth_name_only_for_non_bearer() -> None:
    assert (
        normalize_probe_config(
            {"url": "https://a.example.com/x", "auth": "header", "auth_name": "X-Api-Key"}
        )["auth_name"]
        == "X-Api-Key"
    )
    assert (
        normalize_probe_config(
            {"url": "https://a.example.com/x", "auth": "bearer", "auth_name": "ignored"}
        )["auth_name"]
        == ""
    )


# ---------------------------------------------------------------- DNS 解析后的 SSRF 防护
def test_should_allow_hosts_resolving_to_public_addresses() -> None:
    check_probe_host("api.example.com", resolver=resolver("93.184.216.34"))


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",
        "10.1.2.3",
        "192.168.0.9",
        "172.16.0.1",
        "169.254.169.254",
        "::1",
        "fd00::1",
        "0.0.0.0",
    ],
)
def test_should_block_hosts_resolving_to_internal_addresses(ip: str) -> None:
    with pytest.raises(ProbeConfigError, match=r"内网|私有|不允许"):
        check_probe_host("evil.example.com", resolver=resolver(ip))


def test_should_block_when_any_resolved_address_is_internal() -> None:
    with pytest.raises(ProbeConfigError):
        check_probe_host("mixed.example.com", resolver=resolver("93.184.216.34", "10.0.0.1"))


def test_should_report_unresolvable_host() -> None:
    def boom(*a, **k):
        raise OSError("nxdomain")

    with pytest.raises(ProbeConfigError, match="解析"):
        check_probe_host("nope.invalid", resolver=boom)


# ---------------------------------------------------------------- 测活三态
CFG = {
    "url": "https://api.example.com/v1/models",
    "method": "GET",
    "auth": "bearer",
    "auth_name": "",
}


@pytest.fixture()
def http(monkeypatch):
    """替换出站客户端为 MockTransport,并让 DNS 解析到公网地址。"""
    seen: list[httpx.Request] = []
    state = {"handler": lambda req: httpx.Response(200, json={"data": []})}

    def new_client() -> httpx.AsyncClient:
        def handler(req: httpx.Request) -> httpx.Response:
            seen.append(req)
            return state["handler"](req)

        return httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=False)

    monkeypatch.setattr(cred_probe, "_new_client", new_client)
    monkeypatch.setattr(cred_probe, "_resolver", resolver("93.184.216.34"))
    return seen, state


async def test_should_report_ok_on_2xx_and_send_bearer(http) -> None:
    seen, _ = http
    r = await cred_probe.probe_custom("secret-token-123", CFG)
    assert r["state"] == "ok"
    assert seen[0].headers["authorization"] == "Bearer secret-token-123"
    assert seen[0].method == "GET"


@pytest.mark.parametrize(
    ("auth", "name", "check"),
    [
        ("header", "X-Api-Key", lambda r: r.headers.get("x-api-key") == "tok"),
        ("query", "api_key", lambda r: r.url.params.get("api_key") == "tok"),
        ("cookie", "z_c0", lambda r: r.headers.get("cookie") == "z_c0=tok"),
    ],
)
async def test_should_apply_the_chosen_auth_style(http, auth, name, check) -> None:
    seen, _ = http
    cfg = {**CFG, "auth": auth, "auth_name": name}
    assert (await cred_probe.probe_custom("tok", cfg))["state"] == "ok"
    assert check(seen[0])


@pytest.mark.parametrize(
    ("status", "state"),
    [
        (200, "ok"),
        (204, "ok"),
        (401, "invalid"),
        (403, "invalid"),
        (429, "blocked"),
        (404, "blocked"),
        (500, "blocked"),
        (302, "blocked"),
    ],
)
async def test_should_map_status_to_three_states(http, status: int, state: str) -> None:
    _, st = http
    st["handler"] = lambda req: httpx.Response(status, text="body-must-not-leak")
    r = await cred_probe.probe_custom("tok", CFG)
    assert r["state"] == state
    assert "body-must-not-leak" not in r["detail"]
    assert str(status) in r["detail"]


async def test_should_never_echo_the_credential_value_in_detail(http) -> None:
    _, st = http
    st["handler"] = lambda req: httpx.Response(401, text="bad key tok-secret-value")
    r = await cred_probe.probe_custom("tok-secret-value", CFG)
    assert "tok-secret-value" not in r["detail"]


async def test_should_report_blocked_on_network_error(http) -> None:
    _, st = http

    def boom(req):
        raise httpx.ConnectError("down")

    st["handler"] = boom
    r = await cred_probe.probe_custom("tok", CFG)
    assert r["state"] == "blocked" and "网络" in r["detail"]


async def test_should_refuse_to_call_when_host_resolves_internal(monkeypatch, http) -> None:
    monkeypatch.setattr(cred_probe, "_resolver", resolver("169.254.169.254"))
    seen, _ = http
    r = await cred_probe.probe_custom("tok", CFG)
    assert r["state"] == "blocked" and "内网" in r["detail"]
    assert seen == []  # 根本没发请求:凭证不会送到内网地址


async def test_should_post_when_configured(http) -> None:
    seen, _ = http
    await cred_probe.probe_custom("tok", {**CFG, "method": "POST"})
    assert seen[0].method == "POST"


async def test_should_connect_to_the_validated_ip_keeping_host_and_sni(http) -> None:
    """校验与连接用同一次解析结果:不让 httpx 再解析一次,堵死 DNS 重绑定窗口。"""
    seen, _ = http
    await cred_probe.probe_custom("secret-token-123", CFG)
    req = seen[0]
    assert req.url.host == "93.184.216.34"  # 连的是校验过的 IP
    assert req.headers["host"] == "api.example.com"  # 虚拟主机与证书校验仍按原域名
    assert req.extensions["sni_hostname"] == "api.example.com"


async def test_should_pin_ipv6_literals_with_brackets(monkeypatch, http) -> None:
    seen, _ = http
    monkeypatch.setattr(cred_probe, "_resolver", resolver("2606:2800:220:1:248:1893:25c8:1946"))
    await cred_probe.probe_custom("secret-token-123", CFG)
    assert seen[0].url.host == "2606:2800:220:1:248:1893:25c8:1946"
