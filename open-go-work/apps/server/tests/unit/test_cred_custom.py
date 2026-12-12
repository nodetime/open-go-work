"""自定义凭证:手动新建 / 更换 / 删除。值只进不出;内置三件不受影响。"""

import stat

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import infrastructure.cred_store as cs
from api.routers.ops import router as ops_router
from config import Settings

ADMIN = {"x-admin-key": "k"}


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


@pytest.fixture()
def client(home) -> TestClient:
    app = FastAPI()
    app.include_router(ops_router)
    app.state.settings = Settings(_env_file=None, admin_key="k")
    app.state.creds = cs
    return TestClient(app)


# ---------------------------------------------------------------- 存储层:名称 + 环境变量名 + 值
def test_should_create_credential_keyed_by_env_var_name(home) -> None:
    name = cs.create_custom("Groq 语音识别", "OGW_STT_API_KEY", "gsk_abcdef123456")
    assert name == "custom:OGW_STT_API_KEY"
    assert cs.read_credential(name) == "gsk_abcdef123456"
    assert cs.list_custom() == [
        {"name": name, "label": "Groq 语音识别", "env_key": "OGW_STT_API_KEY", "probe": None}
    ]


@pytest.mark.parametrize("key", ["OGW_STT_API_KEY", "GROQ_API_KEY", "A1", "X" * 64])
def test_should_accept_conventional_env_var_names(home, key: str) -> None:
    assert cs.create_custom("k", key, "value-123456") == f"custom:{key}"


@pytest.mark.parametrize(
    "key",
    [
        "a",
        "lower_case",
        "1STARTS_WITH_DIGIT",
        "HAS-HYPHEN",
        "HAS SPACE",
        "X" * 65,
        "中文KEY",
        "PATH",
        "HOME",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "DYLD_INSERT_LIBRARIES",
        "PYTHONPATH",
        "NODE_OPTIONS",
        "BASH_ENV",
        "IFS",
    ],
)
def test_should_reject_malformed_or_process_hijacking_env_var_names(home, key: str) -> None:
    with pytest.raises(ValueError):
        cs.create_custom("k", key, "value-123456")
    assert cs.list_custom() == []


def test_should_reject_duplicate_env_var_name(home) -> None:
    cs.create_custom("first", "GROQ_API_KEY", "a" * 10)
    with pytest.raises(FileExistsError):
        cs.create_custom("second", "GROQ_API_KEY", "b" * 10)


def test_should_validate_label_and_value(home) -> None:
    for label, value in (("  ", "v"), ("x" * 31, "v"), ("ok", "   ")):
        with pytest.raises(ValueError):
            cs.create_custom(label, "SOME_KEY", value)


def test_should_replace_custom_value_but_refuse_unknown_custom_name(home) -> None:
    name = cs.create_custom("k1", "SOME_KEY", "old-value-1")
    cs.write_credential(name, "new-value-2")
    assert cs.read_credential(name) == "new-value-2"
    with pytest.raises(KeyError):
        cs.write_credential("custom:GHOST_KEY", "v")  # 不能绕过创建直接写出野条目


def test_should_delete_custom_credential_value_and_meta(home) -> None:
    name = cs.create_custom("k1", "SOME_KEY", "value-123456")
    assert cs.delete_custom(name) is True
    assert cs.read_credential(name) == "" and cs.list_custom() == []
    assert cs.delete_custom(name) is False  # 幂等:再删返回 False
    cs.create_custom("again", "SOME_KEY", "value-654321")  # 删除后环境变量名可重新使用


def test_should_not_delete_builtin_through_custom_delete(home) -> None:
    cs.write_credential("zhipu_key", "k" * 12)
    assert cs.delete_custom("zhipu_key") is False
    assert cs.read_credential("zhipu_key") == "k" * 12


def test_should_keep_credentials_file_private(home) -> None:
    cs.create_custom("k1", "SOME_KEY", "secret-value-1")
    path = home / ".config/open-go-work/credentials.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "secret-value-1" in path.read_text(encoding="utf-8")  # 落盘明文是既有约定,靠 0600 保护


# ---------------------------------------------------------------- 环境变量名:自己填,或系统生成
def test_should_generate_env_name_from_ascii_label_when_left_blank(home) -> None:
    assert cs.create_custom("Groq Key", None, "value-123456") == "custom:CRED_GROQ_KEY"
    assert cs.create_custom("语音 key 2", "", "value-123456") == "custom:CRED_KEY_2"


def test_should_generate_a_random_name_for_labels_without_ascii(home) -> None:
    name = cs.create_custom("语音识别密钥", None, "value-123456")
    assert name.startswith("custom:CRED_") and len(name) == len("custom:CRED_") + 6
    entry = cs.list_custom()[0]
    assert entry["label"] == "语音识别密钥" and entry["env_key"].startswith("CRED_")


def test_should_never_fail_on_generated_name_collisions(home) -> None:
    first = cs.create_custom("Groq Key", None, "value-123456")
    second = cs.create_custom("groq key", None, "value-654321")  # 同一个生成名:自动加序号
    third = cs.create_custom("GROQ KEY", None, "value-000000")
    assert (first, second, third) == (
        "custom:CRED_GROQ_KEY",
        "custom:CRED_GROQ_KEY_2",
        "custom:CRED_GROQ_KEY_3",
    )


def test_should_still_conflict_when_the_user_typed_a_duplicate_name(home) -> None:
    cs.create_custom("a", "GROQ_API_KEY", "v" * 10)
    with pytest.raises(FileExistsError):
        cs.create_custom("b", "GROQ_API_KEY", "v" * 10)


def test_should_generate_a_valid_env_name_even_for_digit_leading_labels(home) -> None:
    assert cs.create_custom("123 token", None, "value-123456") == "custom:CRED_123_TOKEN"


def test_should_accept_creation_without_env_key_over_http(client: TestClient) -> None:
    r = client.post(
        "/api/creds", headers=ADMIN, json={"label": "Groq Key", "value": "gsk_abcdef123456"}
    )
    assert r.status_code == 200 and r.json()["name"] == "custom:CRED_GROQ_KEY"
    item = next(c for c in client.get("/api/creds", headers=ADMIN).json()["creds"] if c["custom"])
    assert item["env_key"] == "CRED_GROQ_KEY"


# ---------------------------------------------------------------- 统一取值入口
def test_should_resolve_vault_value_first_then_process_env_then_default(home, monkeypatch) -> None:
    monkeypatch.setenv("SOME_KEY", "from-env")
    assert cs.resolve_env("SOME_KEY") == "from-env"
    assert cs.resolve_env("MISSING_KEY", "fallback") == "fallback"
    cs.create_custom("k1", "SOME_KEY", "from-vault")
    assert cs.resolve_env("SOME_KEY") == "from-vault"  # 凭证中心是有意为之的最新配置,优先
    cs.delete_custom("custom:SOME_KEY")
    assert cs.resolve_env("SOME_KEY") == "from-env"  # 删除后回落到进程环境变量


def test_should_not_resolve_non_custom_names_from_vault(home) -> None:
    cs.write_credential("zhipu_key", "k" * 12)
    assert cs.resolve_env("zhipu_key") == ""  # 只解析合法环境变量名,不把内置键当环境变量


# ---------------------------------------------------------------- HTTP
def _create(
    client: TestClient, label="Groq Key", env_key="GROQ_API_KEY", value="gsk_abcdef123456", **extra
):
    return client.post(
        "/api/creds",
        headers=ADMIN,
        json={"label": label, "env_key": env_key, "value": value, **extra},
    )


def test_should_list_builtin_and_custom_with_masks_only(client: TestClient) -> None:
    _create(client)
    r = client.get("/api/creds", headers=ADMIN)
    assert "gsk_abcdef123456" not in r.text  # 值永不回传
    by_name = {c["name"]: c for c in r.json()["creds"]}
    item = by_name["custom:GROQ_API_KEY"]
    assert (item["custom"], item["env_key"], item["label"]) == (True, "GROQ_API_KEY", "Groq Key")
    assert item["masked"] == "gsk_****3456"
    assert by_name["zhipu_key"]["custom"] is False
    assert list(by_name)[-1] == "custom:GROQ_API_KEY"  # 自定义排在内置之后


def test_should_create_via_api_and_report_conflict(client: TestClient) -> None:
    ok = _create(client)
    assert ok.status_code == 200 and ok.json()["name"] == "custom:GROQ_API_KEY"
    assert _create(client, label="另一个").status_code == 409  # 环境变量名重复


@pytest.mark.parametrize(
    "body",
    [
        {"label": "", "env_key": "K_EY", "value": "v"},
        {"label": "x", "env_key": "K_EY", "value": ""},
        {"label": "y" * 31, "env_key": "K_EY", "value": "v"},
        {"label": "x", "env_key": "lower", "value": "v"},
        {"label": "x", "env_key": "PATH", "value": "v"},
        {},
    ],
)
def test_should_reject_bad_create_input_with_422(client: TestClient, body: dict) -> None:
    assert client.post("/api/creds", headers=ADMIN, json=body).status_code == 422


def test_should_delete_custom_via_api_and_404_for_unknown_or_builtin(client: TestClient) -> None:
    _create(client, env_key="SOME_KEY")
    assert client.delete("/api/creds/custom:SOME_KEY", headers=ADMIN).json() == {"ok": True}
    assert client.delete("/api/creds/custom:SOME_KEY", headers=ADMIN).status_code == 404
    assert (
        client.delete("/api/creds/zhipu_key", headers=ADMIN).status_code == 404
    )  # 内置不可删,只能更换


def test_should_replace_custom_via_existing_write_endpoint(client: TestClient) -> None:
    _create(client, env_key="SOME_KEY", value="old-value-1")
    assert (
        client.post(
            "/api/creds/custom:SOME_KEY", headers=ADMIN, json={"value": "new-value-2"}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/creds/custom:GHOST_KEY", headers=ADMIN, json={"value": "v"}).status_code
        == 404
    )


def test_should_require_admin_for_create_and_delete(client: TestClient) -> None:
    assert (
        client.post(
            "/api/creds", json={"label": "k", "env_key": "SOME_KEY", "value": "v"}
        ).status_code
        == 401
    )
    assert client.delete("/api/creds/custom:SOME_KEY").status_code == 401


def test_should_report_unset_probe_for_custom_without_config(client: TestClient) -> None:
    from infrastructure import cred_probe

    client.app.state.cred_probe = cred_probe.probe  # type: ignore[attr-defined]
    _create(client, env_key="SOME_KEY")
    r = client.post("/api/creds/custom:SOME_KEY/test", headers=ADMIN)
    assert r.status_code == 200 and r.json()["state"] == "unset"
    assert "测活" in r.json()["detail"]


# ---------------------------------------------------------------- 测活配置
PROBE = {
    "url": "https://api.example.com/v1/models",
    "method": "GET",
    "auth": "bearer",
    "auth_name": "",
}


def test_should_store_normalized_probe_with_the_credential(home) -> None:
    name = cs.create_custom(
        "k1", "SOME_KEY", "value-123456", probe={"url": "https://api.example.com/v1/models"}
    )
    assert cs.get_custom_probe(name) == PROBE
    assert cs.list_custom()[0]["probe"] == PROBE


def test_should_allow_setting_changing_and_clearing_probe(home) -> None:
    name = cs.create_custom("k1", "SOME_KEY", "value-123456")
    assert cs.get_custom_probe(name) is None
    assert cs.set_custom_probe(name, PROBE) is True
    assert cs.get_custom_probe(name) == PROBE
    assert cs.set_custom_probe(name, None) is True
    assert cs.get_custom_probe(name) is None
    assert cs.set_custom_probe("custom:GHOST_KEY", PROBE) is False
    assert cs.set_custom_probe("zhipu_key", PROBE) is False  # 内置凭证有专属探针,不接受覆盖


def test_should_reject_unsafe_probe_when_creating_or_updating(home) -> None:
    from infrastructure.cred_probe_config import ProbeConfigError

    with pytest.raises(ProbeConfigError):
        cs.create_custom("k1", "SOME_KEY", "value-123456", probe={"url": "http://127.0.0.1/x"})
    assert cs.list_custom() == []  # 校验失败不留半截条目
    name = cs.create_custom("k2", "OTHER_KEY", "value-123456")
    with pytest.raises(ProbeConfigError):
        cs.set_custom_probe(name, {"url": "https://10.0.0.1/x"})


def test_should_drop_probe_with_the_credential(home) -> None:
    name = cs.create_custom("k1", "SOME_KEY", "value-123456", probe=PROBE)
    cs.delete_custom(name)
    assert cs.get_custom_probe(name) is None


def test_should_expose_probe_in_listing_and_accept_it_on_create_via_api(client: TestClient) -> None:
    ok = client.post(
        "/api/creds",
        headers=ADMIN,
        json={
            "label": "k1",
            "value": "v" * 12,
            "probe": {"url": "https://api.example.com/v1/models"},
        },
    )
    assert ok.status_code == 200
    item = next(
        c
        for c in client.get("/api/creds", headers=ADMIN).json()["creds"]
        if c["name"] == "custom:CRED_K1"
    )
    assert item["probe"] == PROBE


def test_should_422_on_unsafe_probe_via_api(client: TestClient) -> None:
    bad = client.post(
        "/api/creds",
        headers=ADMIN,
        json={"label": "k1", "value": "v" * 12, "probe": {"url": "https://169.254.169.254/latest"}},
    )
    assert bad.status_code == 422 and "内网" in bad.text
    assert (
        client.get("/api/creds", headers=ADMIN).json()["creds"][-1]["custom"] is False
    )  # 没创建出来


def test_should_set_and_clear_probe_via_put(client: TestClient) -> None:
    client.post("/api/creds", headers=ADMIN, json={"label": "k1", "value": "v" * 12})
    put = client.put(
        "/api/creds/custom:CRED_K1/probe",
        headers=ADMIN,
        json={
            "probe": {
                "url": "https://api.example.com/v1/models",
                "auth": "header",
                "auth_name": "X-Key",
            }
        },
    )
    assert put.status_code == 200
    item = next(
        c
        for c in client.get("/api/creds", headers=ADMIN).json()["creds"]
        if c["name"] == "custom:CRED_K1"
    )
    assert item["probe"]["auth"] == "header"
    assert (
        client.put(
            "/api/creds/custom:CRED_K1/probe", headers=ADMIN, json={"probe": None}
        ).status_code
        == 200
    )
    item = next(
        c
        for c in client.get("/api/creds", headers=ADMIN).json()["creds"]
        if c["name"] == "custom:CRED_K1"
    )
    assert item["probe"] is None
    assert (
        client.put(
            "/api/creds/custom:GHOST_KEY/probe", headers=ADMIN, json={"probe": None}
        ).status_code
        == 404
    )
    assert (
        client.put("/api/creds/zhipu_key/probe", headers=ADMIN, json={"probe": None}).status_code
        == 404
    )


def test_should_probe_custom_through_the_real_probe_function(
    client: TestClient, monkeypatch
) -> None:
    import httpx

    from infrastructure import cred_probe

    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={})

    monkeypatch.setattr(
        cred_probe, "_new_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    monkeypatch.setattr(
        cred_probe,
        "_resolver",
        lambda host, port, *a, **k: [(2, 1, 6, "", ("93.184.216.34", port))],
    )
    client.app.state.cred_probe = cred_probe.probe  # type: ignore[attr-defined]
    client.post(
        "/api/creds",
        headers=ADMIN,
        json={
            "label": "k1",
            "value": "my-token-123",
            "probe": {"url": "https://api.example.com/v1/models"},
        },
    )
    r = client.post("/api/creds/custom:CRED_K1/test", headers=ADMIN)
    assert r.json()["state"] == "ok"
    assert seen[0].headers["authorization"] == "Bearer my-token-123"
